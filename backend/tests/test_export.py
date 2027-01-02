import os
import time
import tracemalloc

import numpy as np
import pytest
from memory import peak_rss_mb
from PIL import Image
from pypdf import PdfReader

from handwriting_notes.engine.export import (
    A4_PX,
    ExportError,
    export_pdf,
    iter_encoded_pages,
    iter_pages,
    worker_count,
)
from handwriting_notes.engine.layout import plan_document
from handwriting_notes.engine.settings import RenderSettings

A4_PT = (595.2756, 841.8898)


def solid(value: int, size=A4_PX) -> np.ndarray:
    return np.full((size[1], size[0], 3), value, np.uint8)


def drawn_box(page):
    """(width, height) in points of the single image drawn on ``page``."""
    from pypdf.generic import ContentStream

    cs = ContentStream(page.get_contents(), page.pdf)
    for operands, op in cs.operations:
        if op == b"cm":
            a, _b, _c, d, _e, _f = (float(v) for v in operands)
            if a > 10 and d > 10:
                return a, d
    raise AssertionError("no image placement found")


def test_single_page(tmp_path):
    out = tmp_path / "one.pdf"
    res = export_pdf([solid(200)], out)
    assert res.pages == 1 and out.exists() and res.bytes == out.stat().st_size
    r = PdfReader(out)
    assert len(r.pages) == 1


def test_multiple_pages_keep_order(tmp_path):
    shades = [30, 90, 150, 210, 250]
    out = tmp_path / "many.pdf"
    seen = []
    export_pdf((solid(v) for v in shades), out, total=len(shades), progress=lambda d, t: seen.append((d, t)))
    assert seen == [(i + 1, 5) for i in range(5)]
    r = PdfReader(out)
    assert len(r.pages) == 5
    means = [float(np.asarray(p.images[0].image.convert("L")).mean()) for p in r.pages]
    assert all(abs(m - v) < 3 for m, v in zip(means, shades)), means


def test_a4_size_and_300_dpi(tmp_path):
    out = tmp_path / "a4.pdf"
    export_pdf([solid(240), solid(240)], out)
    for p in PdfReader(out).pages:
        assert float(p.mediabox.width) == pytest.approx(A4_PT[0], abs=0.01)
        assert float(p.mediabox.height) == pytest.approx(A4_PT[1], abs=0.01)
        img = p.images[0].image
        assert img.size == A4_PX == (2480, 3508)
        w_pt, h_pt = drawn_box(p)
        assert img.width / (w_pt / 72) == pytest.approx(300, abs=0.5)
        assert img.height / (h_pt / 72) == pytest.approx(300, abs=0.5)


def test_other_aspect_is_fitted_not_stretched(tmp_path):
    out = tmp_path / "square.pdf"
    export_pdf([solid(100, size=(1000, 1000))], out)
    p = PdfReader(out).pages[0]
    w, h = drawn_box(p)
    assert w == pytest.approx(h, rel=1e-6)  # square stays square
    assert w == pytest.approx(A4_PT[0], abs=0.01)  # as wide as the page, centred vertically


def test_landscape_page_stays_landscape(tmp_path):
    out = tmp_path / "land.pdf"
    export_pdf([solid(220, size=(A4_PX[1], A4_PX[0]))], out)
    p = PdfReader(out).pages[0]
    assert float(p.mediabox.width) == pytest.approx(A4_PT[1], abs=0.01)


def test_rendered_document(tmp_path):
    from test_engine import GS, TEXT

    s = RenderSettings(seed=3)
    plan = plan_document(TEXT, GS, s)
    out = tmp_path / "doc.pdf"
    res = export_pdf(iter_pages(plan, GS, s), out, total=plan.page_count)
    assert res.pages == plan.page_count == len(PdfReader(out).pages)
    img = PdfReader(out).pages[0].images[0].image
    assert np.asarray(img.convert("L")).min() < 120  # ink is there


def test_accepts_paths_bytes_and_pil(tmp_path):
    f = tmp_path / "p.png"
    Image.fromarray(solid(50)).save(f)
    out = tmp_path / "mixed.pdf"
    res = export_pdf([f, f.read_bytes(), Image.fromarray(solid(60)), str(f)], out)
    assert res.pages == 4


def test_empty_document(tmp_path):
    out = tmp_path / "empty.pdf"
    with pytest.raises(ExportError) as e:
        export_pdf([], out)
    assert e.value.code == "empty_document"
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []  # no temp file left behind


@pytest.mark.parametrize(
    "bad",
    [b"not an image", np.zeros((10, 10, 3), np.float32), np.zeros((0, 0, 3), np.uint8), "missing.png"],
)
def test_unreadable_image(tmp_path, bad):
    out = tmp_path / "bad.pdf"
    with pytest.raises(ExportError) as e:
        export_pdf([solid(200), bad], out)
    assert e.value.code == "unreadable_image"
    assert "Page 2" in e.value.message
    assert list(tmp_path.iterdir()) == []


def test_failure_keeps_previous_pdf(tmp_path):
    out = tmp_path / "keep.pdf"
    export_pdf([solid(10)], out)
    before = out.read_bytes()
    with pytest.raises(ExportError):
        export_pdf([solid(200), b"junk"], out)
    assert out.read_bytes() == before


def test_unwritable_path(tmp_path):
    with pytest.raises(ExportError) as e:
        export_pdf([solid(1)], tmp_path / "no" / "such" / "dir" / "x.pdf")
    assert e.value.code == "unwritable_path"
    with pytest.raises(ExportError) as e:
        export_pdf([solid(1)], tmp_path)  # a folder, not a file
    assert e.value.code == "unwritable_path"


@pytest.mark.skipif(os.name != "nt", reason="read-only folders behave differently as root on POSIX")
def test_unwritable_readonly_target(tmp_path):
    out = tmp_path / "ro.pdf"
    out.write_bytes(b"old")
    os.chmod(out, 0o444)
    try:
        with pytest.raises(ExportError) as e:
            export_pdf([solid(1)], out)
        assert e.value.code == "unwritable_path"
        assert out.read_bytes() == b"old"
    finally:
        os.chmod(out, 0o666)
    assert [p.name for p in tmp_path.iterdir()] == ["ro.pdf"]


def test_cancel(tmp_path):
    out = tmp_path / "c.pdf"
    n = {"i": 0}

    def pages():
        while True:
            n["i"] += 1
            yield solid(100)

    with pytest.raises(ExportError) as e:
        export_pdf(pages(), out, cancelled=lambda: n["i"] >= 3)
    assert e.value.code == "cancelled"
    assert list(tmp_path.iterdir()) == []


def long_text(pages: int) -> str:
    para = (
        "The quick brown fox jumps over the lazy dog while the engine writes every word by hand. "
        "Networks move packets from one host to another and each router on the way adds a little delay. "
    )
    parts = []
    for i in range(pages * 3):
        parts.append(f"## Section {i + 1}\n\n" + para * 4 + "\n- first point to remember\n- second point\n")
    return "\n".join(parts)


def test_pages_written_side_by_side_are_identical_and_in_order(tmp_path):
    from test_engine import GS

    s = RenderSettings(seed=5, paper="margin", page_numbers=True)
    plan = plan_document(long_text(2), GS, s)
    assert plan.page_count >= 3
    one, many = tmp_path / "one.pdf", tmp_path / "many.pdf"
    export_pdf(iter_pages(plan, GS, s), one)
    export_pdf(iter_encoded_pages(plan, GS, s, workers=2), many)
    a, b = PdfReader(one).pages, PdfReader(many).pages
    assert len(a) == len(b) == plan.page_count
    assert [p.images[0].data for p in a] == [p.images[0].data for p in b]


def test_closing_early_stops_the_page_processes():
    import multiprocessing

    from test_engine import GS

    s = RenderSettings()
    plan = plan_document(long_text(3), GS, s)
    pages = iter_encoded_pages(plan, GS, s, workers=2)
    next(pages)
    pages.close()
    assert multiprocessing.active_children() == []


def test_export_continues_when_the_page_processes_die(monkeypatch):
    from concurrent.futures.process import BrokenProcessPool

    from test_engine import GS

    from handwriting_notes.engine import export

    class Broken:
        def __init__(self, *a, **k):
            raise BrokenProcessPool("no processes here")

    monkeypatch.setattr(export, "ProcessPoolExecutor", Broken)
    s = RenderSettings()
    plan = plan_document("Hello there", GS, s)
    assert len(list(iter_encoded_pages(plan, GS, s, workers=2))) == plan.page_count


def test_kept_sheet_is_freed_before_the_pdf_is_saved():
    from test_engine import GS

    from handwriting_notes.engine import paper

    s = RenderSettings()
    plan = plan_document("Hello there", GS, s)
    pages = iter_pages(plan, GS, s)
    next(pages)
    assert paper._last is not None  # kept between pages
    assert list(pages) == []
    assert paper._last is None


def test_worker_count():
    assert worker_count(1, cpus=16) == worker_count(4, cpus=16) == 1  # not worth starting processes
    assert worker_count(6, cpus=16) == 3
    assert worker_count(300, cpus=16) == 6
    assert worker_count(300, cpus=4) == 2
    assert worker_count(300, cpus=1) == 1


@pytest.mark.slow
def test_export_300_pages(tmp_path, record_property):
    """Long document: 300 pages, rendered and exported one page at a time."""
    from test_engine import GS

    s = RenderSettings(seed=7, paper="ruled")
    text = long_text(300)
    plan = plan_document(text, GS, s)
    while plan.page_count < 300:  # make sure it really is 300 pages
        text += "\n" + long_text(10)
        plan = plan_document(text, GS, s)
    n = 300
    out = tmp_path / "long.pdf"
    tracemalloc.start()
    t0 = time.perf_counter()
    res = export_pdf(iter_pages(plan, GS, s, range(n)), out, total=n)
    secs = time.perf_counter() - t0
    _, py_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss = peak_rss_mb()
    size_mb = res.bytes / 2**20
    record_property("seconds", round(secs, 1))
    record_property("python_peak_mb", round(py_peak / 2**20, 1))
    record_property("process_peak_mb", round(rss, 1))
    record_property("pdf_mb", round(size_mb, 1))
    print(
        f"\n300-page export: {secs:.1f} s, Python peak {py_peak / 2**20:.0f} MB, "
        f"process peak {rss:.0f} MB, PDF {size_mb:.1f} MB"
    )
    assert res.pages == n
    assert len(PdfReader(out).pages) == n
    # One decoded page is ~26 MB of RGB; holding all 300 would need ~8 GB.
    # ReportLab keeps each page's JPEG until saving and then builds the file in memory,
    # so the bound is one page in flight plus about twice the PDF size.
    assert py_peak < 250 * 2**20 + 2.2 * res.bytes
