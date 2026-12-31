import numpy as np
import pytest
from synth import make_sheet, make_single, save_png

from handwriting_notes.library.clean import load_rgba
from handwriting_notes.library.extract import glyphs_from_sheet
from handwriting_notes.library.sheet import split_sheet
from handwriting_notes.library.store import LibraryError

ORDER = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"


def test_sheet_split_matches_order():
    res = split_sheet(make_sheet(ORDER, samples=4))
    assert res.order_matched, res.message
    assert res.labels == list(ORDER)
    assert all(len(g) == 4 for g in res.groups)


def test_sheet_with_wrong_order_goes_to_labelling():
    res = split_sheet(make_sheet("abcdef", samples=3), order="abcdefgh")
    assert not res.order_matched
    assert all(lab is None for lab in res.labels)


def test_one_scale_per_sheet_keeps_relative_sizes():
    res = split_sheet(make_sheet("acAgl", samples=3, per_row=5), order="acAgl")
    glyphs, scale, measured = glyphs_from_sheet(res)
    h = {}
    for g in glyphs:
        h.setdefault(g.char, []).append(g.alpha.shape[0])
    med = {k: np.median(v) for k, v in h.items()}
    assert med["A"] > med["c"] * 1.3
    assert med["l"] > med["c"] * 1.3


def test_descenders_hang_below_baseline():
    res = split_sheet(make_sheet("agpqyo", samples=3, per_row=6), order="agpqyo")
    glyphs, _, _ = glyphs_from_sheet(res)
    for g in glyphs:
        below = g.alpha.shape[0] - g.baseline
        if g.char in "gpqy":
            assert below > 5, (g.char, below)
        else:
            assert abs(below) < 6, (g.char, below)


def test_scan_folder_with_cache_and_rescan(library, tmp_path):
    src = tmp_path / "hw"
    src.mkdir()
    save_png(make_sheet(ORDER), src / "sheet.png")
    sid = library.create_style("Test")
    rep = library.scan_folder(sid, src)
    assert rep.processed == 1 and rep.glyphs_added == 62 * 4
    rep2 = library.scan_folder(sid, src)
    assert rep2.cached == 1 and rep2.processed == 0
    st = library.stats(sid)
    assert st["characters"] == 62
    assert "." in st["missing"] and "a" not in st["missing"]


def test_case_is_explicit_and_never_from_file_name(library, tmp_path):
    src = tmp_path / "hw"
    (src / "upper").mkdir(parents=True)
    (src / "lower").mkdir()
    save_png(make_single("A"), src / "upper" / "a.png")  # lower-case file name, upper folder
    save_png(make_single("a"), src / "lower" / "a.png")
    save_png(make_single("c"), src / "lower" / "c.png")
    save_png(make_single("b"), src / "b.png")  # bare letter: must be confirmed
    sid = library.create_style("Case")
    rep = library.scan_folder(sid, src)
    assert rep.needs_labels == 1
    chars = sorted(g["char"] for g in library.glyphs(sid))
    assert chars == ["A", "a", "c"]
    pending = library.glyphs(sid, "unlabeled")
    assert pending[0]["suggestion"] == "b"
    library.label_glyph(pending[0]["id"], "B")
    assert sorted(g["char"] for g in library.glyphs(sid)) == ["A", "B", "a", "c"]


def test_transparent_png_and_symbol_names(library, tmp_path):
    src = tmp_path / "hw"
    src.mkdir()
    save_png(make_single("o", transparent=True), src / "lower_o.png")
    save_png(make_single(".", transparent=True), src / "period.png")
    save_png(make_single("5"), src / "digit_5.png")
    sid = library.create_style("T")
    library.scan_folder(sid, src)
    assert sorted(g["char"] for g in library.glyphs(sid)) == [".", "5", "o"]


def test_corrupt_png_is_reported_not_fatal(library, tmp_path):
    src = tmp_path / "hw"
    src.mkdir()
    (src / "lower_a.png").write_bytes(b"\x89PNG\r\n\x1a\n not really a png")
    save_png(make_single("c"), src / "lower_c.png")
    sid = library.create_style("C")
    rep = library.scan_folder(sid, src)
    assert len(rep.errors) == 1 and "lower_a.png" in rep.errors[0]["file"]
    assert "Replace or remove" in rep.errors[0]["error"]
    assert [g["char"] for g in library.glyphs(sid)] == ["c"]


def test_empty_or_missing_folder_explains(library, tmp_path):
    sid = library.create_style("E")
    with pytest.raises(LibraryError, match="does not exist"):
        library.scan_folder(sid, tmp_path / "nope")
    (tmp_path / "empty").mkdir()
    with pytest.raises(LibraryError, match="No images"):
        library.scan_folder(sid, tmp_path / "empty")


def test_changed_file_is_reprocessed(library, tmp_path):
    src = tmp_path / "hw"
    src.mkdir()
    save_png(make_single("c", seed=1), src / "lower_c.png")
    sid = library.create_style("R")
    library.scan_folder(sid, src)
    save_png(make_single("c", xh=50, seed=9), src / "lower_c.png")
    rep = library.scan_folder(sid, src)
    assert rep.processed == 1 and rep.cached == 0
    assert len(library.glyphs(sid)) == 1


def test_baseline_drag_delete_restore_merge(library, tmp_path):
    src = tmp_path / "hw"
    src.mkdir()
    save_png(make_sheet("ab", samples=2, per_row=2), src / "sample_sheet.png")
    sid = library.create_style("B")
    library.update_style(sid, sheet_order="ab")
    library.scan_folder(sid, src)
    g = library.glyphs(sid)[0]
    library.set_baseline(g["id"], g["baseline"] + 5)
    assert library.glyph(g["id"])["baseline"] == pytest.approx(g["baseline"] + 5)
    library.set_baseline(g["id"], None)
    assert library.glyph(g["id"])["baseline"] == pytest.approx(g["auto_baseline"])
    library.delete_glyph(g["id"])
    assert len(library.glyphs(sid)) == 3
    library.restore_glyph(g["id"])
    assert len(library.glyphs(sid)) == 4
    ids = [x["id"] for x in library.glyphs(sid) if x["char"] == "a"]
    new = library.merge_glyphs(ids, ":")
    assert library.glyph(new)["char"] == ":"


def test_upload_single_sample_matches_set_size(library, tmp_path):
    src = tmp_path / "hw"
    src.mkdir()
    save_png(make_sheet(ORDER), src / "sheet.png")
    sid = library.create_style("U")
    library.scan_folder(sid, src)
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(make_single("a", xh=120)).save(buf, "PNG")
    library.add_file(sid, "anything.png", buf.getvalue(), as_char="a")
    hs = [g["height"] for g in library.glyphs(sid) if g["char"] == "a"]
    assert max(hs) < 1.4 * min(hs)


def test_load_rgba_rejects_garbage():
    with pytest.raises(Exception, match="Could not read"):
        load_rgba(b"garbage")
