"""Train a style from written pages and their transcripts.

Inputs are pictures of written pages (PNG, JPG...) or PDF scans, each with a
transcript: the text the page says, line by line. In a folder the transcript of
``notes.jpg`` is ``notes.txt``; the transcript of a PDF holds one block per
page, separated by a line ``=== page ===``.

Training runs in two passes. The first pass cuts characters using the style's
sample sheets (or general size rules when there are none). The second pass
cuts again using what the first pass learned, which fits the way letters look
inside joined-up words. Finally, samples that do not look like the rest of their
character are dropped, and each page's characters are stored as one source.
"""

from __future__ import annotations

import hashlib
import io
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .clean import ImageLoadError, load_rgba
from .extract import RawGlyph
from .learn import PageResult, alignment_image, consistent, is_sideways, learn_page
from .names import is_image
from .store import Library, LibraryError

PAGE_BREAK = "=== page ==="
MAX_PAGES = 200
Progress = Callable[[int, int, str], None]


@dataclass
class PageInput:
    key: str  # unique name: file path, plus '#page N' for a PDF page
    name: str  # short name for messages
    rgba: np.ndarray
    transcript: str
    sha: str


@dataclass
class PageReport:
    key: str
    name: str
    lines_found: int = 0
    lines_matched: int = 0
    words_total: int = 0
    words_accepted: int = 0
    kept: int = 0
    message: str = ""
    per_char: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class TrainReport:
    style_id: int
    pages: list[PageReport] = field(default_factory=list)
    candidates: int = 0
    kept: int = 0
    dropped: int = 0
    skipped: list[dict] = field(default_factory=list)  # inputs that could not be used, with the reason
    cancelled: bool = False

    @property
    def per_char(self) -> dict[str, int]:
        c: Counter[str] = Counter()
        for p in self.pages:
            c.update(p.per_char)
        return dict(sorted(c.items()))

    def as_dict(self) -> dict:
        return {
            "style_id": self.style_id,
            "pages": [p.as_dict() for p in self.pages],
            "candidates": self.candidates,
            "kept": self.kept,
            "dropped": self.dropped,
            "skipped": self.skipped,
            "cancelled": self.cancelled,
            "per_char": self.per_char,
        }


# --------------------------------------------------------------------------- inputs
def split_transcript(text: str) -> list[str]:
    """Blocks of a transcript, one per page (separated by '=== page ===' lines)."""
    blocks, cur = [], []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.strip().lower() == PAGE_BREAK:
            blocks.append("\n".join(cur))
            cur = []
        else:
            cur.append(line)
    blocks.append("\n".join(cur))
    return blocks


def pdf_pages(data: bytes) -> list[np.ndarray]:
    """The page pictures of a scanned PDF: the largest image on each page.

    Pages without a picture (typed text only) are returned as None so page
    numbers stay right.
    """
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # pypdf raises several error types for damaged files
        raise ImageLoadError(f"Could not read the PDF: {exc}") from exc
    if len(reader.pages) > MAX_PAGES:
        raise ImageLoadError(f"The PDF has {len(reader.pages)} pages; at most {MAX_PAGES} can be used at once.")
    out = []
    for page in reader.pages:
        best = None
        try:
            for im in page.images:
                pil = im.image
                if pil is None:
                    continue
                if best is None or pil.width * pil.height > best.width * best.height:
                    best = pil
        except Exception:  # an unreadable image on one page should not stop the rest
            best = None
        if best is None:
            out.append(None)
            continue
        buf = io.BytesIO()
        best.convert("RGB").save(buf, "PNG")
        out.append(load_rgba(buf.getvalue()))
    return out


def inputs_from_file(name: str, data: bytes, transcript: str, key: str | None = None) -> tuple[list[PageInput], list]:
    """Pages from one uploaded image or PDF. Returns (pages, skipped)."""
    key = key or name
    sha = hashlib.sha256(data).hexdigest()
    skipped: list[dict] = []
    if name.lower().endswith(".pdf"):
        pics = pdf_pages(data)
        blocks = split_transcript(transcript)
        if len(blocks) != len(pics):
            skipped.append(
                {
                    "file": name,
                    "reason": f"The PDF has {len(pics)} page(s) but the transcript has {len(blocks)} block(s). "
                    f"Separate the pages of the transcript with a line '{PAGE_BREAK}'.",
                }
            )
            return [], skipped
        pages = []
        for i, (rgba, text) in enumerate(zip(pics, blocks, strict=True), start=1):
            label = f"{name} page {i}"
            if rgba is None:
                skipped.append({"file": label, "reason": "This page holds no picture."})
                continue
            if not text.strip():
                skipped.append({"file": label, "reason": "The transcript for this page is empty."})
                continue
            psha = hashlib.sha256(f"{sha}#{i}".encode()).hexdigest()
            pages.append(PageInput(f"{key}#page {i}", label, rgba, text, psha))
        return pages, skipped
    if not transcript.strip():
        return [], [{"file": name, "reason": "The transcript is empty."}]
    try:
        rgba = load_rgba(data)
    except ImageLoadError as exc:
        return [], [{"file": name, "reason": str(exc)}]
    return [PageInput(key, name, rgba, transcript, sha)], skipped


def inputs_from_folder(folder: str | Path) -> tuple[list[PageInput], list]:
    """Every image or PDF in ``folder`` that has a transcript ``<name>.txt`` next to it."""
    folder = Path(folder)
    if not folder.is_dir():
        raise LibraryError(f"The folder {folder} does not exist.")
    pages: list[PageInput] = []
    skipped: list[dict] = []
    files = sorted(p for p in folder.iterdir() if p.is_file() and (is_image(p) or p.suffix.lower() == ".pdf"))
    if not files:
        raise LibraryError(f"No pictures or PDF files were found in {folder}.")
    for f in files:
        txt = f.with_suffix(".txt")
        if not txt.exists():
            skipped.append({"file": f.name, "reason": f"No transcript: add {txt.name} with the text of the page."})
            continue
        try:
            got, sk = inputs_from_file(f.name, f.read_bytes(), txt.read_text(encoding="utf-8-sig"), key=str(f))
        except (ImageLoadError, OSError) as exc:
            skipped.append({"file": f.name, "reason": str(exc)})
            continue
        pages.extend(got)
        skipped.extend(sk)
    return pages, skipped


# --------------------------------------------------------------------------- training
def _merge(base: dict[str, list], glyphs: list[RawGlyph]) -> dict[str, list]:
    out = {k: list(v) for k, v in base.items()}
    for g in glyphs:
        out.setdefault(g.char, []).append((g.alpha, g.baseline))
    return out


def train(
    lib: Library,
    style_id: int,
    pages: list[PageInput],
    *,
    passes: int = 2,
    max_per_char: int = 16,
    progress: Progress | None = None,
    cancelled: Callable[[], bool] | None = None,
    debug_dir: Path | None = None,
) -> TrainReport:
    """Learn characters from written pages and store them in the style."""
    lib.get_style(style_id)
    rep = TrainReport(style_id)
    base = lib.reference_samples(style_id)
    total = max(1, len(pages) * passes)
    step = 0
    results: dict[str, PageResult] = {}
    learned: list[RawGlyph] = []
    for pas in range(passes):
        models_from = base if pas == 0 else _merge(base, learned)
        results = {}
        for pg in pages:
            if cancelled and cancelled():
                rep.cancelled = True
                return rep
            if progress:
                progress(step, total, f"Pass {pas + 1} of {passes}: {pg.name}")
            if pas == 0 and is_sideways(pg.rgba):
                # Try both quarter turns; keep the one the transcript fits.
                tries = [np.ascontiguousarray(np.rot90(pg.rgba, k)) for k in (1, 3)]
                res = [learn_page(t, pg.transcript, models_from) for t in tries]
                best = max(range(2), key=lambda i: (res[i].words_accepted, len(res[i].glyphs)))
                pg.rgba = tries[best]
                results[pg.key] = res[best]
            else:
                results[pg.key] = learn_page(pg.rgba, pg.transcript, models_from)
            step += 1
        cands = [g for r in results.values() for g in r.glyphs]
        learned, _ = consistent(cands, base, max_per_char=max_per_char)
    # Which page each kept glyph came from.
    owner: dict[int, str] = {}
    for key, r in results.items():
        for g in r.glyphs:
            owner[id(g)] = key
    cands = [g for r in results.values() for g in r.glyphs]
    kept, dropped = consistent(cands, base, max_per_char=max_per_char)
    rep.candidates, rep.kept, rep.dropped = len(cands), len(kept), len(dropped)
    by_page: dict[str, list[RawGlyph]] = {}
    for g in kept:
        by_page.setdefault(owner[id(g)], []).append(g)
    if progress:
        progress(total, total, "Saving")
    for pg in pages:
        r = results[pg.key]
        mine = by_page.get(pg.key, [])
        msg = f"{r.message} {len(mine)} kept after comparing all pages."
        lib.save_learned(style_id, pg.key, pg.sha, mine, msg)
        rep.pages.append(
            PageReport(
                pg.key,
                pg.name,
                r.lines_found,
                r.lines_matched,
                r.words_total,
                r.words_accepted,
                len(mine),
                msg,
                dict(Counter(g.char for g in mine)),
            )
        )
        if debug_dir is not None:
            import cv2

            debug_dir.mkdir(parents=True, exist_ok=True)
            vis = alignment_image(pg.rgba, r)
            safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in pg.name)
            cv2.imwrite(
                str(debug_dir / f"{safe}.jpg"), cv2.cvtColor(vis, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 80]
            )
    lib.refresh_metrics(style_id)
    return rep
