"""Write rendered pages into one A4 PDF.

Pages arrive one at a time from an iterator (usually :func:`iter_pages`), so
only one decoded page image is in memory at once. Each page is JPEG-encoded to
a scratch file and handed to ReportLab by path, which embeds the JPEG bytes
as-is. (Given an ImageReader instead, ReportLab decodes the whole page to
compute a digest and keeps it alive: about 15 MB per page.) ReportLab still
holds each page's compressed JPEG (~0.85 MB) until the PDF is saved, and builds
the whole file in memory when saving, so peak memory is about twice the PDF size. The PDF is written to a temporary
file next to the target and renamed only when everything succeeded, so a
failure or cancellation never leaves a broken PDF behind.
"""

from __future__ import annotations

import io
import logging
import multiprocessing
import os
import tempfile
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError
from reportlab import rl_config
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .settings import A4_MM, DPI

A4_PX = (round(A4_MM[0] / 25.4 * DPI), round(A4_MM[1] / 25.4 * DPI))  # 2480 x 3508
JPEG_QUALITY = 85  # with 4:2:0 chroma: ~0.85 MB per page, mean error ~1/255 (invisible)

log = logging.getLogger(__name__)

# Writing pages side by side: starting a process costs about a second, so short
# documents are written in this one. Each process needs about 300 MB.
PARALLEL_MIN_PAGES = 5
MAX_WORKERS = 6


@dataclass
class EncodedPage:
    """A finished page, already JPEG-encoded: goes into the PDF as it is."""

    jpeg: bytes
    width: int
    height: int


PageSource = np.ndarray | Image.Image | EncodedPage | bytes | str | os.PathLike


class ExportError(RuntimeError):
    """A PDF could not be written. ``code`` is stable; ``message`` is for people."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ExportResult:
    path: Path
    pages: int
    bytes: int


def iter_pages(plan, gs, s, indices: Iterable[int] | None = None) -> Iterator[np.ndarray]:
    """Render pages of ``plan`` one at a time (RGB uint8, 300 DPI)."""
    from .paper import forget_paper
    from .render import render_page

    try:
        for i in indices if indices is not None else range(plan.page_count):
            yield render_page(plan, i, gs, s)
    finally:
        forget_paper()  # saving the PDF needs the memory more


def _encode(im: Image.Image, target, quality: int = JPEG_QUALITY) -> None:
    im.save(target, "JPEG", quality=quality, subsampling=2, dpi=(DPI, DPI))


def worker_count(pages: int, cpus: int | None = None) -> int:
    """How many processes to write ``pages`` pages with (1 = no extra processes)."""
    if pages < PARALLEL_MIN_PAGES:
        return 1
    # Half the logical processors, so the computer stays usable.
    half = (cpus or os.cpu_count() or 1) // 2
    return max(1, min(MAX_WORKERS, half, (pages + 1) // 2))


_job: tuple | None = None  # (plan, glyph set, settings) inside a page-writing process


def _worker_init(plan, gs, s) -> None:
    import cv2

    global _job
    cv2.setNumThreads(1)  # the processes already share out the processors
    _job = (plan, gs, s)


def _worker_page(index: int) -> EncodedPage:
    from .render import render_page

    plan, gs, s = _job  # type: ignore[misc]
    im = Image.fromarray(render_page(plan, index, gs, s))
    buf = io.BytesIO()
    _encode(im, buf)
    return EncodedPage(buf.getvalue(), im.width, im.height)


def iter_encoded_pages(plan, gs, s, workers: int | None = None) -> Iterator[PageSource]:
    """Like :func:`iter_pages`, but long documents are written by several processes at once.

    Pages come out in order and are identical to the ones :func:`iter_pages`
    makes: every page has its own seed. Only a few finished pages wait in
    memory. If the processes cannot run, the rest is written in this one.
    Close the iterator to stop the processes early.
    """
    from .paper import forget_paper

    total = plan.page_count
    n = worker_count(total) if workers is None else workers
    done = 0
    if n > 1:
        pool = None
        forget_paper()  # the processes keep their own; a sheet left from a preview only takes memory
        try:
            pool = ProcessPoolExecutor(
                n, mp_context=multiprocessing.get_context("spawn"), initializer=_worker_init, initargs=(plan, gs, s)
            )
            waiting: deque[Future] = deque()
            upcoming = iter(range(total))
            for i in upcoming:
                waiting.append(pool.submit(_worker_page, i))
                if len(waiting) >= n * 2:
                    break
            while waiting:
                page = waiting.popleft().result()
                nxt = next(upcoming, None)
                if nxt is not None:
                    waiting.append(pool.submit(_worker_page, nxt))
                done += 1
                yield page
            return
        except (BrokenProcessPool, OSError) as exc:
            log.warning("Page-writing processes stopped (%s); continuing with one.", exc)
        finally:
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
    yield from iter_pages(plan, gs, s, range(done, total))


def _to_image(page: PageSource, number: int) -> Image.Image:
    what = f"Page {number}"
    try:
        if isinstance(page, Image.Image):
            im = page
            im.load()
        elif isinstance(page, np.ndarray):
            if page.dtype != np.uint8 or page.ndim not in (2, 3) or (page.ndim == 3 and page.shape[2] not in (3, 4)):
                raise ExportError(
                    "unreadable_image", f"{what} is not an RGB or grey image (got {page.dtype} {page.shape})."
                )
            if page.size == 0:
                raise ExportError("unreadable_image", f"{what} is empty.")
            im = Image.fromarray(page)
        elif isinstance(page, (bytes, bytearray)):
            im = Image.open(io.BytesIO(page))
            im.load()
        else:
            im = Image.open(Path(page))
            im.load()
    except ExportError:
        raise
    except (OSError, UnidentifiedImageError, ValueError, TypeError) as exc:
        raise ExportError("unreadable_image", f"{what} could not be read as an image: {exc}") from exc
    if im.width == 0 or im.height == 0:
        raise ExportError("unreadable_image", f"{what} is empty.")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    return im


def _fit(iw: int, ih: int, pw: float, ph: float) -> tuple[float, float, float, float]:
    """Largest box with the image's aspect ratio inside the page, centred."""
    scale = min(pw / iw, ph / ih)
    w, h = iw * scale, ih * scale
    return (pw - w) / 2, (ph - h) / 2, w, h


def _temp_path(target: Path) -> Path:
    return target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.part")


def export_pdf(
    pages: Iterable[PageSource],
    path: str | os.PathLike,
    *,
    total: int | None = None,
    progress: Callable[[int, int | None], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    title: str = "Handwritten notes",
    quality: int = JPEG_QUALITY,
) -> ExportResult:
    """Write ``pages`` to ``path`` as one PDF with an A4 page per image.

    Raises :class:`ExportError` with code ``empty_document``,
    ``unreadable_image``, ``unwritable_path`` or ``cancelled``.
    """
    target = Path(path)
    if target.exists() and target.is_dir():
        raise ExportError("unwritable_path", f"{target} is a folder. Choose a file name ending in .pdf.")
    if not target.parent.is_dir():
        raise ExportError("unwritable_path", f"The folder {target.parent} does not exist.")
    tmp = _temp_path(target)
    try:
        fh = open(tmp, "wb")  # noqa: SIM115 - closed in finally
    except OSError as exc:
        raise ExportError("unwritable_path", f"Cannot write to {target.parent}: {exc.strerror or exc}") from exc
    ok = False
    count = 0
    # Embed JPEG bytes as binary: ASCII85 text encoding would make the file 25% larger.
    rl_config.useA85 = 0
    scratch = tempfile.TemporaryDirectory(prefix="hwn-pdf-")
    try:
        c = canvas.Canvas(fh, pagesize=(A4_MM[0] * mm, A4_MM[1] * mm), pageCompression=1)
        c.setTitle(title)
        c.setCreator("Handwriting Notes")
        for page in pages:
            if cancelled and cancelled():
                raise ExportError("cancelled", "The export was cancelled.")
            count += 1
            jpg = Path(scratch.name) / f"page-{count:05d}.jpg"  # unique name: ReportLab caches by path
            if isinstance(page, EncodedPage):
                jpg.write_bytes(page.jpeg)
                iw, ih = page.width, page.height
                del page
            else:
                im = _to_image(page, count)
                del page  # drop our reference to the decoded page as early as possible
                _encode(im, jpg, quality)
                iw, ih = im.size
                del im
            pw, ph = _page_size_wh(iw, ih)
            c.setPageSize((pw, ph))
            c.setFillColorRGB(1, 1, 1)
            c.rect(0, 0, pw, ph, stroke=0, fill=1)
            x, y, w, h = _fit(iw, ih, pw, ph)
            c.drawImage(str(jpg), x, y, w, h)  # reads the JPEG bytes now
            jpg.unlink()
            c.showPage()
            if progress:
                progress(count, total)
        if count == 0:
            raise ExportError("empty_document", "There are no pages to export. Type some text first.")
        if cancelled and cancelled():
            raise ExportError("cancelled", "The export was cancelled.")
        c.save()
        fh.close()
        try:
            os.replace(tmp, target)
        except OSError as exc:
            raise ExportError("unwritable_path", f"Cannot save {target}: {exc.strerror or exc}") from exc
        ok = True
        return ExportResult(target, count, target.stat().st_size)
    except OSError as exc:
        raise ExportError("unwritable_path", f"Writing {target} failed: {exc.strerror or exc}") from exc
    finally:
        if not fh.closed:
            fh.close()
        if not ok:
            tmp.unlink(missing_ok=True)
        scratch.cleanup()


def _page_size_wh(iw: int, ih: int) -> tuple[float, float]:
    """A4 in points, in the image's orientation (landscape renders stay landscape)."""
    w, h = A4_MM[0] * mm, A4_MM[1] * mm
    return (h, w) if iw > ih else (w, h)
