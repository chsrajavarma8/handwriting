"""Cut glyphs out of source images at a common "library" resolution.

Every source image is resampled with ONE scale, chosen so that its lower-case
x-height becomes ``LIB_X_HEIGHT`` pixels. Letters therefore keep their true
relative sizes ("a" smaller than "A" and "l"), and photos taken from
different distances still match each other.

Baselines on sheets are fitted along each written row (robust line fit
through the bottoms of letters that sit on the line), so letters with
descenders (g j p q y) hang below the line by the right amount.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .clean import Darkness, crop_and_upscale, ink_darkness, trim
from .names import (
    ASCENDER_CHARS,
    BASE_MARKS,
    CAPITALS,
    DESCENDER_CHARS,
    DIGITS,
    HIGH_MARKS,
    MID_MARKS,
    X_HEIGHT_CHARS,
)
from .sheet import Blob, SheetResult

LIB_X_HEIGHT = 64  # pixels of lower-case x-height in the stored library images


@dataclass
class RawGlyph:
    char: str | None  # confirmed character
    suggestion: str | None  # needs user confirmation
    alpha: np.ndarray  # uint8 coverage at library resolution, trimmed
    baseline: float  # y of the writing line within ``alpha`` (may be outside it)
    box: tuple[int, int, int, int]  # source pixels (x, y, w, h)
    row: int = -1
    order: int = 0  # position on the sheet, for stable ordering


def _theil_sen(xs: np.ndarray, ys: np.ndarray) -> tuple[float, float]:
    """Robust straight line y = a + b*x (ignores a few outliers)."""
    if len(xs) < 2:
        return (float(ys[0]) if len(ys) else 0.0), 0.0
    slopes = []
    for i in range(len(xs)):
        for j in range(i + 1, len(xs)):
            if xs[j] != xs[i]:
                slopes.append((ys[j] - ys[i]) / (xs[j] - xs[i]))
    b = float(np.median(slopes)) if slopes else 0.0
    b = float(np.clip(b, -0.15, 0.15))  # rows are never steeper than ~8 degrees
    a = float(np.median(ys - b * xs))
    return a, b


def _sits_on_line(ch: str | None) -> bool:
    if ch is None:
        return True
    return ch not in DESCENDER_CHARS and ch not in HIGH_MARKS and ch not in MID_MARKS and ch not in ",;"


def source_x_height(blobs: list[Blob], labels: list[str | None]) -> tuple[float, bool]:
    """x-height of a source image in its own pixels. Returns (value, measured)."""
    xh = [b.h for b, c in zip(blobs, labels) if c in X_HEIGHT_CHARS]
    if len(xh) >= 3:
        return float(np.median(xh)), True
    caps = [b.h for b, c in zip(blobs, labels) if c in CAPITALS or c in DIGITS]
    if len(caps) >= 3:
        return float(np.median(caps)) * 0.62, True
    # Unknown text: most components in running writing are x-height letters.
    hs = [b.h for b in blobs]
    return (float(np.median(hs)) * 0.9 if hs else 20.0), False


def glyph_baseline_src(res: SheetResult, b: Blob, labels_per_blob: dict[int, str | None]) -> float:
    """Where the writing line is under blob ``b``, in source pixels.

    On a sample sheet each group is written at its own height (there are no
    ruled lines), so one straight line per row does not fit. A letter that
    rests on the line uses its own ink bottom. Letters that hang below the
    line (g j p q y, Q, commas) and unlabelled pieces use a line fitted
    through their nearest on-line neighbours, which keeps their real depth.
    """
    lab = labels_per_blob.get(id(b))
    if lab is not None and _sits_on_line(lab) and lab != "Q":
        return float(b.y1)
    row = next((r for r in res.rows if r.index == b.row), None)
    if row is None:
        return float(b.y1)
    near = [
        q
        for q in row.blobs
        if q is not b and _sits_on_line(labels_per_blob.get(id(q))) and labels_per_blob.get(id(q)) is not None
    ]
    if not near:
        near = [q for q in row.blobs if q is not b]
    if not near:
        return float(b.y1)
    near.sort(key=lambda q: abs(q.cx - b.cx))
    near = near[:6]
    a, slope = _theil_sen(np.array([q.cx for q in near]), np.array([float(q.y1) for q in near]))
    return a + slope * b.cx


def glyphs_from_sheet(res: SheetResult, labels: list[str | None] | None = None) -> tuple[list[RawGlyph], float, bool]:
    """Turn a split sheet into library glyphs. ``labels`` gives one per group."""
    labels = labels if labels is not None else res.labels
    blob_label: dict[int, str | None] = {}
    flat_blobs, flat_labels = [], []
    for g, lab in zip(res.groups, labels):
        for b in g:
            blob_label[id(b)] = lab
            flat_blobs.append(b)
            flat_labels.append(lab)
    xh, measured = source_x_height(flat_blobs, flat_labels)
    scale = LIB_X_HEIGHT / max(xh, 1.0)
    owner = np.zeros(res.darkness.dark.shape, np.int32)
    for k, b in enumerate(flat_blobs):
        region = owner[b.y : b.y1, b.x : b.x1]
        region[b.mask > 0] = k + 1
    out: list[RawGlyph] = []
    for k, b in enumerate(flat_blobs):
        base_src = glyph_baseline_src(res, b, blob_label)
        others = (owner != 0) & (owner != k + 1)
        out.append(_make(res.darkness, b, blob_label[id(b)], None, scale, base_src, k, others))
    return out, scale, measured


def _make(
    dk: Darkness, b: Blob, char, suggestion, scale: float, base_src: float, order: int, others: np.ndarray | None = None
) -> RawGlyph:
    alpha, (ox, oy) = crop_and_upscale(dk, (b.x, b.y, b.w, b.h), b.mask, scale, others=others)
    alpha, tx, ty = trim(alpha)
    baseline = (base_src - oy) * scale - ty
    return RawGlyph(char, suggestion, alpha, float(baseline), (b.x, b.y, b.w, b.h), b.row, order)


def default_baseline(ch: str | None, alpha: np.ndarray, x_height: float = LIB_X_HEIGHT) -> float:
    """Where the writing line is for a glyph cut from its own image.

    Used for single-character files, which carry no line information.
    """
    h = alpha.shape[0]
    if ch is None:
        return float(h)
    if ch in DESCENDER_CHARS:
        return min(float(h), x_height * (1.0 if ch != "j" else 1.25))
    if ch == ",":
        return min(float(h), 0.45 * h)
    if ch == ";":
        return h - 0.4 * min(h, x_height * 0.5)
    if ch in HIGH_MARKS:
        return 1.45 * x_height  # top of mark at about cap height
    if ch in MID_MARKS:
        return h / 2 + 0.5 * x_height
    if ch in "()[]{}|":
        return h - 0.12 * h
    return float(h)


def glyph_from_single(
    rgba: np.ndarray,
    char: str | None,
    suggestion: str | None,
    scale: float | None = None,
) -> tuple[RawGlyph | None, float]:
    """One glyph from an image holding a single character (all of its ink)."""
    dk = ink_darkness(rgba)
    mask = (dk.dark > dk.threshold).astype(np.uint8) * 255
    ys, xs = np.nonzero(mask)
    if ys.size < 4:
        return None, scale or 1.0
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    h = y1 - y0
    if scale is None:
        ch = char or suggestion
        if ch in X_HEIGHT_CHARS:
            scale = LIB_X_HEIGHT / h
        elif ch in ASCENDER_CHARS or ch in CAPITALS or ch in DIGITS:
            scale = LIB_X_HEIGHT * 1.6 / h
        else:
            scale = LIB_X_HEIGHT / max(h, 1)
    blob = Blob(x0, y0, x1 - x0, h, mask[y0:y1, x0:x1], int((mask > 0).sum()))
    alpha, _ = crop_and_upscale(dk, (blob.x, blob.y, blob.w, blob.h), None, scale)
    alpha, _, _ = trim(alpha)
    g = RawGlyph(char, suggestion, alpha, 0.0, (x0, y0, x1 - x0, h))
    g.baseline = default_baseline(char or suggestion, alpha)
    return g, scale


@dataclass
class SetMetrics:
    """Shared measurements of one handwriting set (library pixels)."""

    x_height: float
    cap_height: float
    ascender: float
    descender: float
    stroke: float  # typical pen stroke width

    def as_dict(self) -> dict:
        return {k: round(float(v), 2) for k, v in self.__dict__.items()}


def stroke_width(alpha: np.ndarray) -> float:
    m = (alpha > 110).astype(np.uint8)
    if m.sum() < 4:
        return 4.0
    dist = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    # Ridge of the distance map = half stroke width.
    ridge = dist[dist >= max(1.0, np.percentile(dist[m > 0], 70))]
    return float(2 * np.median(ridge)) if ridge.size else 4.0


def set_metrics(glyphs: list[tuple[str, np.ndarray, float]]) -> SetMetrics:
    """Compute set metrics from (char, alpha, baseline) triples."""

    def tops(chars):
        return [base for c, a, base in glyphs if c in chars]

    def depths(chars):
        return [a.shape[0] - base for c, a, base in glyphs if c in chars]

    xh = np.median(tops(X_HEIGHT_CHARS)) if tops(X_HEIGHT_CHARS) else LIB_X_HEIGHT
    cap = np.median(tops(CAPITALS)) if tops(CAPITALS) else xh * 1.55
    asc = np.median(tops(ASCENDER_CHARS)) if tops(ASCENDER_CHARS) else cap * 1.05
    desc = np.median(depths(DESCENDER_CHARS)) if depths(DESCENDER_CHARS) else xh * 0.55
    strokes = [stroke_width(a) for c, a, _ in glyphs[:: max(1, len(glyphs) // 40)]]
    sw = float(np.median(strokes)) if strokes else 4.0
    return SetMetrics(float(xh), float(cap), float(asc), float(max(desc, 0.2 * xh)), sw)


__all__ = [
    "LIB_X_HEIGHT",
    "RawGlyph",
    "SetMetrics",
    "glyphs_from_sheet",
    "glyph_from_single",
    "set_metrics",
    "default_baseline",
    "BASE_MARKS",
]
