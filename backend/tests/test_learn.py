"""Learning characters from written pages plus transcripts (synthetic pages only)."""

from __future__ import annotations

import io
import time

import cv2
import numpy as np
import pytest
from synth_pages import page, score

from handwriting_notes.library.clean import ink_darkness
from handwriting_notes.library.learn import (
    alignment_image,
    consistent,
    drop_strays,
    is_sideways,
    learn_page,
    match_lines,
    skew_angle,
    transcript_lines,
)
from handwriting_notes.library.store import Library
from handwriting_notes.library.training import (
    PAGE_BREAK,
    inputs_from_file,
    inputs_from_folder,
    split_transcript,
    train,
)

LINES = [
    "the quick brown fox jumps",
    "over the lazy dog again",
    "pack my box with five dozen",
    "liquor jugs and more words",
    "sphinx of black quartz judge",
    "my vow and hope stay",
]
TEXT = "\n".join(LINES)


def _png(rgba: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    assert ok
    return buf.tobytes()


@pytest.mark.parametrize("joined", [False, True])
def test_every_kept_character_has_the_right_label(joined):
    rgba, truth = page(LINES, joined=joined)
    res = learn_page(rgba, TEXT, {})
    good, bad = score(res.placed, truth)
    assert bad == 0
    assert good >= 0.8 * len(truth)
    assert res.lines_matched == len(LINES)
    assert len(res.glyphs) == good


def test_skip_token_leaves_a_word_unlabelled():
    rgba, truth = page(["alpha beta gamma"])
    res = learn_page(rgba, "alpha ~~ gamma", {})
    labels = "".join(g.char for g in res.glyphs)
    assert labels == "alphagamma"
    good, bad = score(res.placed, truth)
    assert bad == 0


def test_wrong_transcript_is_not_learned():
    rgba, truth = page(["alpha beta gamma"])
    res = learn_page(rgba, "zzz qqq www", {})
    good, bad = score(res.placed, truth)
    assert good == 0
    # Nothing that does not fit is stored under a label.
    assert res.glyphs == []


def test_tilted_page_is_levelled():
    rgba, truth = page(LINES)
    h, w = rgba.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), 3.0, 1.0)
    tilted = cv2.warpAffine(rgba, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=(246, 246, 246, 255))
    assert abs(skew_angle(ink_darkness(tilted)) + 3.0) < 0.6
    res = learn_page(tilted, TEXT, {})
    assert res.lines_matched == len(LINES)
    assert len(res.glyphs) >= 0.7 * len(truth)
    # Labels are checked on the levelled page.
    lev = alignment_image(tilted, res)
    assert lev.shape[:2] == tilted.shape[:2]


def test_sideways_photo_is_detected():
    rgba, _ = page(LINES)
    assert not is_sideways(rgba)
    assert is_sideways(np.ascontiguousarray(np.rot90(rgba)))


def test_lines_are_matched_in_order_and_noise_lines_skipped():
    rgba, _ = page(["one two three", ".", "four five six seven"])
    res = learn_page(rgba, "one two three\nfour five six seven", {})
    assert res.lines_matched == 2
    assert "".join(g.char for g in res.glyphs) == "onetwothreefourfivesixseven"


def test_transcript_helpers():
    assert transcript_lines("  a  b \n\n c\r\n") == ["a b", "c"]
    blocks = split_transcript(f"one\n{PAGE_BREAK}\ntwo\n=== PAGE ===\nthree")
    assert blocks == ["one", "two", "three"]


def test_stray_dot_beside_a_letter_is_removed_but_i_keeps_its_dot():
    a = np.zeros((70, 60), np.uint8)
    cv2.circle(a, (25, 40), 15, 255, 4)  # an o
    cv2.circle(a, (52, 40), 3, 255, -1)  # a speck beside it at the same height
    out = drop_strays(a, "o")
    assert out[40, 52] == 0 and out[40, 10] > 0
    i = np.zeros((70, 20), np.uint8)
    cv2.line(i, (10, 25), (10, 65), 255, 4)
    cv2.circle(i, (12, 8), 3, 255, -1)  # the dot, above the stroke
    assert drop_strays(i, "i")[8, 12] > 0


def test_consistency_drops_samples_unlike_their_character():
    from handwriting_notes.library.extract import RawGlyph

    def o():
        a = np.zeros((64, 60), np.uint8)
        cv2.circle(a, (30, 32), 24, 255, 5)
        return a

    def bar():
        a = np.zeros((64, 60), np.uint8)
        cv2.line(a, (30, 4), (30, 60), 255, 5)
        return a

    cands = [RawGlyph("o", None, o(), 64.0, (0, 0, 1, 1)) for _ in range(6)]
    cands.append(RawGlyph("o", None, bar(), 64.0, (0, 0, 1, 1)))  # mislabelled
    kept, dropped = consistent(cands, {"l": [(bar(), 64.0), (bar(), 64.0)]})
    assert len(kept) == 6 and len(dropped) == 1
    assert all(int(g.alpha[32, 30]) == 0 for g in kept)


def test_match_lines_skips_extra_written_lines():
    from handwriting_notes.library.learn import build_models, find_lines, real_ink

    rgba, _ = page(["short", "a much longer line of text here", "mid size line"])
    dk = ink_darkness(rgba)
    lines = find_lines(real_ink(dk), dk.dark.shape)
    pairs, _ = match_lines(lines, ["a much longer line of text here", "mid size line"], build_models({}))
    assert [j for _, j in pairs] == [0, 1]
    assert [i for i, _ in pairs] == [1, 2]


# --------------------------------------------------------------------------- training and storage
def test_train_stores_samples_and_retraining_replaces_them(tmp_path):
    lib = Library(tmp_path / "lib")
    sid = lib.create_style("Synthetic")
    rgba, _ = page(LINES)
    pages, skipped = inputs_from_file("notes.png", _png(rgba), TEXT)
    assert not skipped and len(pages) == 1
    rep = train(lib, sid, pages, debug_dir=tmp_path / "dbg")
    assert rep.kept > 40
    assert (tmp_path / "dbg" / "notes.png.jpg").exists()
    stats = lib.stats(sid)
    assert stats["samples"] == rep.kept
    src = lib.sources(sid)
    assert [s["kind"] for s in src] == ["page"]
    # Training again on the same page replaces, never duplicates.
    pages, _ = inputs_from_file("notes.png", _png(rgba), TEXT)
    rep2 = train(lib, sid, pages)
    assert lib.stats(sid)["samples"] == rep2.kept
    assert len(lib.sources(sid)) == 1
    assert lib.forget_pages(sid) == rep2.kept
    assert lib.stats(sid)["samples"] == 0
    lib.close()


def test_signature_changes_when_samples_change(tmp_path):
    lib = Library(tmp_path / "lib")
    sid = lib.create_style("S")
    s0 = lib.signature(sid)
    rgba, _ = page(LINES[:2])
    pages, _ = inputs_from_file("p.png", _png(rgba), "\n".join(LINES[:2]))
    train(lib, sid, pages)
    s1 = lib.signature(sid)
    assert s1 != s0
    g = lib.glyphs(sid)[0]
    lib.label_glyph(g["id"], "Z" if g["char"] != "Z" else "Y")
    s2 = lib.signature(sid)
    assert s2 != s1
    lib.delete_glyph(g["id"])
    assert lib.signature(sid) != s2
    lib.close()


def test_folder_training_pairs_pages_with_transcripts(tmp_path):
    folder = tmp_path / "pages"
    folder.mkdir()
    rgba, _ = page(LINES[:3])
    (folder / "one.png").write_bytes(_png(rgba))
    (folder / "one.txt").write_text("\n".join(LINES[:3]), encoding="utf-8")
    (folder / "two.png").write_bytes(_png(rgba))  # no transcript
    pages, skipped = inputs_from_folder(folder)
    assert [p.name for p in pages] == ["one.png"]
    assert skipped[0]["file"] == "two.png" and "two.txt" in skipped[0]["reason"]


def _pdf(pics: list[np.ndarray]) -> bytes:
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 800))
    for rgba in pics:
        c.drawImage(ImageReader(Image.fromarray(rgba[..., :3])), 0, 0, 600, 800)
        c.showPage()
    c.save()
    return buf.getvalue()


def test_pdf_pages_need_one_transcript_block_each(tmp_path):
    a, _ = page(LINES[:2])
    b, _ = page(LINES[2:4])
    data = _pdf([a, b])
    pages, skipped = inputs_from_file("scan.pdf", data, "\n".join(LINES[:2]))
    assert not pages and "2 page(s)" in skipped[0]["reason"]
    pages, skipped = inputs_from_file(
        "scan.pdf", data, "\n".join(LINES[:2]) + f"\n{PAGE_BREAK}\n" + "\n".join(LINES[2:4])
    )
    assert not skipped
    assert [p.name for p in pages] == ["scan.pdf page 1", "scan.pdf page 2"]
    assert pages[0].key == "scan.pdf#page 1" and pages[0].sha != pages[1].sha
    lib = Library(tmp_path / "lib")
    sid = lib.create_style("P")
    rep = train(lib, sid, pages)
    assert rep.kept > 20
    lib.close()


def test_sideways_page_is_turned_during_training(tmp_path):
    rgba, _ = page(LINES)
    turned = np.ascontiguousarray(np.rot90(rgba, -1))
    lib = Library(tmp_path / "lib")
    sid = lib.create_style("T")
    pages, _ = inputs_from_file("photo.png", _png(turned), TEXT)
    rep = train(lib, sid, pages)
    assert rep.kept > 40
    lib.close()


# --------------------------------------------------------------------------- API
def _wait(client, job):
    for _ in range(600):
        j = client.get(f"/api/jobs/{job['id']}").json()
        if j["state"] in ("done", "failed", "cancelled"):
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_api_learns_from_an_uploaded_page(tmp_path):
    from fastapi.testclient import TestClient

    from handwriting_notes.api import create_app

    app = create_app(tmp_path / "data")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        sid = client.post("/api/styles", json={"name": "Mine"}).json()["id"]
        rgba, _ = page(LINES)
        r = client.post(
            f"/api/styles/{sid}/learn",
            files={"file": ("page.png", _png(rgba), "image/png")},
            data={"transcript": TEXT},
        )
        assert r.status_code == 202, r.text
        j = _wait(client, r.json())
        assert j["state"] == "done", j
        res = j["result"]
        assert res["kept"] > 40 and res["pages"][0]["kept"] == res["kept"]
        pic = client.get(res["pages"][0]["picture"])
        assert pic.status_code == 200 and pic.headers["content-type"] == "image/jpeg"
        assert client.get(f"/api/jobs/{j['id']}/pictures/..%2Fsecret.jpg").status_code == 404
        cov = client.get(f"/api/styles/{sid}/coverage").json()
        assert cov["samples"] == res["kept"]
        # The page is shown among the style's sources.
        kinds = [s["kind"] for s in client.get(f"/api/styles/{sid}/sources").json()]
        assert kinds == ["page"]
        # Previews see the new samples at once.
        prev = client.post("/api/preview", json={"style_id": sid, "text": "the dog", "page": 0})
        assert prev.status_code == 200
        r = client.delete(f"/api/styles/{sid}/learned")
        assert r.json() == {"removed": res["kept"]}
        assert client.get(f"/api/styles/{sid}/coverage").json()["samples"] == 0


def test_api_learn_rejects_bad_input(tmp_path):
    from fastapi.testclient import TestClient

    from handwriting_notes.api import create_app

    app = create_app(tmp_path / "data")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        sid = client.post("/api/styles", json={"name": "Mine"}).json()["id"]
        rgba, _ = page(LINES[:1])
        r = client.post(
            f"/api/styles/{sid}/learn",
            files={"file": ("page.png", _png(rgba), "image/png")},
            data={"transcript": "   "},
        )
        assert r.status_code == 422 and r.json()["error"]["code"] == "empty_transcript"
        r = client.post(
            f"/api/styles/{sid}/learn",
            files={"file": ("scan.pdf", b"not a pdf", "application/pdf")},
            data={"transcript": "x"},
        )
        assert r.json()["error"]["code"] == "not_a_pdf"
        r = client.post(f"/api/styles/{sid}/learn-folder", json={"folder": str(tmp_path / "nope")})
        assert r.status_code == 422 and r.json()["error"]["code"] == "folder_not_found"


def test_api_sees_changes_made_outside_the_app(tmp_path):
    """The training command can run while the app is open; the app must not show stale samples."""
    from fastapi.testclient import TestClient

    from handwriting_notes.api import create_app

    app = create_app(tmp_path / "data")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        sid = client.post("/api/styles", json={"name": "Mine"}).json()["id"]
        miss = client.post("/api/missing", json={"style_id": sid, "text": "dog"})
        assert miss.status_code in (200, 422)
        other = Library(tmp_path / "data")  # a second process, as the training command would be
        rgba, _ = page(LINES)
        pages, _ = inputs_from_file("p.png", _png(rgba), TEXT)
        train(other, sid, pages)
        other.close()
        r = client.post("/api/missing", json={"style_id": sid, "text": "dog"})
        assert r.status_code == 200
        assert r.json()["missing"] == []
