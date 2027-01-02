"""HTTP API for the app. Endpoints are thin: validate, call the Library or engine, return.

Every error has the shape ``{"error": {"code", "message", "details"}}``:
404 unknown item, 409 name conflict, 413 upload too large, 422 invalid input,
403 request from another website. Stack traces are never sent.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import APP_NAME, __version__
from .engine.export import ExportError, export_pdf, iter_encoded_pages
from .engine.glyphset import GlyphSet
from .engine.layout import Plan, missing_report, parse_text_chars, plan_document
from .engine.render import render_page
from .engine.settings import INKS, PAPERS, PRESETS, RenderSettings
from .jobs import JobCancelled, JobFailed, JobManager
from .library.clean import ImageLoadError, load_rgba
from .library.sheet import debug_image, split_sheet
from .library.store import Library, LibraryError
from .library.training import inputs_from_file, inputs_from_folder, train

log = logging.getLogger(__name__)

UPLOAD_LIMIT = 25 * 2**20  # bytes per uploaded image
MAX_PIXELS = 100_000_000  # refuse decompression bombs
IMAGE_FORMATS = {"PNG", "JPEG", "WEBP", "BMP", "TIFF", "MPO"}  # MPO: some phone JPEGs
MAX_TEXT = 2_000_000  # characters
ALLOWED_HOSTS = ("127.0.0.1", "localhost")
# Uploaded sheets are stored under this prefix so the library never reads a
# character from the name (it would treat "a.png" or "comma.png" as one sample).
SHEET_PREFIX = "sheet-upload-"


# --------------------------------------------------------------------------- errors
class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def error_response(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "details": details}}, status_code=status)


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} was not found.")


# --------------------------------------------------------------------------- names
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
BAD_CHARS = set('<>:"/\\|?*')


def check_style_name(raw: str) -> str:
    name = (raw or "").strip()
    problem = None
    if not name:
        problem = "Type a name for the handwriting style."
    elif len(name) > 60:
        problem = "Use a name of 60 characters or fewer."
    elif any(c in BAD_CHARS or ord(c) < 32 for c in name):
        problem = 'A name cannot contain / \\ : * ? " < > | or control characters.'
    elif name in (".", "..") or name.endswith("."):
        problem = "A name cannot end with a dot."
    elif name.split(".")[0].strip().upper() in RESERVED:
        problem = f'"{name}" is reserved by Windows. Choose another name.'
    if problem:
        raise ApiError(422, "invalid_name", problem, {"field": "name"})
    return name


# --------------------------------------------------------------------------- settings spec
def _num(name, label, lo, hi, step, kind="number"):
    return {"name": name, "label": label, "type": kind, "min": lo, "max": hi, "step": step}


def _choice(name, label, choices):
    return {"name": name, "label": label, "type": "choice", "choices": list(choices)}


def _bool(name, label):
    return {"name": name, "label": label, "type": "boolean"}


# Ranges mirror RenderSettings.validate (a test checks they agree).
SETTING_FIELDS: list[dict] = [
    _num("size_mm", "Handwriting size (mm)", 1.2, 8.0, 0.1),
    _num("line_spacing_mm", "Line spacing (mm)", 4.0, 25.0, 0.5),
    _num("letter_spacing", "Letter spacing", 0.3, 3.0, 0.05),
    _num("word_spacing", "Word spacing", 0.3, 4.0, 0.05),
    _num("paragraph_spacing", "Empty lines between paragraphs", 0, 4, 1, "integer"),
    _num("indent_mm", "First-line indent (mm)", 0.0, 50.0, 1),
    _num("randomness", "Natural variation", 0.0, 2.5, 0.05),
    _num("rotation", "Letter rotation (degrees)", 0.0, 6.0, 0.1),
    _num("baseline_variation", "Baseline wander", 0.0, 3.0, 0.05),
    _num("slant", "Extra slant (degrees)", -20.0, 20.0, 0.5),
    _num("ink_variation", "Pen pressure variation", 0.0, 2.0, 0.05),
    _num("heading_scale", "Heading size", 1.0, 2.5, 0.05),
    _num("subheading_scale", "Sub-heading size", 1.0, 2.0, 0.05),
    _num("margin_top_mm", "Top margin (mm)", 5.0, 60.0, 1),
    _num("margin_bottom_mm", "Bottom margin (mm)", 5.0, 60.0, 1),
    _num("margin_left_mm", "Left margin (mm)", 5.0, 60.0, 1),
    _num("margin_right_mm", "Right margin (mm)", 5.0, 60.0, 1),
    _choice("paper", "Paper", PAPERS),
    _choice("orientation", "Orientation", ("portrait", "landscape")),
    _choice("align", "Alignment", ("left", "center", "right", "justify")),
    {"name": "ink", "label": "Ink colour", "type": "color", "choices": list(INKS)},
    _bool("underline_headings", "Underline headings"),
    _bool("page_numbers", "Page numbers"),
    _choice("missing", "Missing characters", ("gap", "replace")),
    _choice("preset", "Preset", PRESETS),
    _num("seed", "Variation seed", 0, 2**31 - 1, 1, "integer"),
]
FIELD_BY_NAME = {f["name"]: f for f in SETTING_FIELDS}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def check_settings(raw: dict | None) -> tuple[RenderSettings, dict[str, str], dict[str, str]]:
    """Return (settings, errors, notes). Errors are per field; notes say what validate() adjusted."""
    raw = dict(raw or {})
    errors: dict[str, str] = {}
    clean: dict[str, Any] = {}
    for key, val in raw.items():
        f = FIELD_BY_NAME.get(key)
        if key in ("replacements", "page_seeds"):
            if not isinstance(val, dict):
                errors[key] = "Must be an object."
            else:
                clean[key] = val
            continue
        if f is None:
            errors[key] = "Unknown setting."
            continue
        t = f["type"]
        if t in ("number", "integer"):
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not np.isfinite(val):
                errors[key] = "Enter a number."
            elif t == "integer" and int(val) != val:
                errors[key] = "Enter a whole number."
            elif not (f["min"] <= val <= f["max"]):
                errors[key] = f"Use a value from {f['min']} to {f['max']}."
            else:
                clean[key] = val
        elif t == "boolean":
            if not isinstance(val, bool):
                errors[key] = "Must be true or false."
            else:
                clean[key] = val
        elif t == "choice":
            if val not in f["choices"]:
                errors[key] = "Choose one of: " + ", ".join(map(str, f["choices"])) + "."
            else:
                clean[key] = val
        elif t == "color":
            if not isinstance(val, str) or (val not in INKS and not HEX.match(val)):
                errors[key] = "Use blue, black or a colour like #1a2b80."
            else:
                clean[key] = val
    s = RenderSettings.from_dict(clean)  # runs RenderSettings.validate()
    notes = {}
    after = s.to_dict()
    for key, val in clean.items():
        f = FIELD_BY_NAME.get(key)
        if f and f["type"] in ("number", "integer") and abs(float(after[key]) - float(val)) > 1e-9:
            notes[key] = f"Adjusted to {round(float(after[key]), 3)}."
    if s.size_mm < RenderSettings.size_mm - 1e-9 and "size_mm" not in clean:
        notes["size_mm"] = f"Reduced to {s.size_mm:.2f} mm so the writing fits between the lines."
    elif "size_mm" in notes:
        notes["size_mm"] = f"Reduced to {s.size_mm:.2f} mm so the writing fits between the lines."
    return s, errors, notes


def settings_or_422(raw: dict | None) -> RenderSettings:
    s, errors, _ = check_settings(raw)
    if errors:
        raise ApiError(422, "invalid_settings", "Some settings are not valid.", {"fields": errors})
    return s


# --------------------------------------------------------------------------- models
class StyleIn(BaseModel):
    name: str = Field(..., description="Name shown in the app")


class StyleOut(BaseModel):
    id: int
    name: str
    glyph_count: int
    folder: str | None = None
    sheet_order: str = ""
    created: float


class Coverage(BaseModel):
    characters: int
    samples: int
    per_char: dict[str, int]
    missing: list[str]
    missing_groups: dict[str, list[str]]
    single_sample: list[str]
    unlabeled: int


class StyleDetail(StyleOut):
    coverage: Coverage


class SampleOut(BaseModel):
    id: int
    char: str | None
    suggestion: str | None
    state: str
    width: int
    height: int
    source_id: int | None


class SourceOut(BaseModel):
    id: int
    name: str
    path: str
    kind: str
    status: str
    message: str


class LabelIn(BaseModel):
    char: str = Field(..., min_length=1, max_length=1)


class ScanIn(BaseModel):
    folder: str = Field(..., description="Absolute path of a folder holding handwriting images")


class LearnFolderIn(BaseModel):
    folder: str = Field(..., description="Absolute path of a folder of page pictures or PDFs with .txt transcripts")


class Progress(BaseModel):
    done: int
    total: int | None
    message: str


class JobOut(BaseModel):
    id: str
    kind: str
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    progress: Progress
    result: Any = None
    error: dict | None = None
    download: str | None = None


class DocumentIn(BaseModel):
    style_id: int
    text: str = Field(..., max_length=MAX_TEXT)
    settings: dict[str, Any] = Field(default_factory=dict)


class PreviewIn(DocumentIn):
    page: int = Field(0, ge=0, description="Page index, from 0")
    width: int = Field(1240, ge=200, le=2480, description="Width of the returned PNG in pixels")


class RenderIn(DocumentIn):
    filename: str = Field("handwritten-notes.pdf", max_length=120)


class PlanOut(BaseModel):
    pages: int
    missing: dict[str, int]


class MissingChar(BaseModel):
    char: str
    count: int


class MissingOut(BaseModel):
    needed: list[str] = Field(description="Every distinct character the document uses (excluding spaces)")
    missing: list[MissingChar] = Field(description="Characters the document needs that the style lacks")


class SettingsInfo(BaseModel):
    defaults: dict[str, Any]
    presets: dict[str, dict[str, Any]]
    fields: list[dict[str, Any]]


class SettingsCheck(BaseModel):
    valid: bool
    settings: dict[str, Any]
    errors: dict[str, str]
    notes: dict[str, str]


class SettingsIn(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)


class Health(BaseModel):
    app: str
    version: str
    data_dir: str


# --------------------------------------------------------------------------- state
class State:
    def __init__(self, data_dir: Path, upload_limit: int):
        self.data_dir = data_dir
        self.lib = Library(data_dir)
        self.tmp = Path(tempfile.mkdtemp(prefix="hwn-"))
        self.jobs = JobManager(self.tmp / "jobs")
        self.upload_limit = upload_limit
        self._gs: dict[int, tuple[str, GlyphSet]] = {}
        self._plans: OrderedDict[str, Plan] = OrderedDict()
        self._lock = threading.Lock()

    def glyphset(self, style_id: int) -> GlyphSet:
        # The signature catches changes made outside this app (another copy, the
        # training command), so the cached samples are never stale.
        sig = self.lib.signature(style_id)
        with self._lock:
            hit = self._gs.get(style_id)
        if hit is not None and hit[0] == sig:
            return hit[1]
        gs = GlyphSet.from_library(self.lib, style_id)
        with self._lock:
            self._gs[style_id] = (sig, gs)
        return gs

    def invalidate(self, style_id: int) -> None:
        with self._lock:
            self._gs.pop(style_id, None)
            for k in [k for k in self._plans if k.startswith(f"{style_id}:")]:
                del self._plans[k]

    def plan(self, style_id: int, text: str, s: RenderSettings) -> tuple[Plan, GlyphSet]:
        gs = self.glyphset(style_id)
        if not gs.chars:
            raise ApiError(
                422, "style_empty", "This handwriting style has no character samples yet. Upload a sheet first."
            )
        layout = {k: v for k, v in s.to_dict().items() if k not in ("seed", "page_seeds")}
        key = f"{style_id}:{gs.key}:" + hashlib.sha256((text + json.dumps(layout, sort_keys=True)).encode()).hexdigest()
        with self._lock:
            plan = self._plans.get(key)
            if plan is not None:
                self._plans.move_to_end(key)
                return plan, gs
        plan = plan_document(text, gs, s)
        with self._lock:
            self._plans[key] = plan
            while len(self._plans) > 4:
                self._plans.popitem(last=False)
        return plan, gs

    def close(self) -> None:
        self.jobs.shutdown()
        self.lib.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


def _style(st: State, style_id: int) -> dict:
    for s in st.lib.list_styles():
        if s["id"] == style_id:
            return s
    raise not_found(f"Handwriting style {style_id}")


def _style_out(s: dict) -> StyleOut:
    return StyleOut(**{k: s[k] for k in StyleOut.model_fields})


def _sample(st: State, sample_id: int) -> dict:
    try:
        return st.lib.glyph(sample_id)
    except LibraryError:
        raise not_found(f"Sample {sample_id}") from None


def _png(img: np.ndarray) -> Response:
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise ApiError(500, "encode_failed", "Could not create the image.")
    return Response(buf.tobytes(), media_type="image/png", headers={"Cache-Control": "no-store"})


def _check_image(data: bytes) -> str:
    if not data:
        raise ApiError(422, "empty_file", "The file is empty.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format or ""
            w, h = im.size
            im.verify()
    except Exception:  # noqa: BLE001 - Pillow raises many types
        raise ApiError(422, "not_an_image", "That file is not a picture. Choose a PNG or JPG image.") from None
    if fmt not in IMAGE_FORMATS:
        raise ApiError(422, "unsupported_image", f"{fmt} pictures are not supported. Use PNG or JPG.")
    if w * h > MAX_PIXELS:
        raise ApiError(422, "image_too_large", "That picture has too many pixels. Use a smaller photo or scan.")
    return fmt


def _safe_pdf_name(name: str) -> str:
    clean = "".join(c for c in name if c not in BAD_CHARS and ord(c) >= 32)
    stem = re.sub(r"\.pdf$", "", clean, flags=re.IGNORECASE).strip(" .") or "handwritten-notes"
    if stem.split(".")[0].upper() in RESERVED:
        stem = f"notes-{stem}"
    return stem[:100] + ".pdf"


# --------------------------------------------------------------------------- app
def create_app(
    data_dir: Path | None = None,
    *,
    static_dir: Path | None = None,
    upload_limit: int = UPLOAD_LIMIT,
    on_quit=None,
) -> FastAPI:
    """Build the app. ``on_quit`` is called by POST /api/quit (the packaged app has no console)."""
    if data_dir is None:
        from .paths import data_dir as default_dir

        data_dir = default_dir()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.hwn = State(Path(data_dir), upload_limit)
        try:
            yield
        finally:
            app.state.hwn.close()

    app = FastAPI(
        title=APP_NAME,
        version=__version__,
        description="Local API: turn typed text into pages in your own handwriting. "
        'Errors always look like `{"error": {"code", "message", "details"}}`.',
        lifespan=lifespan,
    )

    app.state.last_request = time.monotonic()

    def st(request: Request) -> State:
        return request.app.state.hwn

    # ---- security: only this computer's browser, only this app's own pages
    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = request.headers.get("host", "")
        hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
        if hostname not in ALLOWED_HOSTS:
            return error_response(403, "bad_host", "Requests must come from this computer.")
        origin = request.headers.get("origin")
        if origin is not None and origin not in (f"http://{host}", f"https://{host}"):
            return error_response(403, "bad_origin", "Requests from other websites are not allowed.")
        if request.headers.get("sec-fetch-site") == "cross-site":
            return error_response(403, "bad_origin", "Requests from other websites are not allowed.")
        request.app.state.last_request = time.monotonic()
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > st(request).upload_limit + 1_000_000:
            return error_response(413, "too_large", "The request is too large.")
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def _api_error(_req, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req, exc: RequestValidationError):
        details = [
            {"field": ".".join(str(p) for p in e.get("loc", ()) if p != "body"), "message": e.get("msg", "")}
            for e in exc.errors()
        ]
        return error_response(422, "invalid_input", "The request is not valid.", details)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_req, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(LibraryError)
    async def _lib(_req, exc: LibraryError):
        return error_response(422, "library_error", str(exc))

    @app.exception_handler(Exception)
    async def _crash(_req, exc: Exception):
        log.exception("unhandled error")
        return error_response(
            500, "internal", "Something went wrong. Try again; if it keeps happening, restart the app."
        )

    # ---- general
    @app.get("/api/health", response_model=Health, tags=["app"])
    def health(request: Request):
        return Health(app=APP_NAME, version=__version__, data_dir=str(st(request).data_dir))

    @app.post("/api/quit", status_code=202, tags=["app"], summary="Close the app")
    def quit_app():
        if on_quit is None:
            raise ApiError(409, "not_supported", "This server cannot be closed from the browser.")
        threading.Timer(0.3, on_quit).start()
        return {"ok": True}

    # ---- styles
    @app.get("/api/styles", response_model=list[StyleOut], tags=["styles"])
    def list_styles(request: Request):
        return [_style_out(s) for s in st(request).lib.list_styles()]

    def _name_taken(state: State, name: str, except_id: int | None = None) -> bool:
        return any(s["name"].casefold() == name.casefold() and s["id"] != except_id for s in state.lib.list_styles())

    @app.post("/api/styles", response_model=StyleOut, status_code=201, tags=["styles"])
    def create_style(body: StyleIn, request: Request):
        state = st(request)
        name = check_style_name(body.name)
        if _name_taken(state, name):
            raise ApiError(409, "name_taken", f'A style called "{name}" already exists.', {"field": "name"})
        try:
            sid = state.lib.create_style(name)
        except LibraryError as exc:
            raise ApiError(409, "name_taken", str(exc), {"field": "name"}) from None
        return _style_out(_style(state, sid))

    @app.get("/api/styles/{style_id}", response_model=StyleDetail, tags=["styles"])
    def get_style(style_id: int, request: Request):
        state = st(request)
        s = _style(state, style_id)
        cov = state.lib.stats(style_id)
        return StyleDetail(**_style_out(s).model_dump(), coverage=Coverage(**cov))

    @app.patch("/api/styles/{style_id}", response_model=StyleOut, tags=["styles"], summary="Rename a style")
    def rename_style(style_id: int, body: StyleIn, request: Request):
        state = st(request)
        _style(state, style_id)
        name = check_style_name(body.name)
        if _name_taken(state, name, style_id):
            raise ApiError(409, "name_taken", f'A style called "{name}" already exists.', {"field": "name"})
        try:
            state.lib.update_style(style_id, name=name)
        except sqlite3.IntegrityError:
            raise ApiError(409, "name_taken", f'A style called "{name}" already exists.', {"field": "name"}) from None
        return _style_out(_style(state, style_id))

    @app.delete("/api/styles/{style_id}", status_code=204, tags=["styles"])
    def delete_style(style_id: int, request: Request):
        state = st(request)
        _style(state, style_id)
        state.lib.delete_style(style_id)
        state.invalidate(style_id)
        return Response(status_code=204)

    @app.get("/api/styles/{style_id}/coverage", response_model=Coverage, tags=["styles"])
    def coverage(style_id: int, request: Request):
        state = st(request)
        _style(state, style_id)
        return Coverage(**state.lib.stats(style_id))

    # ---- samples
    @app.get("/api/styles/{style_id}/samples", response_model=list[SampleOut], tags=["samples"])
    def list_samples(style_id: int, request: Request, state: Literal["ok", "unlabeled", "dismissed"] = "ok"):
        s = st(request)
        _style(s, style_id)
        return [SampleOut(**{k: g[k] for k in SampleOut.model_fields}) for g in s.lib.glyphs(style_id, state)]

    @app.get(
        "/api/samples/{sample_id}/image",
        tags=["samples"],
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
    )
    def sample_image(sample_id: int, request: Request):
        state = st(request)
        _sample(state, sample_id)
        a = state.lib.glyph_alpha(sample_id)
        return _png((255 - a).astype(np.uint8))

    @app.post("/api/samples/{sample_id}/label", response_model=SampleOut, tags=["samples"])
    def label_sample(sample_id: int, body: LabelIn, request: Request):
        state = st(request)
        g = _sample(state, sample_id)
        if body.char.isspace():
            raise ApiError(422, "invalid_label", "Type a visible character.", {"field": "char"})
        state.lib.label_glyph(sample_id, body.char)
        state.invalidate(g["style_id"])
        g = state.lib.glyph(sample_id)
        return SampleOut(**{k: g[k] for k in SampleOut.model_fields})

    @app.delete("/api/samples/{sample_id}", status_code=204, tags=["samples"])
    def delete_sample(sample_id: int, request: Request):
        state = st(request)
        g = _sample(state, sample_id)
        state.lib.delete_glyph(sample_id)
        state.invalidate(g["style_id"])
        return Response(status_code=204)

    # ---- sheets / sources
    @app.get("/api/styles/{style_id}/sources", response_model=list[SourceOut], tags=["sheets"])
    def list_sources(style_id: int, request: Request):
        state = st(request)
        _style(state, style_id)
        return [
            SourceOut(
                name=Path(r["path"]).name.removeprefix(SHEET_PREFIX),
                **{k: r[k] for k in ("id", "path", "kind", "status", "message")},
            )
            for r in state.lib.sources(style_id)
        ]

    @app.get(
        "/api/styles/{style_id}/sources/{source_id}/boxes",
        tags=["sheets"],
        summary="The sheet with detected character boxes drawn on it (sheet.debug_image)",
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
    )
    def source_boxes(style_id: int, source_id: int, request: Request):
        state = st(request)
        style = _style(state, style_id)
        src = next((r for r in state.lib.sources(style_id) if r["id"] == source_id), None)
        if src is None:
            raise not_found(f"Sheet {source_id}")
        try:
            rgba = load_rgba(src["path"])
        except ImageLoadError:
            raise ApiError(
                404, "file_missing", "The original picture is no longer on this computer, so boxes cannot be shown."
            ) from None
        res = split_sheet(rgba, style["sheet_order"] or None)
        return _png(cv2.cvtColor(debug_image(rgba, res), cv2.COLOR_BGR2RGB))

    def _after_job(state: State, style_id: int):
        return lambda _job: state.invalidate(style_id)

    @app.post("/api/styles/{style_id}/sheets", response_model=JobOut, status_code=202, tags=["sheets"])
    async def upload_sheet(
        style_id: int,
        request: Request,
        file: UploadFile = File(...),
        kind: Literal["sheet", "auto"] = Form(
            "sheet",
            description="sheet: always split the picture into characters. "
            "auto: a file named after one character (upper_A.png, comma.png) is one sample of it.",
        ),
    ):
        state = st(request)
        _style(state, style_id)
        data = await file.read(state.upload_limit + 1)
        if len(data) > state.upload_limit:
            raise ApiError(
                413, "too_large", f"Pictures can be up to {state.upload_limit // 2**20} MB. Use a smaller photo."
            )
        _check_image(data)
        filename = Path(file.filename or "sheet.png").name
        if kind == "sheet":
            # The library reads a character from names like "a.png"; this name says nothing.
            filename = SHEET_PREFIX + filename

        def work(ctx):
            ctx.progress(0, 1, f"Reading {Path(filename).name}")
            ctx.check()
            try:
                rep = state.lib.add_file(style_id, filename, data)
            except LibraryError as exc:
                raise JobFailed("library_error", str(exc)) from None
            ctx.progress(1, 1, "Done")
            return _report(state, style_id, rep.as_dict())

        return state.jobs.submit("sheet", work, _after_job(state, style_id)).as_dict()

    @app.post("/api/styles/{style_id}/scan", response_model=JobOut, status_code=202, tags=["sheets"])
    def scan_folder(style_id: int, body: ScanIn, request: Request):
        state = st(request)
        _style(state, style_id)
        folder = Path(body.folder.strip().strip('"'))
        if not folder.is_absolute() or not folder.is_dir():
            raise ApiError(422, "folder_not_found", f"The folder {body.folder} does not exist.", {"field": "folder"})

        def work(ctx):
            try:
                rep = state.lib.scan_folder(
                    style_id, folder, progress=lambda i, n, name: ctx.progress(i, n, name), cancelled=ctx.cancelled
                )
            except LibraryError as exc:
                raise JobFailed("library_error", str(exc)) from None
            if rep.cancelled:
                raise JobCancelled()
            return _report(state, style_id, rep.as_dict())

        return state.jobs.submit("scan", work, _after_job(state, style_id)).as_dict()

    # ---- learning from written pages
    def _learn_job(state: State, style_id: int, get_pages):
        def work(ctx):
            try:
                pages, skipped = get_pages()
            except (LibraryError, ImageLoadError) as exc:
                raise JobFailed("library_error", str(exc)) from None
            if not pages:
                reasons = "; ".join(f"{s['file']}: {s['reason']}" for s in skipped) or "no pages were given"
                raise JobFailed("nothing_to_learn", f"Nothing to learn from ({reasons}).", {"skipped": skipped})
            pics = ctx.workdir / "alignment"
            try:
                rep = train(
                    state.lib,
                    style_id,
                    pages,
                    progress=lambda i, n, msg: ctx.progress(i, n, msg),
                    cancelled=ctx.cancelled,
                    debug_dir=pics,
                )
            except LibraryError as exc:
                raise JobFailed("library_error", str(exc)) from None
            if rep.cancelled:
                raise JobCancelled()
            rep.skipped.extend(skipped)
            out = rep.as_dict()
            names = sorted(p.name for p in pics.glob("*.jpg")) if pics.exists() else []
            for page in out["pages"]:
                safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in page["name"]) + ".jpg"
                page["picture"] = f"/api/jobs/{ctx.job.id}/pictures/{safe}" if safe in names else None
            out["summary"] = (
                f"Learned {rep.kept} character samples from {len(rep.pages)} page(s)"
                + (f"; {len(out['skipped'])} skipped" if out["skipped"] else "")
                + "."
            )
            cov = state.lib.stats(style_id)
            out["coverage"] = {k: cov[k] for k in ("characters", "samples", "missing", "unlabeled")}
            return out

        return state.jobs.submit("learn", work, _after_job(state, style_id)).as_dict()

    @app.post(
        "/api/styles/{style_id}/learn",
        response_model=JobOut,
        status_code=202,
        tags=["learning"],
        summary="Learn characters from a written page (picture or PDF) and its transcript",
    )
    async def learn_page_route(
        style_id: int,
        request: Request,
        file: UploadFile = File(...),
        transcript: str = Form(
            ...,
            description="The text the page says, line by line. Put ~~ for a word you cannot read. "
            "For a PDF, separate pages with a line '=== page ==='.",
        ),
    ):
        state = st(request)
        _style(state, style_id)
        data = await file.read(state.upload_limit + 1)
        if len(data) > state.upload_limit:
            raise ApiError(
                413, "too_large", f"Files can be up to {state.upload_limit // 2**20} MB. Use a smaller photo or scan."
            )
        name = Path(file.filename or "page.png").name
        if not name.lower().endswith(".pdf"):
            _check_image(data)
        elif not data.startswith(b"%PDF"):
            raise ApiError(422, "not_a_pdf", "That file is not a PDF.")
        if not transcript.strip():
            raise ApiError(422, "empty_transcript", "Type the text of the page.", {"field": "transcript"})
        kept = state.lib.keep_page_file(style_id, name, data)
        return _learn_job(state, style_id, lambda: inputs_from_file(name, data, transcript, key=str(kept)))

    @app.post(
        "/api/styles/{style_id}/learn-folder",
        response_model=JobOut,
        status_code=202,
        tags=["learning"],
        summary="Learn from every page in a folder that has a .txt transcript next to it",
    )
    def learn_folder_route(style_id: int, body: LearnFolderIn, request: Request):
        state = st(request)
        _style(state, style_id)
        folder = Path(body.folder.strip().strip('"'))
        if not folder.is_absolute() or not folder.is_dir():
            raise ApiError(422, "folder_not_found", f"The folder {body.folder} does not exist.", {"field": "folder"})
        return _learn_job(state, style_id, lambda: inputs_from_folder(folder))

    @app.delete(
        "/api/styles/{style_id}/learned",
        tags=["learning"],
        summary="Remove every sample learned from written pages",
    )
    def forget_learned(style_id: int, request: Request):
        state = st(request)
        _style(state, style_id)
        n = state.lib.forget_pages(style_id)
        state.invalidate(style_id)
        return {"removed": n}

    @app.get(
        "/api/jobs/{job_id}/pictures/{name}",
        tags=["learning"],
        summary="A page with the characters found on it boxed (green kept, red skipped)",
        response_class=FileResponse,
        responses={200: {"content": {"image/jpeg": {}}}},
    )
    def job_picture(job_id: str, name: str, request: Request):
        state = st(request)
        _job(state, job_id)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.jpg", name):
            raise not_found("Picture")
        path = state.jobs.workdir / job_id / "alignment" / name
        if not path.is_file():
            raise not_found("Picture")
        return FileResponse(path, media_type="image/jpeg")

    def _report(state: State, style_id: int, rep: dict) -> dict:
        cov = state.lib.stats(style_id)
        return {
            **rep,
            "summary": (
                f"{rep['glyphs_added']} character samples added from {rep['processed']} file(s)"
                + (f", {rep['cached']} unchanged" if rep["cached"] else "")
                + (f", {len(rep['errors'])} problem(s)" if rep["errors"] else "")
                + (f"; {rep['needs_labels']} need labels" if rep["needs_labels"] else "")
                + "."
            ),
            "coverage": {k: cov[k] for k in ("characters", "samples", "missing", "unlabeled")},
        }

    # ---- jobs
    def _job(state: State, job_id: str):
        job = state.jobs.get(job_id)
        if job is None:
            raise not_found("Job")
        return job

    @app.get("/api/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
    def job_status(job_id: str, request: Request):
        return _job(st(request), job_id).as_dict()

    @app.post("/api/jobs/{job_id}/cancel", response_model=JobOut, tags=["jobs"])
    def job_cancel(job_id: str, request: Request):
        state = st(request)
        _job(state, job_id)
        return state.jobs.cancel(job_id).as_dict()

    @app.get(
        "/api/jobs/{job_id}/result",
        tags=["jobs"],
        summary="Download a finished render as PDF",
        response_class=FileResponse,
        responses={200: {"content": {"application/pdf": {}}}},
    )
    def job_result(job_id: str, request: Request):
        job = _job(st(request), job_id)
        if job.state != "done":
            raise ApiError(409, "not_ready", f"The job is {job.state}, so there is nothing to download yet.")
        if job.file is None or not job.file.exists():
            raise ApiError(404, "no_file", "This job has no file to download.")
        return FileResponse(job.file, media_type="application/pdf", filename=job.filename)

    # ---- documents
    @app.post("/api/missing", response_model=MissingOut, tags=["documents"])
    def missing(body: DocumentIn, request: Request):
        state = st(request)
        _style(state, body.style_id)
        gs = state.glyphset(body.style_id)
        needed = sorted(set(parse_text_chars(body.text)))
        rep = missing_report(body.text, gs)
        return MissingOut(needed=needed, missing=[MissingChar(char=c, count=n) for c, n in rep.items()])

    @app.post("/api/plan", response_model=PlanOut, tags=["documents"], summary="Count pages and missing characters")
    def plan(body: DocumentIn, request: Request):
        state = st(request)
        _style(state, body.style_id)
        s = settings_or_422(body.settings)
        p, _gs = state.plan(body.style_id, body.text, s)
        return PlanOut(pages=p.page_count, missing=dict(p.missing))

    @app.post(
        "/api/preview",
        tags=["documents"],
        summary="Render one page as PNG",
        response_class=Response,
        responses={200: {"content": {"image/png": {}}, "description": "Header X-Page-Count gives the page count"}},
    )
    def preview(body: PreviewIn, request: Request):
        state = st(request)
        _style(state, body.style_id)
        s = settings_or_422(body.settings)
        p, gs = state.plan(body.style_id, body.text, s)
        if body.page >= p.page_count:
            raise ApiError(
                422,
                "no_such_page",
                f"The document has {p.page_count} page(s).",
                {"field": "page", "pages": p.page_count},
            )
        img = render_page(p, body.page, gs, s)
        if body.width < img.shape[1]:
            h = round(img.shape[0] * body.width / img.shape[1])
            img = cv2.resize(img, (body.width, h), interpolation=cv2.INTER_AREA)
        r = _png(img)
        r.headers["X-Page-Count"] = str(p.page_count)
        r.headers["X-Page-Index"] = str(body.page)
        return r

    @app.post("/api/render", response_model=JobOut, status_code=202, tags=["documents"], summary="Make the PDF")
    def render(body: RenderIn, request: Request):
        state = st(request)
        _style(state, body.style_id)
        s = settings_or_422(body.settings)
        if not body.text.strip():
            raise ApiError(422, "empty_document", "Type some text first.", {"field": "text"})
        if not state.glyphset(body.style_id).chars:
            raise ApiError(
                422, "style_empty", "This handwriting style has no character samples yet. Upload a sheet first."
            )
        name = _safe_pdf_name(body.filename)

        def work(ctx):
            ctx.progress(0, None, "Laying out pages")
            p, gs = state.plan(body.style_id, body.text, s)
            ctx.check()
            total = p.page_count
            ctx.progress(0, total, f"Writing page 1 of {total}")
            out = ctx.workdir / name
            ctx.job.filename = name

            def prog(done, _t):
                msg = f"Writing page {done + 1} of {total}" if done < total else "Saving the PDF"
                ctx.progress(done, total, msg)

            try:
                with closing(iter_encoded_pages(p, gs, s)) as pages:  # closing stops its processes
                    res = export_pdf(
                        pages,
                        out,
                        total=total,
                        progress=prog,
                        cancelled=ctx.cancelled,
                        title=Path(name).stem,
                    )
            except ExportError as exc:
                if exc.code == "cancelled":
                    raise JobCancelled() from None
                raise JobFailed(exc.code, exc.message) from None
            ctx.job.file = res.path
            ctx.progress(total, total, "Done")
            return {"pages": res.pages, "bytes": res.bytes, "filename": name}

        return state.jobs.submit("render", work).as_dict()

    # ---- settings
    @app.get("/api/settings", response_model=SettingsInfo, tags=["settings"])
    def settings_info():
        return SettingsInfo(defaults=RenderSettings().to_dict(), presets=PRESETS, fields=SETTING_FIELDS)

    @app.post("/api/settings/validate", response_model=SettingsCheck, tags=["settings"])
    def settings_validate(body: SettingsIn):
        s, errors, notes = check_settings(body.settings)
        return SettingsCheck(valid=not errors, settings=s.to_dict(), errors=errors, notes=notes)

    if static_dir is not None:
        mount_frontend(app, Path(static_dir))
    return app


def mount_frontend(app: FastAPI, root: Path) -> None:
    """Serve the built frontend; unknown non-API paths get index.html."""
    root = root.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise ApiError(404, "not_found", "No such API endpoint.")
        f = (root / path).resolve()
        if path and f.is_file() and f.is_relative_to(root):
            return FileResponse(f)
        if not index.exists():
            raise ApiError(404, "frontend_missing", "The app's pages are missing. Reinstall the app.")
        return FileResponse(index, headers={"Cache-Control": "no-store"})
