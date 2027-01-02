"""In-memory handwriting set used by the renderer."""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field

import cv2
import numpy as np

from ..library.extract import LIB_X_HEIGHT

# Characters whose separate small parts are real (dots, marks).
MULTI_PART = set("ijIJ!?;:\"%=&'\u00f7")


def clean_fragments(alpha: np.ndarray, ch: str) -> np.ndarray:
    """Remove stray specks (bits of a neighbouring letter) from a sample."""
    m = (alpha > 40).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 2:
        return alpha
    total = float(st[1:, 4].sum())
    main = 1 + int(np.argmax(st[1:, 4]))
    mx0, mx1 = st[main, 0], st[main, 0] + st[main, 2]
    small = []
    for i in range(1, n):
        if i == main:
            continue
        area = st[i, 4]
        if ch in MULTI_PART:
            if area < 0.02 * total:
                small.append(i)
            continue
        x0, x1 = st[i, 0], st[i, 0] + st[i, 2]
        overlap = max(0, min(x1, mx1) - max(x0, mx0)) / max(1, st[i, 2])
        # Tiny specks, or small pieces off to the side (part of a neighbour).
        if area < 0.07 * total or (area < 0.2 * total and overlap < 0.3):
            small.append(i)
    if not small:
        return alpha
    out = alpha.copy()
    grown = cv2.dilate(np.isin(lab, small).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2)
    keep = cv2.dilate(
        np.isin(lab, [i for i in range(1, n) if i not in small]).astype(np.uint8), np.ones((3, 3), np.uint8)
    )
    out[(grown > 0) & (keep == 0)] = 0
    return out


def recentre_dot(alpha: np.ndarray, x_height: float) -> np.ndarray:
    """Put an i/j dot above its stem when it was written off to the side.

    Sample sheets are written quickly ("iiii"), which scatters the dots. The
    dot keeps its own shape; only its position is moved, and only when it is
    more than a little away from where a dot belongs.
    """
    m = (alpha > 40).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n < 3:
        return alpha
    stem = 1 + int(np.argmax(st[1:, 4]))
    dot = min((i for i in range(1, n) if i != stem), key=lambda i: st[i, 1])  # the highest piece
    if n > 3:  # anything else is a speck
        alpha = alpha.copy()
        for i in range(1, n):
            if i not in (stem, dot):
                alpha[cv2.dilate((lab == i).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = 0
    ys, xs = np.nonzero(lab == stem)
    stem_top = int(ys.min())
    top = ys < stem_top + max(2, 0.15 * (ys.max() - stem_top))
    stem_x = float(xs[top].mean())
    dx_now = stem_x - (st[dot, 0] + st[dot, 2] / 2)
    want_bottom = stem_top - 0.18 * x_height
    dy_now = want_bottom - (st[dot, 1] + st[dot, 3])
    limit = 0.06 * x_height
    dx = int(round(dx_now - np.sign(dx_now) * limit)) if abs(dx_now) > limit else 0
    dy = int(round(dy_now)) if dy_now < 0 else 0  # only ever lift a low dot
    if dx == 0 and dy == 0:
        return alpha
    px, py = abs(dx) + 2, abs(dy) + 2
    out = np.pad(alpha, ((py, 0), (px, px)))
    region = np.pad(lab == dot, ((py, 0), (px, px)))
    grown = cv2.dilate(region.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
    piece = np.where(grown, out, 0)
    out[grown] = 0
    out = np.maximum(out, np.roll(np.roll(piece, dx, axis=1), dy, axis=0))
    cols = np.nonzero((out > 8).any(axis=0))[0]
    rows = np.nonzero((out > 8).any(axis=1))[0]
    return out[rows[0] :, cols[0] : cols[-1] + 1] if cols.size else out


@dataclass
class Sample:
    alpha: np.ndarray  # uint8 coverage, library resolution
    baseline: float  # y of the writing line inside ``alpha``


@dataclass
class Scaled:
    alpha: np.ndarray  # float32 coverage 0..1 at the document's base scale (padded)
    baseline: float
    pad: int


@dataclass
class GlyphSet:
    chars: dict[str, list[Sample]]
    metrics: dict
    key: str = ""  # identifies the set version (for caches)
    _cache: dict = field(default_factory=dict, repr=False)
    _advance: dict = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __getstate__(self) -> dict:
        # Sent to page-writing processes: locks cannot travel, and the cache is rebuilt there.
        return {"chars": self.chars, "metrics": self.metrics, "key": self.key}

    def __setstate__(self, state: dict) -> None:
        self.__init__(**state)

    @property
    def x_height(self) -> float:
        return float(self.metrics.get("x_height") or LIB_X_HEIGHT)

    def has(self, ch: str) -> bool:
        return bool(self.chars.get(ch))

    def count(self, ch: str) -> int:
        return len(self.chars.get(ch, ()))

    def advance(self, ch: str) -> float:
        """Average ink width of a character in library pixels."""
        s = self.chars.get(ch)
        if not s:
            return 0.6 * self.x_height
        key = (ch, len(s))
        if key not in self._advance:  # asked for every letter of the text when laying out
            self._advance[key] = float(np.mean([x.alpha.shape[1] for x in s]))
        return self._advance[key]

    def scaled(self, ch: str, i: int, scale: float) -> Scaled:
        """Sample ``i`` of ``ch`` resized once to ``scale`` (cached)."""
        key = (ch, i, round(scale, 4))
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            return hit
        smp = self.chars[ch][i]
        a = smp.alpha.astype(np.float32) / 255.0
        h, w = a.shape
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        # INTER_AREA keeps thin strokes smooth when shrinking.
        a = cv2.resize(a, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        pad = 4
        a = np.pad(np.clip(a, 0, 1), pad)
        out = Scaled(a, smp.baseline * (nh / h) + pad, pad)
        with self._lock:
            if len(self._cache) > 4000:
                self._cache.clear()
            self._cache[key] = out
        return out

    @classmethod
    def from_library(cls, lib, style_id: int) -> GlyphSet:
        style = lib.get_style(style_id)
        chars: dict[str, list[Sample]] = {}
        h = hashlib.blake2b(digest_size=8)
        for g in lib.glyphs(style_id):
            h.update(f"{g['id']}:{g['char']}:{g['baseline']:.2f};".encode())
            try:
                a = lib._read_alpha(style_id, g["file"])
            except Exception:  # a missing file is reported by the library screen
                continue
            a = clean_fragments(a, g["char"])
            base = float(g["baseline"])
            if g["char"] in "ij":
                h0 = a.shape[0]
                a = recentre_dot(a, float((style["metrics"] or {}).get("x_height") or 64))
                base += a.shape[0] - h0  # rows added above (the bottom never moves)
            chars.setdefault(g["char"], []).append(Sample(a, base))
        metrics = style["metrics"] or lib.refresh_metrics(style_id) or {}
        key = f"{style_id}:{h.hexdigest()}"
        return cls(chars, metrics, key)
