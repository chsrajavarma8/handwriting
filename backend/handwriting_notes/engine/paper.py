"""Paper backgrounds: plain, ruled, light blue ruled, margin-lined and grid.

Paper is drawn (lines are not text), with a faint fibre texture so the page
does not look like flat digital white.
"""

from __future__ import annotations

import threading

import cv2
import numpy as np

from .noise import rng_for
from .settings import MM, Geometry, RenderSettings

WHITE = np.array([250, 249, 245], np.float32)
RULE_GRAY = np.array([168, 180, 198], np.float32)
RULE_BLUE = np.array([128, 172, 222], np.float32)
MARGIN_RED = np.array([226, 120, 128], np.float32)
GRID = np.array([186, 206, 228], np.float32)


def rule_rows(g: Geometry) -> list[float]:
    """y of every ruled line: the writing lines, continued up and down the page."""
    ys = []
    y = g.first_baseline
    while y - g.line_px > 0.5 * g.line_px:
        y -= g.line_px
    while y < g.height - 0.4 * g.line_px:
        ys.append(y)
        y += g.line_px
    return ys


def _hline(img: np.ndarray, y: float, color: np.ndarray, thick: float, strength: float = 1.0) -> None:
    # Anti-aliased horizontal line of fractional thickness.
    h = img.shape[0]
    y0, y1 = y - thick / 2, y + thick / 2
    for r in range(max(0, int(np.floor(y0))), min(h, int(np.ceil(y1)) + 1)):
        cover = max(0.0, min(r + 1, y1) - max(r, y0)) * strength
        if cover > 0:
            img[r] = img[r] * (1 - cover) + color * cover


def _vline(img: np.ndarray, x: float, color: np.ndarray, thick: float, strength: float = 1.0) -> None:
    w = img.shape[1]
    x0, x1 = x - thick / 2, x + thick / 2
    for c in range(max(0, int(np.floor(x0))), min(w, int(np.ceil(x1)) + 1)):
        cover = max(0.0, min(c + 1, x1) - max(c, x0)) * strength
        if cover > 0:
            img[:, c] = img[:, c] * (1 - cover) + color * cover


_last: tuple[tuple, np.ndarray, np.ndarray] | None = None
_last_lock = threading.Lock()


def paper_for(g: Geometry, s: RenderSettings) -> tuple[np.ndarray, np.ndarray]:
    """The sheet as float32 (to ink on) and as uint8 (finished bare paper), both read-only.

    Every page of a document uses the same sheet, so the last one is kept
    (about 130 MB) instead of being drawn again for each page.
    """
    global _last
    key = (s.paper, g.width, g.height, g.left, g.line_px, g.first_baseline)
    with _last_lock:
        if _last is None or _last[0] != key:
            _last = None  # free the old sheet before drawing the new one
            sheet = make_paper(g, s)
            blank = np.clip(sheet, 0, 255).astype(np.uint8)
            sheet.flags.writeable = blank.flags.writeable = False
            _last = (key, sheet, blank)
        return _last[1], _last[2]


def forget_paper() -> None:
    """Free the kept sheet (it is drawn again when next needed)."""
    global _last
    with _last_lock:
        _last = None


def make_paper(g: Geometry, s: RenderSettings) -> np.ndarray:
    """Float32 RGB page (0-255)."""
    rng = rng_for("paper", g.width, g.height)  # same paper texture on every page
    img = np.empty((g.height, g.width, 3), np.float32)
    img[:] = WHITE
    # Fibre texture: low-contrast blurred noise, identical for every render.
    small = rng.normal(0, 1, (g.height // 4, g.width // 4)).astype(np.float32)
    small = cv2.GaussianBlur(small, (0, 0), 1.2)
    tex = cv2.resize(small, (g.width, g.height), interpolation=cv2.INTER_LINEAR)
    img *= (1 + 0.006 * tex)[..., None]
    if s.paper in ("ruled", "ruled_blue", "margin"):
        color = RULE_BLUE if s.paper == "ruled_blue" else RULE_GRAY
        for y in rule_rows(g):
            _hline(img, y, color, 2.2, 0.85)
    if s.paper == "margin":
        x = g.left - 4 * MM
        _vline(img, x, MARGIN_RED, 2.4, 0.9)
        _vline(img, x + 5.5, MARGIN_RED, 1.6, 0.6)
    if s.paper == "grid":
        step = 5 * MM
        y = g.first_baseline % step
        x = g.left % step
        while y < g.height:
            _hline(img, y, GRID, 1.6, 0.8)
            y += step
        while x < g.width:
            _vline(img, x, GRID, 1.6, 0.8)
            x += step
    return img
