import io
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from synth import make_sheet

from handwriting_notes.api import SETTING_FIELDS, create_app
from handwriting_notes.engine.settings import RenderSettings

ORDER = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"
BASE = "http://127.0.0.1:8765"


def png_bytes(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba).save(buf, "PNG")
    return buf.getvalue()


SHEET = png_bytes(make_sheet(ORDER, samples=3))


@pytest.fixture
def client(data_dir):
    with TestClient(create_app(data_dir, upload_limit=5 * 2**20), base_url=BASE) as c:
        yield c


def wait(client, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["state"] in ("done", "failed", "cancelled"):
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def assert_error(r, status, code):
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code, body
    assert "Traceback" not in r.text


def new_style(client, name="Mine"):
    r = client.post("/api/styles", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def ready(client):
    sid = new_style(client)
    r = client.post(f"/api/styles/{sid}/sheets", files={"file": ("sheet.png", SHEET, "image/png")})
    assert r.status_code == 202, r.text
    j = wait(client, r.json()["id"])
    assert j["state"] == "done", j
    return sid


# ---------------------------------------------------------------- app & security
def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["app"] == "Handwriting Notes"


def test_rejects_unexpected_host(data_dir):
    with TestClient(create_app(data_dir), base_url="http://evil.example:8765") as c:
        assert_error(c.get("/api/health"), 403, "bad_host")


def test_rejects_other_origin(client):
    assert_error(
        client.post("/api/styles", json={"name": "x"}, headers={"Origin": "http://evil.example"}), 403, "bad_origin"
    )
    assert_error(client.get("/api/styles", headers={"Sec-Fetch-Site": "cross-site"}), 403, "bad_origin")
    ok = client.post("/api/styles", json={"name": "ok"}, headers={"Origin": BASE})
    assert ok.status_code == 201


def test_localhost_name_allowed(data_dir):
    with TestClient(create_app(data_dir), base_url="http://localhost:9000") as c:
        assert c.get("/api/health").status_code == 200


def test_unknown_route_and_bad_json(client):
    assert_error(client.get("/api/nope"), 404, "not_found")
    assert_error(
        client.post("/api/styles", content=b"{bad", headers={"content-type": "application/json"}), 422, "invalid_input"
    )


def test_docs_describe_every_endpoint(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    expected = {
        "/api/health",
        "/api/quit",
        "/api/styles",
        "/api/styles/{style_id}",
        "/api/styles/{style_id}/coverage",
        "/api/styles/{style_id}/samples",
        "/api/samples/{sample_id}/image",
        "/api/samples/{sample_id}/label",
        "/api/samples/{sample_id}",
        "/api/styles/{style_id}/sources",
        "/api/styles/{style_id}/sources/{source_id}/boxes",
        "/api/styles/{style_id}/sheets",
        "/api/styles/{style_id}/scan",
        "/api/jobs/{job_id}",
        "/api/jobs/{job_id}/cancel",
        "/api/jobs/{job_id}/result",
        "/api/missing",
        "/api/plan",
        "/api/preview",
        "/api/render",
        "/api/settings",
        "/api/settings/validate",
    }
    assert expected <= set(paths), expected - set(paths)
    assert client.get("/docs").status_code == 200


def test_quit_without_handler(client):
    assert_error(client.post("/api/quit"), 409, "not_supported")


def test_quit_calls_handler(data_dir):
    called = []
    with TestClient(create_app(data_dir, on_quit=lambda: called.append(1)), base_url=BASE) as c:
        assert c.post("/api/quit").status_code == 202
        time.sleep(0.6)
    assert called == [1]


# ---------------------------------------------------------------- styles
def test_style_crud(client):
    assert client.get("/api/styles").json() == []
    sid = new_style(client, "  Neat  ")
    styles = client.get("/api/styles").json()
    assert [s["name"] for s in styles] == ["Neat"]
    r = client.patch(f"/api/styles/{sid}", json={"name": "Neater"})
    assert r.status_code == 200 and r.json()["name"] == "Neater"
    d = client.get(f"/api/styles/{sid}").json()
    assert d["coverage"]["samples"] == 0 and "a" in d["coverage"]["missing"]
    assert client.delete(f"/api/styles/{sid}").status_code == 204
    assert client.get("/api/styles").json() == []


@pytest.mark.parametrize(
    "name",
    [
        "",
        "   ",
        "a/b",
        "a\\b",
        "x:y",
        "what?",
        "CON",
        "con",
        "Lpt1",
        "nul.txt",
        "COM9",
        "dot.",
        "..",
        "x" * 61,
        "tab\there",
    ],
)
def test_style_name_rejected(client, name):
    assert_error(client.post("/api/styles", json={"name": name}), 422, "invalid_name")


def test_style_name_conflicts(client):
    a = new_style(client, "One")
    new_style(client, "Two")
    assert_error(client.post("/api/styles", json={"name": "one"}), 409, "name_taken")
    assert_error(client.patch(f"/api/styles/{a}", json={"name": "TWO"}), 409, "name_taken")
    assert client.patch(f"/api/styles/{a}", json={"name": "one"}).status_code == 200  # own name, new case


def test_style_unknown(client):
    assert_error(client.get("/api/styles/99"), 404, "not_found")
    assert_error(client.patch("/api/styles/99", json={"name": "x"}), 404, "not_found")
    assert_error(client.delete("/api/styles/99"), 404, "not_found")
    assert_error(client.get("/api/styles/99/coverage"), 404, "not_found")
    assert_error(client.get("/api/styles/99/samples"), 404, "not_found")
    assert_error(client.get("/api/styles/abc"), 422, "invalid_input")
    assert_error(client.post("/api/styles", json={}), 422, "invalid_input")


# ---------------------------------------------------------------- sheets
def test_upload_sheet_and_report(client, ready):
    cov = client.get(f"/api/styles/{ready}/coverage").json()
    assert cov["characters"] == 62 and cov["samples"] == 62 * 3
    assert cov["per_char"]["a"] == 3
    srcs = client.get(f"/api/styles/{ready}/sources").json()
    assert len(srcs) == 1 and srcs[0]["status"] == "ok" and srcs[0]["name"] == "sheet.png"
    r = client.get(f"/api/styles/{ready}/sources/{srcs[0]['id']}/boxes")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    im = Image.open(io.BytesIO(r.content))
    assert im.size == (make_sheet(ORDER, samples=3).shape[1], make_sheet(ORDER, samples=3).shape[0])
    assert_error(client.get(f"/api/styles/{ready}/sources/999/boxes"), 404, "not_found")


def test_upload_report_contents(client):
    sid = new_style(client)
    r = client.post(f"/api/styles/{sid}/sheets", files={"file": ("s.png", SHEET, "image/png")})
    j = wait(client, r.json()["id"])
    res = j["result"]
    assert res["glyphs_added"] == 62 * 3 and res["processed"] == 1 and res["errors"] == []
    assert "186 character samples added" in res["summary"]
    assert res["coverage"]["characters"] == 62
    assert j["progress"]["done"] == j["progress"]["total"] == 1


def test_upload_kind_auto_uses_file_name(client):
    from synth import make_single

    sid = new_style(client)
    one = png_bytes(make_single("q"))
    j = wait(
        client,
        client.post(
            f"/api/styles/{sid}/sheets", files={"file": ("comma.png", one, "image/png")}, data={"kind": "auto"}
        ).json()["id"],
    )
    assert j["state"] == "done" and j["result"]["glyphs_added"] == 1
    assert client.get(f"/api/styles/{sid}/coverage").json()["per_char"] == {",": 1}
    srcs = client.get(f"/api/styles/{sid}/sources").json()
    assert srcs[0]["name"] == "comma.png"
    assert_error(
        client.post(f"/api/styles/{sid}/sheets", files={"file": ("x.png", one, "image/png")}, data={"kind": "x"}),
        422,
        "invalid_input",
    )


def test_upload_rejects_non_image(client):
    sid = new_style(client)
    r = client.post(f"/api/styles/{sid}/sheets", files={"file": ("x.png", b"hello, not a picture", "image/png")})
    assert_error(r, 422, "not_an_image")
    r = client.post(f"/api/styles/{sid}/sheets", files={"file": ("x.png", b"", "image/png")})
    assert_error(r, 422, "empty_file")
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    r = client.post(f"/api/styles/{sid}/sheets", files={"file": ("x.gif", gif.getvalue(), "image/gif")})
    assert_error(r, 422, "unsupported_image")


def test_upload_too_large(client):
    sid = new_style(client)
    big = b"\x89PNG" + b"0" * (5 * 2**20 + 10)
    r = client.post(f"/api/styles/{sid}/sheets", files={"file": ("big.png", big, "image/png")})
    assert_error(r, 413, "too_large")


def test_upload_unknown_style_and_missing_file(client):
    assert_error(client.post("/api/styles/42/sheets", files={"file": ("s.png", SHEET, "image/png")}), 404, "not_found")
    sid = new_style(client)
    assert_error(client.post(f"/api/styles/{sid}/sheets"), 422, "invalid_input")


def test_blank_sheet_reports_problem(client):
    sid = new_style(client)
    blank = png_bytes(np.full((300, 400, 4), 255, np.uint8))
    j = wait(
        client, client.post(f"/api/styles/{sid}/sheets", files={"file": ("b.png", blank, "image/png")}).json()["id"]
    )
    assert j["state"] == "done"
    assert j["result"]["errors"] and j["result"]["glyphs_added"] == 0


def test_scan_folder(client, tmp_path):
    from synth import save_png

    folder = tmp_path / "hw"
    folder.mkdir()
    save_png(make_sheet(ORDER, samples=3), folder / "sheet.png")
    sid = new_style(client)
    r = client.post(f"/api/styles/{sid}/scan", json={"folder": str(folder)})
    assert r.status_code == 202
    j = wait(client, r.json()["id"])
    assert j["state"] == "done" and j["result"]["files"] == 1 and j["result"]["glyphs_added"] == 186
    assert_error(
        client.post(f"/api/styles/{sid}/scan", json={"folder": str(tmp_path / "none")}), 422, "folder_not_found"
    )
    assert_error(client.post(f"/api/styles/{sid}/scan", json={"folder": "relative/path"}), 422, "folder_not_found")
    assert_error(client.post("/api/styles/77/scan", json={"folder": str(folder)}), 404, "not_found")
    empty = tmp_path / "empty"
    empty.mkdir()
    j = wait(client, client.post(f"/api/styles/{sid}/scan", json={"folder": str(empty)}).json()["id"])
    assert j["state"] == "failed" and j["error"]["code"] == "library_error"
    assert "No images were found" in j["error"]["message"]


# ---------------------------------------------------------------- samples
def test_samples_label_and_delete(client, ready):
    samples = client.get(f"/api/styles/{ready}/samples").json()
    assert len(samples) == 186
    first = samples[0]
    r = client.get(f"/api/samples/{first['id']}/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.delete(f"/api/samples/{first['id']}").status_code == 204
    assert len(client.get(f"/api/styles/{ready}/samples").json()) == 185
    gone = client.get(f"/api/styles/{ready}/samples", params={"state": "dismissed"}).json()
    assert [g["id"] for g in gone] == [first["id"]]
    r = client.post(f"/api/samples/{first['id']}/label", json={"char": "!"})
    assert r.status_code == 200 and r.json()["char"] == "!" and r.json()["state"] == "ok"
    assert_error(client.post(f"/api/samples/{first['id']}/label", json={"char": "ab"}), 422, "invalid_input")
    assert_error(client.post(f"/api/samples/{first['id']}/label", json={"char": " "}), 422, "invalid_label")
    assert_error(client.get("/api/samples/999999/image"), 404, "not_found")
    assert_error(client.delete("/api/samples/999999"), 404, "not_found")
    assert_error(client.post("/api/samples/999999/label", json={"char": "a"}), 404, "not_found")
    assert_error(client.get(f"/api/styles/{ready}/samples", params={"state": "weird"}), 422, "invalid_input")


# ---------------------------------------------------------------- documents
TEXT = "# Notes\n\nHello World 2026. Quick brown fox!\n- one\n- two"


def test_missing_characters(client, ready):
    r = client.post("/api/missing", json={"style_id": ready, "text": TEXT})
    assert r.status_code == 200
    body = r.json()
    missing = {m["char"]: m["count"] for m in body["missing"]}
    assert missing == {".": 1, "!": 1}
    assert "H" in body["needed"] and " " not in body["needed"]
    assert_error(client.post("/api/missing", json={"style_id": 404, "text": "x"}), 404, "not_found")
    assert_error(client.post("/api/missing", json={"style_id": ready}), 422, "invalid_input")


def test_plan_and_preview(client, ready):
    r = client.post("/api/plan", json={"style_id": ready, "text": TEXT})
    assert r.status_code == 200 and r.json()["pages"] == 1
    r = client.post("/api/preview", json={"style_id": ready, "text": TEXT, "width": 620})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-page-count"] == "1"
    im = Image.open(io.BytesIO(r.content))
    assert im.width == 620 and im.height == round(3508 * 620 / 2480)
    assert np.asarray(im.convert("L")).min() < 140  # some ink
    assert_error(client.post("/api/preview", json={"style_id": ready, "text": TEXT, "page": 5}), 422, "no_such_page")
    assert_error(client.post("/api/preview", json={"style_id": ready, "text": TEXT, "width": 50}), 422, "invalid_input")
    assert_error(client.post("/api/preview", json={"style_id": 404, "text": TEXT}), 404, "not_found")
    bad = client.post("/api/preview", json={"style_id": ready, "text": TEXT, "settings": {"size_mm": 99}})
    assert_error(bad, 422, "invalid_settings")
    assert "size_mm" in bad.json()["error"]["details"]["fields"]


def test_preview_empty_style(client):
    sid = new_style(client)
    assert_error(client.post("/api/preview", json={"style_id": sid, "text": "hi"}), 422, "style_empty")
    assert_error(client.post("/api/render", json={"style_id": sid, "text": "hi"}), 422, "style_empty")


def test_render_pdf(client, ready):
    r = client.post(
        "/api/render",
        json={"style_id": ready, "text": TEXT * 30, "settings": {"paper": "margin"}, "filename": "My/Notes?.pdf"},
    )
    assert r.status_code == 202
    j = wait(client, r.json()["id"])
    assert j["state"] == "done", j
    assert j["download"] == f"/api/jobs/{j['id']}/result"
    pages = j["result"]["pages"]
    assert pages >= 2 and j["progress"]["done"] == pages
    d = client.get(j["download"])
    assert d.status_code == 200 and d.headers["content-type"] == "application/pdf"
    assert "attachment" in d.headers["content-disposition"] and "MyNotes.pdf" in d.headers["content-disposition"]
    assert len(PdfReader(io.BytesIO(d.content)).pages) == pages


def test_render_cancel(client, ready):
    r = client.post("/api/render", json={"style_id": ready, "text": TEXT * 400})
    jid = r.json()["id"]
    c = client.post(f"/api/jobs/{jid}/cancel")
    assert c.status_code == 200
    j = wait(client, jid)
    assert j["state"] == "cancelled" and j["download"] is None
    assert_error(client.get(f"/api/jobs/{jid}/result"), 409, "not_ready")


def test_render_rejects_bad_input(client, ready):
    assert_error(client.post("/api/render", json={"style_id": ready, "text": "   "}), 422, "empty_document")
    assert_error(client.post("/api/render", json={"style_id": 9, "text": "x"}), 404, "not_found")
    assert_error(
        client.post("/api/render", json={"style_id": ready, "text": "x", "settings": {"paper": "papyrus"}}),
        422,
        "invalid_settings",
    )


def test_jobs_unknown(client):
    assert_error(client.get("/api/jobs/nope"), 404, "not_found")
    assert_error(client.post("/api/jobs/nope/cancel"), 404, "not_found")
    assert_error(client.get("/api/jobs/nope/result"), 404, "not_found")


# ---------------------------------------------------------------- settings
def test_settings_info(client):
    body = client.get("/api/settings").json()
    assert body["defaults"]["paper"] == "ruled"
    assert set(body["presets"]) == {"neat", "natural", "fast"}
    assert {f["name"] for f in body["fields"]} >= {"size_mm", "paper", "ink", "seed"}


def test_settings_validate(client):
    ok = client.post("/api/settings/validate", json={"settings": {"paper": "grid", "size_mm": 3}}).json()
    assert ok["valid"] and ok["errors"] == {} and ok["settings"]["paper"] == "grid"
    bad = client.post(
        "/api/settings/validate",
        json={
            "settings": {
                "size_mm": "big",
                "paper": "papyrus",
                "ink": "pink",
                "colour": 1,
                "page_numbers": "yes",
                "slant": 40,
            }
        },
    ).json()
    assert not bad["valid"]
    assert set(bad["errors"]) == {"size_mm", "paper", "ink", "colour", "page_numbers", "slant"}
    fit = client.post("/api/settings/validate", json={"settings": {"size_mm": 5, "line_spacing_mm": 8}}).json()
    assert fit["valid"] and fit["settings"]["size_mm"] < 5 and "size_mm" in fit["notes"]
    assert_error(client.post("/api/settings/validate", json={"settings": "x"}), 422, "invalid_input")


def test_setting_ranges_match_validate():
    """The ranges shown in the app are the ones RenderSettings.validate enforces."""
    for f in SETTING_FIELDS:
        if f["type"] not in ("number", "integer") or f["name"] == "seed":
            continue
        for v, want in ((f["min"] - 1000, f["min"]), (f["max"] + 1000, f["max"])):
            s = RenderSettings(**{f["name"]: v, "line_spacing_mm": 25.0 if f["name"] != "line_spacing_mm" else v})
            s.validate()
            if f["name"] == "size_mm" and want > 25.0 / 2.6:
                want = 25.0 / 2.6
            assert getattr(s, f["name"]) == pytest.approx(want), f["name"]
