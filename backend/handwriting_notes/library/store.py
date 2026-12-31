"""Handwriting library: styles, source images and glyphs in SQLite + files.

Layout under the data folder::

    library.db
    styles/<style id>/glyphs/<source hash>_<n>.png   (8-bit ink coverage)
    styles/<style id>/uploads/<file>                  (files added in the app)

Characters are stored as text in the database, never in file names, so
upper and lower case can never collide on Windows.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .clean import CLEAN_VERSION, ImageLoadError, load_rgba
from .extract import RawGlyph, default_baseline, glyph_from_single, glyphs_from_sheet, set_metrics
from .names import is_image, parse_name
from .sheet import DEFAULT_ORDER, split_sheet

# Characters every handwriting set should ideally have.
LOWER = "abcdefghijklmnopqrstuvwxyz"
UPPER = LOWER.upper()
DIGITS_STR = "0123456789"
COMMON_SYMBOLS = ".,!?'\"-:;()/&@%+="
STANDARD_CHARS = LOWER + UPPER + DIGITS_STR + COMMON_SYMBOLS

PROCESS_VERSION = f"c{CLEAN_VERSION}-x3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS styles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    folder TEXT,
    sheet_order TEXT NOT NULL DEFAULT '',
    metrics TEXT,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    style_id INTEGER NOT NULL REFERENCES styles(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    version TEXT NOT NULL,
    kind TEXT NOT NULL,            -- 'char' | 'sheet' | 'page' | 'error'
    status TEXT NOT NULL,          -- 'ok' | 'needs_labels' | 'error' | 'missing'
    message TEXT NOT NULL DEFAULT '',
    scale REAL,
    scanned REAL NOT NULL,
    UNIQUE(style_id, path)
);
CREATE TABLE IF NOT EXISTS glyphs (
    id INTEGER PRIMARY KEY,
    style_id INTEGER NOT NULL REFERENCES styles(id) ON DELETE CASCADE,
    source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
    char TEXT,                     -- exact character, case preserved
    suggestion TEXT,
    state TEXT NOT NULL,           -- 'ok' | 'unlabeled' | 'dismissed'
    file TEXT NOT NULL,
    baseline REAL NOT NULL,
    auto_baseline REAL NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    box TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS glyphs_style ON glyphs(style_id, state, char);
"""


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ScanReport:
    style_id: int
    folder: str
    files: int = 0
    processed: int = 0
    cached: int = 0
    errors: list[dict] = field(default_factory=list)
    needs_labels: int = 0
    glyphs_added: int = 0
    messages: list[str] = field(default_factory=list)
    cancelled: bool = False

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class LibraryError(RuntimeError):
    pass


class Library:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.root / "library.db", check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA busy_timeout=10000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------------ styles
    def _q(self, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    def _x(self, sql: str, args: Iterable = ()) -> int:
        with self._lock:
            cur = self._db.execute(sql, tuple(args))
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def list_styles(self) -> list[dict]:
        rows = self._q("SELECT * FROM styles ORDER BY id")
        out = []
        for r in rows:
            d = dict(r)
            d["metrics"] = json.loads(d["metrics"]) if d["metrics"] else None
            d["glyph_count"] = self._q("SELECT COUNT(*) n FROM glyphs WHERE style_id=? AND state='ok'", (r["id"],))[0][
                "n"
            ]
            out.append(d)
        return out

    def get_style(self, style_id: int) -> dict:
        for s in self.list_styles():
            if s["id"] == style_id:
                return s
        raise LibraryError(f"Handwriting style {style_id} does not exist.")

    def create_style(self, name: str, folder: str | None = None, sheet_order: str = DEFAULT_ORDER) -> int:
        name = name.strip() or "My handwriting"
        if self._q("SELECT 1 FROM styles WHERE name=?", (name,)):
            raise LibraryError(f'A handwriting style called "{name}" already exists. Choose another name.')
        sid = self._x(
            "INSERT INTO styles(name, folder, sheet_order, created) VALUES (?,?,?,?)",
            (name, folder, sheet_order, time.time()),
        )
        self._style_dir(sid).mkdir(parents=True, exist_ok=True)
        return sid

    def update_style(
        self, style_id: int, *, name: str | None = None, folder: str | None = None, sheet_order: str | None = None
    ) -> None:
        self.get_style(style_id)
        if name is not None:
            self._x("UPDATE styles SET name=? WHERE id=?", (name.strip(), style_id))
        if folder is not None:
            self._x("UPDATE styles SET folder=? WHERE id=?", (folder, style_id))
        if sheet_order is not None:
            self._x("UPDATE styles SET sheet_order=? WHERE id=?", (sheet_order, style_id))

    def delete_style(self, style_id: int) -> None:
        self._x("DELETE FROM glyphs WHERE style_id=?", (style_id,))
        self._x("DELETE FROM sources WHERE style_id=?", (style_id,))
        self._x("DELETE FROM styles WHERE id=?", (style_id,))
        shutil.rmtree(self._style_dir(style_id), ignore_errors=True)

    def _style_dir(self, style_id: int) -> Path:
        return self.root / "styles" / str(style_id)

    # ------------------------------------------------------------------ scanning
    def scan_folder(
        self,
        style_id: int,
        folder: str | Path,
        progress: Callable[[int, int, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> ScanReport:
        """Import every image under ``folder``. Unchanged files are skipped."""
        style = self.get_style(style_id)
        folder = Path(folder).resolve()
        rep = ScanReport(style_id, str(folder))
        if not folder.exists():
            raise LibraryError(
                f"The folder {folder} does not exist. Choose the folder that holds your handwriting images."
            )
        files = sorted(p for p in folder.rglob("*") if p.is_file() and is_image(p) and not p.name.startswith("."))
        rep.files = len(files)
        if not files:
            raise LibraryError(f"No images were found in {folder}. Add PNG or JPG pictures of your handwriting.")
        self.update_style(style_id, folder=str(folder))
        # Single-character files share one scale per folder (see _import_chars).
        singles: dict[Path, list[Path]] = {}
        for i, f in enumerate(files):
            if cancelled and cancelled():
                rep.cancelled = True
                break
            if progress:
                progress(i, len(files), f.name)
            nm = parse_name(f, folder)
            if nm.char or nm.suggestion:
                singles.setdefault(f.parent, []).append(f)
                continue
            self._import_sheet(style, f, rep)
        for _parent, group in singles.items():
            if rep.cancelled:
                break
            self._import_chars(style, group, folder, rep)
        # Files that disappeared keep their glyphs, but are marked.
        present = {str(f) for f in files}
        for r in self._q("SELECT id, path FROM sources WHERE style_id=? AND kind != 'page'", (style_id,)):
            if r["path"].startswith(str(folder)) and r["path"] not in present:
                self._x(
                    "UPDATE sources SET status='missing', message='File no longer in the folder' WHERE id=?", (r["id"],)
                )
        self.refresh_metrics(style_id)
        if progress:
            progress(len(files), len(files), "done")
        return rep

    def _cached(self, style_id: int, path: Path, sha: str) -> bool:
        r = self._q("SELECT sha256, version FROM sources WHERE style_id=? AND path=?", (style_id, str(path)))
        return bool(r) and r[0]["sha256"] == sha and r[0]["version"] == PROCESS_VERSION

    def _reset_source(
        self, style_id: int, path: Path, sha: str, kind: str, status: str, message: str, scale: float | None
    ) -> int:
        old = self._q("SELECT id FROM sources WHERE style_id=? AND path=?", (style_id, str(path)))
        if old:
            sid = old[0]["id"]
            for g in self._q("SELECT file FROM glyphs WHERE source_id=?", (sid,)):
                (self._style_dir(style_id) / "glyphs" / g["file"]).unlink(missing_ok=True)
            self._x("DELETE FROM glyphs WHERE source_id=?", (sid,))
            self._x(
                "UPDATE sources SET sha256=?, version=?, kind=?, status=?, message=?, scale=?, scanned=? WHERE id=?",
                (sha, PROCESS_VERSION, kind, status, message, scale, time.time(), sid),
            )
            return sid
        return self._x(
            "INSERT INTO sources(style_id, path, sha256, version, kind, status, message, scale, scanned)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (style_id, str(path), sha, PROCESS_VERSION, kind, status, message, scale, time.time()),
        )

    def _save_glyph(self, style_id: int, source_id: int, sha: str, g: RawGlyph, seq: int) -> int:
        gdir = self._style_dir(style_id) / "glyphs"
        gdir.mkdir(parents=True, exist_ok=True)
        fname = f"{sha[:12]}_{seq:04d}.png"
        ok, buf = cv2.imencode(".png", g.alpha)
        if not ok:
            raise LibraryError("Could not save a processed character image.")
        (gdir / fname).write_bytes(buf.tobytes())
        state = "ok" if g.char else "unlabeled"
        h, w = g.alpha.shape
        return self._x(
            "INSERT INTO glyphs(style_id, source_id, char, suggestion, state, file, baseline, auto_baseline,"
            " width, height, box, seq, created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                style_id,
                source_id,
                g.char,
                g.suggestion,
                state,
                fname,
                g.baseline,
                g.baseline,
                w,
                h,
                json.dumps(list(g.box)),
                seq,
                time.time(),
            ),
        )

    def _import_sheet(self, style: dict, path: Path, rep: ScanReport, order: str | None = None) -> None:
        try:
            sha = file_sha256(path)
        except OSError as exc:
            rep.errors.append({"file": str(path), "error": f"Could not open the file: {exc}"})
            return
        if self._cached(style["id"], path, sha):
            rep.cached += 1
            return
        try:
            rgba = load_rgba(path)
        except ImageLoadError as exc:
            self._reset_source(style["id"], path, sha, "error", "error", str(exc), None)
            rep.errors.append({"file": str(path), "error": f"{exc} Replace or remove this file."})
            return
        res = split_sheet(rgba, order if order is not None else (style["sheet_order"] or DEFAULT_ORDER))
        if not res.groups:
            self._reset_source(style["id"], path, sha, "sheet", "error", res.message, None)
            rep.errors.append({"file": str(path), "error": res.message})
            return
        glyphs, scale, _ = glyphs_from_sheet(res)
        status = "ok" if res.order_matched else "needs_labels"
        src = self._reset_source(style["id"], path, sha, "sheet", status, res.message, scale)
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for g in glyphs:
                    self._save_glyph(style["id"], src, sha, g, g.order)
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        rep.processed += 1
        rep.glyphs_added += len(glyphs)
        if not res.order_matched:
            rep.needs_labels += len(glyphs)
        rep.messages.append(f"{path.name}: {res.message}")

    def _import_chars(self, style: dict, files: list[Path], root: Path, rep: ScanReport) -> None:
        """Single-character images. One scale for the whole folder.

        The scale comes from x-height letters (a, c, e, m, n, o, ...) when the
        folder has them, so every letter keeps its real size relative to the
        others.
        """
        todo = []
        for f in files:
            try:
                sha = file_sha256(f)
            except OSError as exc:
                rep.errors.append({"file": str(f), "error": f"Could not open the file: {exc}"})
                continue
            if self._cached(style["id"], f, sha):
                rep.cached += 1
                continue
            todo.append((f, sha))
        if not todo:
            return
        loaded = []
        for f, sha in todo:
            try:
                rgba = load_rgba(f)
            except ImageLoadError as exc:
                self._reset_source(style["id"], f, sha, "error", "error", str(exc), None)
                rep.errors.append({"file": str(f), "error": f"{exc} Replace or remove this file."})
                continue
            loaded.append((f, sha, rgba, parse_name(f, root)))
        # Measure source x-height from the x-height letters in this folder.
        xh = []
        for _f, _sha, rgba, nm in loaded:
            ch = nm.char or nm.suggestion
            if ch and ch in "acemnorsuvwxz":
                g, _ = glyph_from_single(rgba, ch, None, scale=1.0)
                if g is not None:
                    xh.append(g.alpha.shape[0])
        scale = (64.0 / float(np.median(xh))) if len(xh) >= 2 else None
        for f, sha, rgba, nm in loaded:
            g, used = glyph_from_single(rgba, nm.char, nm.suggestion, scale)
            if g is None:
                self._reset_source(style["id"], f, sha, "char", "error", "No ink found in this image.", None)
                rep.errors.append({"file": str(f), "error": "No handwriting was found in this image. Replace it."})
                continue
            status = "ok" if nm.char else "needs_labels"
            src = self._reset_source(style["id"], f, sha, "char", status, nm.reason, used)
            self._save_glyph(style["id"], src, sha, g, nm.sample)
            rep.processed += 1
            rep.glyphs_added += 1
            if not nm.char:
                rep.needs_labels += 1

    def add_file(self, style_id: int, filename: str, data: bytes, as_char: str | None = None) -> ScanReport:
        """Copy an uploaded image into the library and process it."""
        style = self.get_style(style_id)
        up = self._style_dir(style_id) / "uploads"
        up.mkdir(parents=True, exist_ok=True)
        safe = "".join(c for c in Path(filename).name if c not in '<>:"/\\|?*') or "upload.png"
        dest = up / safe
        n = 1
        while dest.exists():
            dest = up / f"{Path(safe).stem}_{n}{Path(safe).suffix}"
            n += 1
        dest.write_bytes(data)
        rep = ScanReport(style_id, str(up), files=1)
        if as_char:
            try:
                rgba = load_rgba(dest)
            except ImageLoadError as exc:
                dest.unlink(missing_ok=True)
                raise LibraryError(f"{exc} Choose a PNG or JPG picture.") from exc
            sha = file_sha256(dest)
            # Match the size of the existing set (one scale per set).
            raw, _ = glyph_from_single(rgba, as_char, None, 1.0)
            target = self._target_height(style_id, as_char)
            scale = (target / raw.alpha.shape[0]) if (raw is not None and target) else None
            g, used = glyph_from_single(rgba, as_char, None, scale)
            if g is None:
                dest.unlink(missing_ok=True)
                raise LibraryError("No handwriting was found in that picture.")
            src = self._reset_source(style_id, dest, sha, "char", "ok", "added in the app", used)
            self._save_glyph(style_id, src, sha, g, 1)
            rep.processed = rep.glyphs_added = 1
        elif parse_name(dest).char or parse_name(dest).suggestion:
            self._import_chars(style, [dest], up, rep)
        else:
            self._import_sheet(style, dest, rep)
        self.refresh_metrics(style_id)
        return rep

    def _target_height(self, style_id: int, ch: str) -> float | None:
        """Expected height in library pixels for a new sample of ``ch``."""
        same = [r["height"] for r in self.glyphs(style_id) if r["char"] == ch]
        if same:
            return float(np.median(same))
        m = self.get_style(style_id)["metrics"]
        if not m:
            return None
        from .names import ASCENDER_CHARS, CAPITALS, DESCENDER_CHARS, DIGITS, X_HEIGHT_CHARS

        if ch in X_HEIGHT_CHARS:
            return m["x_height"]
        if ch in DESCENDER_CHARS:
            return m["x_height"] + m["descender"]
        if ch in ASCENDER_CHARS:
            return m["ascender"]
        if ch in CAPITALS or ch in DIGITS:
            return m["cap_height"]
        return None

    # ------------------------------------------------------------------ glyph edits
    def glyphs(self, style_id: int, state: str | None = "ok") -> list[dict]:
        if state:
            rows = self._q(
                "SELECT * FROM glyphs WHERE style_id=? AND state=? ORDER BY char, source_id, seq", (style_id, state)
            )
        else:
            rows = self._q("SELECT * FROM glyphs WHERE style_id=? ORDER BY char, source_id, seq", (style_id,))
        return [dict(r) for r in rows]

    def glyph(self, glyph_id: int) -> dict:
        r = self._q("SELECT * FROM glyphs WHERE id=?", (glyph_id,))
        if not r:
            raise LibraryError("That character sample no longer exists. Rescan the library.")
        return dict(r[0])

    def glyph_alpha(self, glyph_id: int) -> np.ndarray:
        g = self.glyph(glyph_id)
        return self._read_alpha(g["style_id"], g["file"])

    def _read_alpha(self, style_id: int, fname: str) -> np.ndarray:
        p = self._style_dir(style_id) / "glyphs" / fname
        a = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE) if p.exists() else None
        if a is None:
            raise LibraryError(f"A processed character image is missing ({fname}). Use Rescan to rebuild it.")
        return a

    def label_glyph(self, glyph_id: int, char: str) -> None:
        if not char or len(char) != 1 or char.isspace():
            raise LibraryError("Type exactly one character as the label.")
        g = self.glyph(glyph_id)
        base = g["baseline"]
        if g["state"] != "ok":
            src = self._q("SELECT kind FROM sources WHERE id=?", (g["source_id"],))
            # Rows on free-form pages are not reliable enough for small marks,
            # so punctuation uses its standard position (the user can drag it).
            if (src and src[0]["kind"] == "char") or not char.isalnum():
                base = default_baseline(char, self._read_alpha(g["style_id"], g["file"]))
        self._x(
            "UPDATE glyphs SET char=?, state='ok', baseline=?, auto_baseline=? WHERE id=?", (char, base, base, glyph_id)
        )
        self.refresh_metrics(g["style_id"])

    def merge_glyphs(self, glyph_ids: list[int], char: str) -> int:
        """Join several pieces from one image into one character (e.g. the two dots of a colon)."""
        if len(glyph_ids) < 2:
            raise LibraryError("Choose at least two pieces to join.")
        gs = [self.glyph(i) for i in glyph_ids]
        if len({g["source_id"] for g in gs}) != 1 or gs[0]["source_id"] is None:
            raise LibraryError("Only pieces from the same picture can be joined.")
        src = self._q("SELECT * FROM sources WHERE id=?", (gs[0]["source_id"],))[0]
        if not Path(src["path"]).exists():
            raise LibraryError("The original picture is no longer available, so these pieces cannot be joined.")
        from .clean import crop_and_upscale, ink_darkness, trim

        dk = ink_darkness(load_rgba(src["path"]))
        boxes = [json.loads(g["box"]) for g in gs]
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
        for b in boxes:
            mask[b[1] - y0 : b[1] + b[3] - y0, b[0] - x0 : b[0] + b[2] - x0] = 255
        alpha, _ = crop_and_upscale(dk, (x0, y0, x1 - x0, y1 - y0), mask, float(src["scale"] or 1.0))
        alpha, _, _ = trim(alpha)
        g = RawGlyph(char, None, alpha, default_baseline(char, alpha), (x0, y0, x1 - x0, y1 - y0))
        seq = 10000 + min(x["seq"] for x in gs)
        new_id = self._save_glyph(gs[0]["style_id"], src["id"], src["sha256"] + "m", g, seq)
        for x in gs:
            self._x("UPDATE glyphs SET state='dismissed' WHERE id=?", (x["id"],))
        self.refresh_metrics(gs[0]["style_id"])
        return new_id

    def set_baseline(self, glyph_id: int, baseline: float | None) -> None:
        """Move the writing line of one sample (None = back to automatic)."""
        g = self.glyph(glyph_id)
        val = g["auto_baseline"] if baseline is None else float(baseline)
        if not (-g["height"] <= val <= 2 * g["height"]):
            raise LibraryError("The baseline must be near the character. Drag it closer.")
        self._x("UPDATE glyphs SET baseline=? WHERE id=?", (val, glyph_id))
        self.refresh_metrics(g["style_id"])

    def delete_glyph(self, glyph_id: int) -> None:
        g = self.glyph(glyph_id)
        # Mark dismissed rather than delete, so a rescan does not bring it back.
        self._x("UPDATE glyphs SET state='dismissed' WHERE id=?", (glyph_id,))
        self.refresh_metrics(g["style_id"])

    def restore_glyph(self, glyph_id: int) -> None:
        g = self.glyph(glyph_id)
        self._x("UPDATE glyphs SET state=? WHERE id=?", ("ok" if g["char"] else "unlabeled", glyph_id))
        self.refresh_metrics(g["style_id"])

    def dismiss_unlabeled(self, style_id: int, source_id: int | None = None) -> int:
        if source_id is None:
            return self._x("UPDATE glyphs SET state='dismissed' WHERE style_id=? AND state='unlabeled'", (style_id,))
        return self._x(
            "UPDATE glyphs SET state='dismissed' WHERE style_id=? AND source_id=? AND state='unlabeled'",
            (style_id, source_id),
        )

    def replace_glyph(self, glyph_id: int, filename: str, data: bytes) -> int:
        """Swap one sample for a new picture of the same character."""
        g = self.glyph(glyph_id)
        if not g["char"]:
            raise LibraryError("Label this sample before replacing it.")
        self.add_file(g["style_id"], filename, data, as_char=g["char"])
        self.delete_glyph(glyph_id)
        return self._q("SELECT MAX(id) n FROM glyphs WHERE style_id=?", (g["style_id"],))[0]["n"]

    def signature(self, style_id: int) -> str:
        """A cheap fingerprint of a style's usable samples; changes whenever they change."""
        r = self._q(
            "SELECT COUNT(*) n, COALESCE(MAX(id), 0) mx, COALESCE(SUM(id * 7 + baseline), 0) sm,"
            " COALESCE(SUM(unicode(char) * (id % 97 + 1)), 0) ch FROM glyphs WHERE style_id=? AND state='ok'",
            (style_id,),
        )[0]
        m = self._q("SELECT metrics FROM styles WHERE id=?", (style_id,))
        return f"{r['n']}:{r['mx']}:{r['sm']:.3f}:{r['ch']}:{hash(m[0]['metrics'] if m else None)}"

    # ------------------------------------------------------------------ learning from written pages
    def reference_samples(self, style_id: int, kinds: tuple[str, ...] = ("sheet", "char")) -> dict[str, list]:
        """Samples from sources of the given kinds: char -> [(alpha, baseline), ...]."""
        marks = ",".join("?" * len(kinds))
        rows = self._q(
            f"SELECT g.char, g.file, g.baseline FROM glyphs g LEFT JOIN sources s ON s.id = g.source_id"
            f" WHERE g.style_id=? AND g.state='ok' AND (s.kind IN ({marks}) OR s.id IS NULL)",
            (style_id, *kinds),
        )
        out: dict[str, list] = {}
        for r in rows:
            try:
                out.setdefault(r["char"], []).append((self._read_alpha(style_id, r["file"]), r["baseline"]))
            except LibraryError:
                continue
        return out

    def keep_page_file(self, style_id: int, filename: str, data: bytes) -> Path:
        """Keep an uploaded written page with the style, so its key names a real file."""
        d = self._style_dir(style_id) / "pages"
        d.mkdir(parents=True, exist_ok=True)
        safe = "".join(c for c in Path(filename).name if c not in '<>:"/\\|?*') or "page.png"
        dest = d / safe
        n = 1
        while dest.exists() and dest.read_bytes() != data:
            dest = d / f"{Path(safe).stem}_{n}{Path(safe).suffix}"
            n += 1
        dest.write_bytes(data)
        return dest

    def save_learned(self, style_id: int, key: str, sha: str, glyphs: list[RawGlyph], message: str) -> int:
        """Store characters learned from one written page, replacing earlier learning from it.

        ``key`` names the page (file path, plus '#page N' inside a PDF). Returns the source id.
        """
        self.get_style(style_id)
        status = "ok" if glyphs else "error"
        src = self._reset_source(style_id, Path(key), sha, "page", status, message, None)
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for i, g in enumerate(glyphs):
                    self._save_glyph(style_id, src, sha, g, i)
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return src

    def forget_pages(self, style_id: int) -> int:
        """Remove everything learned from written pages. Returns the number of samples removed."""
        n = 0
        for r in self._q("SELECT id FROM sources WHERE style_id=? AND kind='page'", (style_id,)):
            for g in self._q("SELECT file FROM glyphs WHERE source_id=?", (r["id"],)):
                (self._style_dir(style_id) / "glyphs" / g["file"]).unlink(missing_ok=True)
                n += 1
            self._x("DELETE FROM glyphs WHERE source_id=?", (r["id"],))
            self._x("DELETE FROM sources WHERE id=?", (r["id"],))
        self.refresh_metrics(style_id)
        return n

    def sources(self, style_id: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM sources WHERE style_id=? ORDER BY path", (style_id,))]

    # ------------------------------------------------------------------ stats
    def refresh_metrics(self, style_id: int) -> dict | None:
        rows = self.glyphs(style_id)
        if not rows:
            self._x("UPDATE styles SET metrics=NULL WHERE id=?", (style_id,))
            return None
        trip = []
        for r in rows:
            try:
                trip.append((r["char"], self._read_alpha(style_id, r["file"]), r["baseline"]))
            except LibraryError:
                continue
        m = set_metrics(trip).as_dict()
        self._x("UPDATE styles SET metrics=? WHERE id=?", (json.dumps(m), style_id))
        return m

    def stats(self, style_id: int) -> dict:
        rows = self.glyphs(style_id)
        counts = Counter(r["char"] for r in rows)
        unl = self._q("SELECT COUNT(*) n FROM glyphs WHERE style_id=? AND state='unlabeled'", (style_id,))[0]["n"]
        missing = [c for c in STANDARD_CHARS if counts.get(c, 0) == 0]
        return {
            "characters": len(counts),
            "samples": sum(counts.values()),
            "per_char": dict(sorted(counts.items())),
            "missing": missing,
            "missing_groups": {
                "lowercase": [c for c in missing if c in LOWER],
                "uppercase": [c for c in missing if c in UPPER],
                "digits": [c for c in missing if c in DIGITS_STR],
                "symbols": [c for c in missing if c in COMMON_SYMBOLS],
            },
            "single_sample": sorted(c for c, n in counts.items() if n == 1),
            "unlabeled": unl,
            "metrics": self.get_style(style_id)["metrics"],
        }
