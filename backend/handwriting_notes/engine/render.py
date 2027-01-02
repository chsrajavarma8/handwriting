"""The realism engine: writes planned lines onto a page with real glyph images.

How it avoids the "typed" look:

* Samples: a character never uses the same sample twice in a row. A
  character with one sample gets a small smooth warp each time instead.
* Smooth drift: baseline, slant, size, rotation, letter gaps and pen pressure
  all follow smooth noise along the line, so neighbours change gradually.
* Real spacing: letters are placed by the gap between their actual ink
  outlines (row by row), so they may come close or touch but never cover
  each other.
* Lines: start position, word gaps and line ends vary; long lines rise or
  fall slightly.
* Ink: coverage is multiplied onto the paper, so ruled lines show through.

Nothing is ever drawn with a computer font.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .glyphset import GlyphSet, Scaled
from .layout import GAP_CHAR_WIDTH, START_JITTER, Line, Measurer, Plan
from .noise import SmoothNoise, derive_seed, rng_for
from .paper import paper_for
from .settings import RenderSettings

INK_LEVEL = 0.06  # coverage treated as ink for letter outlines
EDGE_LEVEL = 0.004  # any visible ink, for keeping writing inside the margins


@dataclass
class Placed:
    patch: np.ndarray  # float32 coverage
    x: int  # page position of the patch's top-left corner
    y: int
    pressure: float


@dataclass
class Shape:
    patch: np.ndarray
    oy: int  # patch row of the baseline-left origin
    rows_l: np.ndarray  # leftmost ink column per patch row (big where empty)
    rows_r: np.ndarray  # rightmost ink column per patch row (-1 where empty)
    ink_l: int
    ink_r: int
    ink_t: int
    ink_b: int
    full_l: int = 0  # leftmost ink including i/j dots


def page_seed(s: RenderSettings, index: int) -> int:
    over = s.page_seeds.get(str(index))
    return int(over) if over is not None else derive_seed("page", s.seed, index)


def _warp(a: np.ndarray, rng: np.random.Generator, amp: float) -> np.ndarray:
    """Small smooth bend of a glyph (used to make repeats of a lone sample differ)."""
    if amp < 0.15:
        return a
    h, w = a.shape
    # Columns shift by an amount that depends only on the row, and the other way round.
    yy = np.arange(h, dtype=np.float32)[:, None]
    xx = np.arange(w, dtype=np.float32)[None, :]
    dx = np.zeros_like(yy)
    dy = np.zeros_like(xx)
    for _ in range(2):
        fx, fy = rng.uniform(0.5, 1.6) * 2 * np.pi / max(w, 1), rng.uniform(0.5, 1.6) * 2 * np.pi / max(h, 1)
        p1, p2 = rng.uniform(0, 2 * np.pi, 2)
        dx += amp * 0.5 * np.sin(fy * yy + p1).astype(np.float32)
        dy += amp * 0.5 * np.sin(fx * xx + p2).astype(np.float32)
    return cv2.remap(a, xx + dx, yy + dy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def _shape(
    sc: Scaled,
    a: np.ndarray,
    k: float,
    rot_deg: float,
    slant_deg: float,
    frac_y: float,
    ignore_dots_above: float | None = None,
) -> Shape:
    """Scale/rotate/slant a glyph around its baseline-left point."""
    h, w = a.shape
    b = sc.baseline
    th, ph = math.radians(rot_deg), math.radians(slant_deg)
    c, s_ = math.cos(th), math.sin(th)
    lin = k * np.array([[c, -s_], [s_, c]]) @ np.array([[1.0, -math.tan(ph)], [0.0, 1.0]])
    corners = np.array([[0, -b], [w, -b], [0, h - b], [w, h - b]], np.float64)
    tc = corners @ lin.T
    minx, miny = np.floor(tc.min(axis=0)) - 2
    maxx, maxy = np.ceil(tc.max(axis=0)) + 3
    ox, oy = int(-minx), int(-miny)
    W, H = int(maxx - minx), int(maxy - miny)
    t = np.array([ox, oy + frac_y]) - lin @ np.array([0.0, b])
    M = np.hstack([lin, t[:, None]]).astype(np.float32)
    patch = cv2.warpAffine(a, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    ink = patch > INK_LEVEL
    full_cols = np.nonzero(ink.any(axis=0))[0]
    full_l = int(full_cols[0]) if full_cols.size else 0
    if ignore_dots_above is not None:
        # The dot of an i or j does not count for spacing: a dot written to
        # the left would otherwise push the stem away from the letter before.
        n, lab, st, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
        if n > 2:
            limit = oy - ignore_dots_above
            for i in range(1, n):
                if st[i, 1] + st[i, 3] < limit:
                    ink = ink & (lab != i)
    any_r = ink.any(axis=1)
    big = 10**6
    rows_l = np.where(any_r, ink.argmax(axis=1), big)
    rows_r = np.where(any_r, W - 1 - ink[:, ::-1].argmax(axis=1), -1)
    cols = np.nonzero(ink.any(axis=0))[0]
    rows = np.nonzero(any_r)[0]
    if cols.size == 0:
        return Shape(patch, oy, rows_l, rows_r, 0, 0, 0, 0)
    return Shape(
        patch, oy, rows_l, rows_r, int(cols[0]), int(cols[-1]), int(rows[0]), int(rows[-1]), min(full_l, int(cols[0]))
    )


class LineWriter:
    """Writes one line: chooses samples, applies drift, spaces by outlines."""

    def __init__(
        self,
        gs: GlyphSet,
        s: RenderSettings,
        m: Measurer,
        rng: np.random.Generator,
        baseline_y: float,
        scale: float,
        last_used: dict[str, int],
        ruled: bool,
    ):
        self.gs, self.s, self.m, self.rng = gs, s, m, rng
        self.scale = scale
        self.xh = m.xh_px * scale
        self.lib_scale = m.base * scale
        self.baseline_y = baseline_y
        self.last_used = last_used
        r = s.randomness
        xh = self.xh
        self.n_base = SmoothNoise(rng, 5.0 * xh)
        self.n_slant = SmoothNoise(rng, 9.0 * xh)
        self.n_size = SmoothNoise(rng, 7.0 * xh)
        self.n_rot = SmoothNoise(rng, 4.0 * xh)
        self.n_gap = SmoothNoise(rng, 3.0 * xh, octaves=1)
        self.n_press = SmoothNoise(rng, 14.0 * xh)
        on_line = 0.6 if ruled else 1.0
        self.base_amp = 0.05 * xh * s.baseline_variation * on_line
        tilt_deg = float(np.clip(rng.normal(0, 0.14), -0.35, 0.35)) * s.baseline_variation * on_line
        self.tilt = math.tan(math.radians(tilt_deg))
        self.size_amp = 0.035 * r
        self.rot_amp = 0.9 * s.rotation * min(r, 1.6)
        self.slant_amp = 1.6 * r
        self.gap_amp = 0.35 * min(r, 2.0)
        self.press_amp = 0.10 * s.ink_variation
        # Band of page rows tracked for spacing.
        self.band_top = int(baseline_y - 3.2 * xh)
        self.band_h = int(5.6 * xh) + 4
        self.placed: list[Placed] = []
        self.word_starts: list[int] = []  # index into ``placed`` where each word begins
        self.x_start: float | None = None

    # -- per-glyph ---------------------------------------------------------
    def _choose(self, ch: str) -> int:
        n = self.gs.count(ch)
        if n <= 1:
            return 0
        last = self.last_used.get(ch)
        choices = [i for i in range(n) if i != last]
        i = int(choices[self.rng.integers(len(choices))])
        self.last_used[ch] = i
        return i

    def glyph(self, ch: str, x_pen: float, k_extra: float = 1.0, lift: float = 0.0) -> Shape:
        rel = x_pen - (self.x_start or x_pen)
        i = self._choose(ch)
        sc = self.gs.scaled(ch, i, self.lib_scale)
        single = self.gs.count(ch) == 1
        amp = (0.035 if single else 0.01) * self.xh * self.s.randomness
        a = _warp(sc.alpha, self.rng, amp)
        k = (1 + self.size_amp * self.n_size(x_pen) + self.rng.normal(0, 0.006 * self.s.randomness)) * k_extra
        if single:  # a lone sample also changes scale a little each time
            k *= 1 + self.rng.normal(0, 0.02 * self.s.randomness)
        rot = self.rot_amp * self.n_rot(x_pen) + (self.rng.normal(0, 0.8 * self.s.randomness) if single else 0)
        slant = self.s.slant + self.slant_amp * self.n_slant(x_pen)
        y = self.baseline_y + self.base_amp * self.n_base(x_pen) + self.tilt * rel - lift
        frac = y - math.floor(y)
        dots = 0.55 * self.xh if ch in "ij" else None
        shp = _shape(sc, a, k, rot, slant, frac, dots)
        shp.y_page = int(math.floor(y)) - shp.oy  # type: ignore[attr-defined]
        return shp

    def pressure(self, x: float) -> float:
        p = 1 - self.press_amp * (0.5 + 0.5 * self.n_press(x)) - abs(self.rng.normal(0, 0.015))
        return float(np.clip(p, 0.6, 1.0))

    # -- words -------------------------------------------------------------
    def write_words(self, words: list[str], x0: float, start_jitter: bool = True) -> None:
        xh = self.xh
        if start_jitter:
            x0 += min(START_JITTER * xh, abs(self.rng.normal(0, 0.15 * xh)) * self.s.randomness)
        self.x_start = x0
        env = np.full(self.band_h, -1e9)  # rightmost ink per band row (current word)
        floor_x = x0  # leftmost allowed ink for the next glyph
        for wi, w in enumerate(words):
            if wi:
                gap = self.m.word_gap(self.scale) * (1 + 0.18 * min(self.s.randomness, 2) * self.rng.normal())
                floor_x = max(floor_x, float(env.max())) + max(0.45 * xh, gap)
            env[:] = -1e9
            self.word_starts.append(len(self.placed))
            for ci, ch in enumerate(w):
                r = self.m.resolve(ch)
                lg = self.m.letter_gap(self.scale) * (1 + self.gap_amp * self.n_gap(floor_x))
                lg = max(0.03 * xh, lg)
                if r is None:  # missing character: leave a visible gap
                    start = floor_x if ci == 0 else max(floor_x, float(env.max()) + lg)
                    floor_x = start + GAP_CHAR_WIDTH * xh * self.scale
                    env[:] = np.maximum(env, floor_x - lg)
                    continue
                shp = self.glyph(r, floor_x)
                prev = w[ci - 1] if ci else ""
                tight = not (r.isalnum() and (not prev or prev.isalnum()))
                self._place(shp, env, floor_x, lg, first=(ci == 0), no_tuck=tight)

    def _place(
        self, shp: Shape, env: np.ndarray, floor_x: float, lg: float, first: bool, no_tuck: bool = False
    ) -> None:
        xh = self.xh
        H = shp.patch.shape[0]
        rows = np.arange(H) + shp.y_page - self.band_top  # type: ignore[attr-defined]
        ok = (shp.rows_r >= 0) & (rows >= 0) & (rows < self.band_h)
        # Required patch x so that the glyph's left outline clears the word so far.
        # A word's first letter keeps its i/j dot clear of the word gap too.
        px = floor_x - (shp.full_l if first else shp.ink_l)
        if not first and ok.any():
            # Dilate the envelope a little vertically so diagonals do not touch.
            d = max(1, int(0.07 * xh))
            envd = env.copy()
            for o in range(1, d + 1):
                envd[o:] = np.maximum(envd[o:], env[:-o])
                envd[:-o] = np.maximum(envd[:-o], env[o:])
            need = envd[rows[ok]] - shp.rows_l[ok] + lg
            if np.isfinite(need).any() and need.max() > -1e8:
                px = max(px, float(need.max()))
            # Letters may tuck under an overhang only a little; punctuation
            # never does (a hyphen under the bowl of a P would read as R).
            if env.max() > -1e8:
                tuck = 0.3 * xh if not no_tuck else -0.5 * lg
                px = max(px, float(env.max()) - tuck - shp.ink_l)
        x = int(round(px))
        rr = rows[ok]
        env[rr] = np.maximum(env[rr], x + shp.rows_r[ok])
        self.placed.append(Placed(shp.patch, x, shp.y_page, self.pressure(x)))  # type: ignore[attr-defined]

    # -- fitting -----------------------------------------------------------
    def ink_extent(self) -> tuple[int, int]:
        """Leftmost and rightmost page column with any visible ink."""
        lo, hi = None, None
        for p in self.placed:
            cols = np.nonzero((p.patch > EDGE_LEVEL).any(axis=0))[0]
            if cols.size:
                a, b = p.x + int(cols[0]), p.x + int(cols[-1])
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
        return (lo or 0, hi or 0)

    def keep_inside(self, left: float, right: float) -> None:
        """Guarantee: no ink left of ``left`` or right of ``right``."""
        if not self.placed:
            return
        lo, hi = self.ink_extent()
        if lo < math.ceil(left):
            for p in self.placed:
                p.x += math.ceil(left) - lo
            lo, hi = self.ink_extent()
        if hi > math.floor(right):
            self.fit(left, right, "left", False)

    def fit(self, left: float, right: float, align: str, justify_gaps: bool) -> None:
        """Squeeze the line if it ran long; apply alignment."""
        if not self.placed:
            return
        lo, hi = self.ink_extent()
        avail = math.floor(right) - 1
        if hi > avail:
            f = (avail - lo) / max(hi - lo, 1)
            for p in self.placed:
                p.x = int(round(lo + (p.x - lo) * f))
            lo, hi = self.ink_extent()
            if hi > avail:  # rounding: shift the whole line left
                for p in self.placed:
                    p.x -= hi - int(avail)
        if align in ("center", "right"):
            free = avail - hi
            if free > 0:
                dx = int(free / 2 if align == "center" else free)
                for p in self.placed:
                    p.x += dx


_CAL: dict[tuple, float] = {}
_CAL_WORDS = (
    "the quick brown fox jumps over lazy dog network packets address configuration "
    "Windows Server TCP notes study basic commands each reply"
).split()


def width_ratio(gs: GlyphSet, s: RenderSettings) -> float:
    """How wide real writing is compared with the simple width estimate.

    Outline spacing lets letters tuck together, so real words are narrower
    than "sum of letter widths + gaps". Measured once per set and settings
    by writing calibration words with the real engine (fixed seed).
    """
    key = (gs.key, round(s.letter_spacing, 3), round(s.randomness, 2), round(s.slant, 1), round(s.rotation, 2))
    if key in _CAL:
        return _CAL[key]
    m = Measurer(gs, s)
    words = [w for w in _CAL_WORDS if all(gs.has(c) for c in w)]
    if len(words) < 3:
        words = ["".join(c for c in "etaoinshrdlucmfwypvbgkqjxz" if gs.has(c))[:8] or "x"]
    nominal = sum(m.word_width(w, 1.0) for w in words)
    real = 0.0
    for i, w in enumerate(words):
        lw = LineWriter(gs, s, m, rng_for("calibrate", i), 2000.0, 1.0, {}, True)
        lw.write_words([w], 0.0, start_jitter=False)
        lo, hi = lw.ink_extent()
        real += hi - lo
    ratio = float(np.clip(real / max(nominal, 1.0), 0.6, 1.4))
    if len(_CAL) > 64:
        _CAL.clear()
    _CAL[key] = ratio
    return ratio


def _composite(cov: np.ndarray, p: Placed) -> None:
    H, W = cov.shape
    h, w = p.patch.shape
    x0, y0 = max(0, p.x), max(0, p.y)
    x1, y1 = min(W, p.x + w), min(H, p.y + h)
    if x1 <= x0 or y1 <= y0:
        return
    a = p.patch[y0 - p.y : y1 - p.y, x0 - p.x : x1 - p.x] * p.pressure
    reg = cov[y0:y1, x0:x1]
    reg += a * (1 - reg)  # overlapping strokes get darker, like real ink


def _stroke(cov: np.ndarray, pts: np.ndarray, width: float, pressure: float) -> None:
    """Draw a hand-drawn stroke (underline) as coverage, anti-aliased."""
    ss = 4
    x0, y0 = np.floor(pts.min(axis=0) - width * 2).astype(int)
    x1, y1 = np.ceil(pts.max(axis=0) + width * 2).astype(int)
    canvas = np.zeros(((y1 - y0) * ss, (x1 - x0) * ss), np.uint8)
    p = ((pts - [x0, y0]) * ss).astype(np.int32)
    cv2.polylines(canvas, [p], False, 255, max(1, int(round(width * ss))), cv2.LINE_AA)
    small = cv2.resize(canvas, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    # Lighter at the ends, like a pen lifting off.
    n = small.shape[1]
    taper = np.clip(np.minimum(np.arange(n), n - 1 - np.arange(n)) / max(1, 0.08 * n), 0.45, 1.0)
    _composite(cov, Placed(small * taper[None, :], int(x0), int(y0), pressure))


def render_coverage(plan: Plan, index: int, gs: GlyphSet, s: RenderSettings) -> np.ndarray:
    """Ink coverage (0-1, float32) of page ``index``: everything written on it."""
    g = plan.geom
    page = plan.pages[index]
    pseed = page_seed(s, index)
    m = Measurer(gs, s)
    cov = np.zeros((g.height, g.width), np.float32)
    ruled = s.paper != "plain"
    last_used: dict[str, int] = {}
    stroke_w = float(gs.metrics.get("stroke") or 8.0) * m.base * 0.85
    for ln in page.lines:
        if ln.kind == "blank" or (not ln.words and not ln.marker):
            continue
        rng = rng_for(pseed, "line", ln.row)
        y = g.first_baseline + ln.row * g.line_px
        _write_line(cov, ln, y, gs, s, m, rng, last_used, ruled, g, stroke_w)
    if page.number is not None:
        rng = rng_for(pseed, "number")
        y = g.first_baseline + (g.rows - 1) * g.line_px
        lw = LineWriter(gs, s, m, rng, y, 1.0, last_used, ruled)
        lw.write_words([str(page.number)], g.left, start_jitter=False)
        lo, hi = lw.ink_extent()
        dx = int((g.left + g.right) / 2 - (lo + hi) / 2)
        for p in lw.placed:
            p.x += dx
        lw.keep_inside(g.left, g.right)
        for p in lw.placed:
            _composite(cov, p)
    np.clip(cov, 0, 1, out=cov)
    return cov


def compose(cov: np.ndarray, plan: Plan, s: RenderSettings) -> np.ndarray:
    """Multiply the ink onto the paper: ruled lines show through the writing."""
    paper, blank = paper_for(plan.geom, s)
    ink = np.array(s.ink_rgb(), np.float32) / 255.0
    out = blank.copy()
    # Most of a page is bare paper: only touch rows and pixels that carry ink.
    rows = np.nonzero(cov.any(axis=1))[0]
    if rows.size:
        r0, r1 = int(rows[0]), int(rows[-1]) + 1
        at = np.flatnonzero(cov[r0:r1])
        c = cov[r0:r1].reshape(-1)[at]
        px = paper[r0:r1].reshape(-1, 3)[at]
        px *= 1 - c[:, None] * (1 - ink)
        out[r0:r1].reshape(-1, 3)[at] = np.clip(px, 0, 255).astype(np.uint8)
    return out


def render_page(plan: Plan, index: int, gs: GlyphSet, s: RenderSettings) -> np.ndarray:
    """Render page ``index`` of ``plan`` to an RGB uint8 image (300 DPI)."""
    return compose(render_coverage(plan, index, gs, s), plan, s)


def _write_line(cov, ln: Line, y: float, gs, s, m, rng, last_used, ruled, g, stroke_w) -> None:
    lw = LineWriter(gs, s, m, rng, y, ln.scale, last_used, ruled)
    # Writing rests on the ruled line rather than floating above it.
    lw.baseline_y += 0.02 * lw.xh
    lw.write_words(ln.words, ln.x0)
    align = s.align if ln.kind == "text" and not ln.marker else "left"
    if s.align == "justify" and not ln.last_in_para and ln.kind == "text":
        _justify(lw, ln, g.right)
        align = "left"
    lw.fit(ln.x0, g.right, "left" if align == "justify" else align, False)
    lw.keep_inside(g.left, g.right)
    for p in lw.placed:
        _composite(cov, p)
    if ln.marker:
        _marker(cov, ln, y, gs, s, m, rng, last_used, ruled)
    if ln.kind in ("h1", "h2") and s.underline_headings and lw.placed:
        lo, hi = lw.ink_extent()
        _underline(cov, lo, min(hi, g.right - 2), y, lw.xh, rng, stroke_w * (1.0 + 0.15 * (ln.scale - 1)), g)


def _justify(lw: LineWriter, ln: Line, right: float) -> None:
    """Spread word gaps so the line reaches the right margin (never by a lot)."""
    lo, hi = lw.ink_extent()
    free = right - 1 - hi
    starts = lw.word_starts
    if free <= 0 or len(starts) < 2 or free > 0.25 * (right - ln.x0):
        return
    per = free / (len(starts) - 1)
    bounds = starts[1:] + [len(lw.placed)]
    for wi, (a, b) in enumerate(zip(starts, bounds)):
        for p in lw.placed[a:b]:
            p.x = int(round(p.x + wi * per))


def _marker(cov, ln: Line, y, gs, s, m, rng, last_used, ruled) -> None:
    lw = LineWriter(gs, s, m, rng, y + 0.02 * m.xh_px * ln.scale, ln.scale, last_used, ruled)
    xh = lw.xh
    if ln.marker == "\u2022":
        if gs.has("."):
            # A bullet is the writer's own dot, a little bigger and raised to mid-height.
            shp = lw.glyph(".", ln.marker_x, k_extra=1.6, lift=0.0)
            ink_mid = (shp.ink_t + shp.ink_b) / 2 + shp.y_page  # type: ignore[attr-defined]
            shp.y_page += int(round((y - 0.42 * xh) - ink_mid))  # type: ignore[attr-defined]
            x = int(math.ceil(ln.marker_x + 0.3 * xh - shp.full_l)) + 1
            _composite(cov, Placed(shp.patch, x, shp.y_page, lw.pressure(x)))  # type: ignore[attr-defined]
        else:
            r = 0.16 * xh
            cx, cy = ln.marker_x + 0.5 * xh, y - 0.42 * xh
            ang = np.linspace(0, 2 * np.pi, 24)
            rad = r * (1 + 0.12 * np.sin(3 * ang + rng.uniform(0, 6)))
            pts = np.stack([cx + rad * np.cos(ang), cy + rad * np.sin(ang)], 1)
            ss = 4
            x0, y0 = int(cx - 2 * r), int(cy - 2 * r)
            canvas = np.zeros((int(4 * r) * ss + ss, int(4 * r) * ss + ss), np.uint8)
            cv2.fillPoly(canvas, [((pts - [x0, y0]) * ss).astype(np.int32)], 255, cv2.LINE_AA)
            small = (
                cv2.resize(canvas, (canvas.shape[1] // ss, canvas.shape[0] // ss), interpolation=cv2.INTER_AREA).astype(
                    np.float32
                )
                / 255
            )
            _composite(cov, Placed(small, x0, y0, 0.95))
        return
    lw.write_words([ln.marker], ln.marker_x, start_jitter=False)
    lw.keep_inside(ln.marker_x, ln.x0)
    for p in lw.placed:
        _composite(cov, p)


def _underline(cov, lo, hi, y, xh, rng, width, g) -> None:
    cap = width + 3  # the round end of the stroke reaches past its end point
    x0 = max(g.left + cap, lo - 0.15 * xh)
    x1 = min(g.right - cap, hi + rng.uniform(0.0, 0.35) * xh)
    n = max(8, int((x1 - x0) / (0.5 * xh)))
    xs = np.linspace(x0, x1, n)
    wob = SmoothNoise(rng, 3 * xh)
    slope = rng.normal(0, 0.006)
    ys = y + 0.32 * xh + 0.05 * xh * wob(xs - x0) + slope * (xs - x0)
    # Keep the line inside the bottom of the writing area.
    _stroke(cov, np.stack([xs, ys], 1), width, float(rng.uniform(0.85, 0.97)))


def coverage_bbox(cov: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(cov > INK_LEVEL)
    if ys.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())
