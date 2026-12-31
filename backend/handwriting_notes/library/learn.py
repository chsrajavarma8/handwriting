"""Learn character samples from pages of ordinary handwriting plus their transcript.

A sample sheet ("aaaa bbbb ...") is easy to split because every character stands
alone. Real notes are written in words whose letters often touch. Given the text
the page says, this module finds each written character by *forced alignment*:

1. Ink is separated from show-through (marks from the back of the page are much
   fainter than real ink) and grouped into written lines.
2. Each written line is matched to a transcript line by its width.
3. A written line and its transcript line are aligned in one dynamic programme:
   every character gets a slice of the line between two cut positions. Cuts lie
   in gaps between strokes or at thin points (a joining stroke). A space must
   fall on a clear gap. Each slice is scored on its size, its height above and
   below the writing line, and, when the style already has samples of that
   character, its shape.
4. Only words whose every character scores well are kept. Across all pages,
   samples that do not look like the rest of their character are dropped.

Nothing is guessed silently: anything that does not fit is skipped, never
stored under a wrong label.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

import cv2
import numpy as np

from ..engine.text import normalize
from .clean import Darkness, crop_and_upscale, ink_darkness, trim
from .extract import LIB_X_HEIGHT, RawGlyph, _theil_sen
from .names import ASCENDER_CHARS, CAPITALS, DESCENDER_CHARS, DIGITS
from .sheet import Blob, find_blobs

TEMPLATE = 24  # side of the shape templates (pixels)
SHOW_THROUGH = 0.78  # real ink reaches this share of full ink strength; show-through does not

# Expected size of characters in x-heights: (width, top above the line, bottom below the line).
# A negative bottom means the mark ends above the line (a hyphen, an apostrophe).
_DEFAULT = (0.7, 1.0, 0.0)
PRIORS: dict[str, tuple[float, float, float]] = {}
for _c in "acenorsuvxz":
    PRIORS[_c] = (0.7, 1.0, 0.0)
PRIORS.update({"m": (1.15, 1.0, 0.0), "w": (1.05, 1.0, 0.0), "i": (0.28, 1.45, 0.0), "r": (0.55, 1.0, 0.0)})
for _c in ASCENDER_CHARS:
    PRIORS[_c] = (0.6, 1.55, 0.0)
PRIORS.update({"l": (0.25, 1.55, 0.0), "t": (0.5, 1.35, 0.0), "f": (0.55, 1.55, 0.0)})
for _c in DESCENDER_CHARS:
    PRIORS[_c] = (0.7, 1.0, 0.55)
PRIORS["j"] = (0.35, 1.45, 0.55)
for _c in CAPITALS:
    PRIORS[_c] = (0.9, 1.5, 0.0)
PRIORS.update({"I": (0.4, 1.5, 0.0), "J": (0.6, 1.5, 0.1), "M": (1.25, 1.5, 0.0), "W": (1.3, 1.5, 0.0)})
for _c in DIGITS:
    PRIORS[_c] = (0.65, 1.45, 0.0)
PRIORS["1"] = (0.35, 1.45, 0.0)
PRIORS.update(
    {
        ".": (0.18, 0.2, 0.0),
        ",": (0.2, 0.25, 0.35),
        ":": (0.2, 0.9, 0.0),
        ";": (0.22, 0.9, 0.35),
        "-": (0.5, 0.6, -0.35),
        "_": (0.8, 0.1, 0.1),
        "=": (0.6, 0.8, -0.2),
        "+": (0.6, 0.85, -0.1),
        "(": (0.35, 1.5, 0.35),
        ")": (0.35, 1.5, 0.35),
        "[": (0.35, 1.5, 0.35),
        "]": (0.35, 1.5, 0.35),
        "{": (0.4, 1.5, 0.35),
        "}": (0.4, 1.5, 0.35),
        "/": (0.6, 1.5, 0.2),
        "\\": (0.6, 1.5, 0.2),
        "|": (0.15, 1.5, 0.3),
        "'": (0.15, 1.55, -1.0),
        '"': (0.35, 1.55, -1.0),
        "`": (0.15, 1.55, -1.0),
        "!": (0.2, 1.5, 0.0),
        "?": (0.6, 1.5, 0.0),
        "&": (0.8, 1.5, 0.0),
        "@": (1.1, 1.2, 0.2),
        "%": (0.95, 1.5, 0.0),
        "#": (0.9, 1.4, 0.0),
        "*": (0.5, 1.45, -0.6),
        "<": (0.6, 0.95, 0.0),
        ">": (0.6, 0.95, 0.0),
        "^": (0.5, 1.5, -0.9),
        "~": (0.6, 0.7, -0.35),
        "$": (0.65, 1.6, 0.2),
    }
)

# Small marks are too easily confused with dots and specks to learn from running text.
NOT_LEARNED = set(",;:'\"`")

# Acceptance thresholds (cost units; see _CharModel.cost). Measured on real
# pages: correctly cut letters score size < 1.6 and shape < 2.2 three times in four.
MAX_SIZE = 3.0
MAX_SIZE_BLIND = 0.9  # when there are no samples to compare shapes with, size must fit closely
MAX_SHAPE = 3.0
MAX_CHAR_COST = 4.2
MAX_WORD_MEAN = 2.6


# --------------------------------------------------------------------------- shapes
def template(mask: np.ndarray) -> np.ndarray | None:
    """Normalised shape vector of an ink mask (any size), or None when empty."""
    m = mask.astype(np.float32)
    ys, xs = np.nonzero(m > 0.15 * m.max()) if m.size and m.max() > 0 else (np.array([]), np.array([]))
    if ys.size < 3:
        return None
    m = m[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    h, w = m.shape
    side = max(h, w)
    sq = np.zeros((side, side), np.float32)
    sq[(side - h) // 2 : (side - h) // 2 + h, (side - w) // 2 : (side - w) // 2 + w] = m
    t = cv2.resize(sq, (TEMPLATE, TEMPLATE), interpolation=cv2.INTER_AREA)
    t = cv2.GaussianBlur(t, (0, 0), 1.2)
    t = t - t.mean()
    n = float(np.linalg.norm(t))
    return (t / n).ravel() if n > 1e-6 else None


@dataclass
class _CharModel:
    """What one character is expected to look like, in x-height units."""

    width: float
    top: float
    bottom: float
    templates: np.ndarray | None  # (k, TEMPLATE*TEMPLATE) or None
    learned: bool  # sizes measured from the user's own samples

    def cost(self, w: float, top: float, bottom: float, tpl: np.ndarray | None) -> tuple[float, float]:
        """(size+position cost, shape cost) of a slice measured in x-heights."""
        tol = 0.32 if self.learned else 0.45
        cw = (math.log(max(w, 0.03) / max(self.width, 0.05)) / (tol + 0.2)) ** 2
        ct = ((top - self.top) / tol) ** 2
        cb = ((bottom - self.bottom) / tol) ** 2
        size = 0.5 * cw + 0.5 * (ct + cb)
        if self.templates is None or tpl is None:
            shape = 1.0
        else:
            ncc = float(np.max(self.templates @ tpl))
            shape = max(0.0, 1.0 - ncc) * 3.2
        return size, shape


def build_models(samples: dict[str, list[tuple[np.ndarray, float]]]) -> dict[str, _CharModel]:
    """Character models from library samples: char -> [(alpha, baseline), ...]."""
    models: dict[str, _CharModel] = {}
    for ch, (w, t, b) in PRIORS.items():
        models[ch] = _CharModel(w, t, b, None, False)
    for ch, items in samples.items():
        if not items:
            continue
        ws = [a.shape[1] / LIB_X_HEIGHT for a, _ in items]
        ts = [base / LIB_X_HEIGHT for _, base in items]
        bs = [(a.shape[0] - base) / LIB_X_HEIGHT for a, base in items]
        tpls = [t for t in (template(a) for a, _ in items) if t is not None]
        models[ch] = _CharModel(
            float(np.median(ws)),
            float(np.median(ts)),
            float(np.median(bs)),
            np.stack(tpls) if tpls else None,
            True,
        )
    return models


def _model(models: dict[str, _CharModel], ch: str) -> _CharModel:
    m = models.get(ch)
    if m is None:
        w, t, b = _DEFAULT
        m = models[ch] = _CharModel(w, t, b, None, False)
    return m


# --------------------------------------------------------------------------- page geometry
@dataclass
class Line:
    """One written line: its ink, writing line and x-height."""

    blobs: list[Blob]
    x0: int
    x1: int
    y0: int
    y1: int
    xh: float
    base_a: float  # baseline y = base_a + base_b * x
    base_b: float
    ink: np.ndarray = field(repr=False, default=None)  # uint8 mask of the line's own ink (y0..y1, x0..x1)

    def baseline(self, x: float) -> float:
        return self.base_a + self.base_b * x

    @property
    def width(self) -> int:
        return self.x1 - self.x0


def real_ink(dk: Darkness) -> list[Blob]:
    """Ink components, without faint show-through from the back of the page."""
    out = []
    for b in find_blobs(dk):
        vals = dk.dark[b.y : b.y1, b.x : b.x1][b.mask > 0]
        if vals.size and np.percentile(vals, 90) >= SHOW_THROUGH * dk.ink_level:
            out.append(b)
    return out


def _core_band(profile: np.ndarray) -> tuple[int, int] | None:
    """The dense band of a horizontal ink profile: where x-height letters overlap."""
    if profile.max() <= 0:
        return None
    sm = cv2.GaussianBlur(profile.astype(np.float32).reshape(-1, 1), (1, 0), 1.0).ravel()
    peak = int(np.argmax(sm))
    thr = 0.45 * sm[peak]
    top = peak
    while top > 0 and sm[top - 1] >= thr:
        top -= 1
    bot = peak
    while bot < len(sm) - 1 and sm[bot + 1] >= thr:
        bot += 1
    return top, bot + 1


def _group_lines(blobs: list[Blob]) -> list[list[Blob]]:
    """Group blobs into written lines, following each line from left to right.

    Handwritten lines slope and wander, so a blob joins the line whose most
    recent ink is at the same height near it, not the line with the same
    average height. Small marks (dots, commas) are attached afterwards.
    """
    hs = np.array([b.h for b in blobs], np.float32)
    med_h = float(np.median(hs))
    main = [b for b in blobs if b.h >= 0.55 * med_h]
    small = [b for b in blobs if b.h < 0.55 * med_h]

    def overlap(top: float, bot: float, b: Blob) -> float:
        inter = min(bot, b.y1) - max(top, b.y)
        return inter / max(1.0, min(bot - top, b.h))

    def band(items: list[Blob]) -> tuple[float, float]:
        recent = items[-3:]
        return float(np.median([q.y for q in recent])), float(np.median([q.y1 for q in recent]))

    lines: list[dict] = []
    for b in sorted(main, key=lambda b: b.x):
        best, best_o = None, 0.45
        for ln in lines:
            if b.x - ln["right"] > 9 * med_h:
                continue
            top, bot = band(ln["items"])
            o = overlap(top, bot, b)
            if o > best_o:
                best, best_o = ln, o
        if best is None:
            lines.append({"items": [b], "right": b.x1})
        else:
            best["items"].append(b)
            best["right"] = max(best["right"], b.x1)
    # Join pieces of one line separated by a wide gap.
    lines.sort(key=lambda ln: min(q.x for q in ln["items"]))
    joined = True
    while joined:
        joined = False
        for A in lines:
            for B in lines:
                if A is B:
                    continue
                bl = min(q.x for q in B["items"])
                if bl < A["right"] - 0.5 * med_h or bl - A["right"] > 14 * med_h:
                    continue
                first = sorted(B["items"], key=lambda q: q.x)[:3]
                top, bot = band(sorted(A["items"], key=lambda q: q.x1))
                tb = (float(np.median([q.y for q in first])), float(np.median([q.y1 for q in first])))
                inter = min(bot, tb[1]) - max(top, tb[0])
                if inter >= 0.5 * min(bot - top, tb[1] - tb[0]):
                    A["items"].extend(B["items"])
                    A["right"] = max(A["right"], B["right"])
                    lines.remove(B)
                    joined = True
                    break
            if joined:
                break

    # Absorb short pieces lying inside a longer line's box (digits between brackets...).
    def box(ln):
        it = ln["items"]
        return min(q.x for q in it), max(q.x1 for q in it), min(q.y for q in it), max(q.y1 for q in it)

    lines.sort(key=lambda ln: -sum(q.area for q in ln["items"]))
    kept: list[dict] = []
    for ln in lines:
        x0, x1, y0, y1 = box(ln)
        cy = (y0 + y1) / 2
        host = None
        for K in kept:
            kx0, kx1, ky0, ky1 = box(K)
            if kx0 <= x0 and x1 <= kx1 and ky0 <= cy <= ky1 and (y1 - y0) <= 1.2 * (ky1 - ky0):
                host = K
                break
        if host is None:
            kept.append(ln)
        else:
            host["items"].extend(ln["items"])
    lines = kept
    # Attach small marks to the line whose ink is closest to them.
    for b in small:
        cx, cy = b.x + b.w / 2, b.y + b.h / 2
        best, best_d = None, None
        for ln in lines:
            near = [q for q in ln["items"] if q.x - 2 * med_h <= cx <= q.x1 + 2 * med_h]
            if not near:
                continue
            top = min(q.y for q in near)
            bot = max(q.y1 for q in near)
            d = 0.0 if top - 0.6 * med_h <= cy <= bot + 0.3 * med_h else min(abs(cy - top), abs(cy - bot)) + med_h
            if best_d is None or d < best_d:
                best, best_d = ln, d
        if best is not None and best_d < 1.2 * med_h:
            best["items"].append(b)
        else:
            lines.append({"items": [b], "right": b.x1})
    return [ln["items"] for ln in lines]


def find_lines(blobs: list[Blob], shape: tuple[int, int]) -> list[Line]:
    """Group ink into written lines and measure each line's baseline and x-height."""
    if not blobs:
        return []
    lines: list[Line] = []
    for g in _group_lines(blobs):
        x0, x1 = min(b.x for b in g), max(b.x1 for b in g)
        y0, y1 = min(b.y for b in g), max(b.y1 for b in g)
        ink = np.zeros((y1 - y0, x1 - x0), np.uint8)
        for b in g:
            ink[b.y - y0 : b.y1 - y0, b.x - x0 : b.x1 - x0] |= b.mask
        band = _core_band((ink > 0).sum(axis=1))
        if band is None:
            continue
        xh0 = max(4.0, float(band[1] - band[0]))
        step = int(max(4 * xh0, 120))
        xs, bottoms, heights = [], [], []
        for s0 in range(0, ink.shape[1], step):
            sl = ink[:, s0 : s0 + step]
            if (sl > 0).sum() < 0.5 * xh0 * xh0:
                continue
            bnd = _core_band((sl > 0).sum(axis=1))
            if bnd is None:
                continue
            xs.append(x0 + s0 + sl.shape[1] / 2)
            bottoms.append(y0 + bnd[1])
            heights.append(bnd[1] - bnd[0])
        if not xs:
            xs, bottoms, heights = [x0 + (x1 - x0) / 2], [y0 + band[1]], [xh0]
        a, slope = _theil_sen(np.array(xs, np.float64), np.array(bottoms, np.float64))
        lines.append(Line(g, x0, x1, y0, y1, max(float(np.median(heights)), 4.0), a, slope, ink))
    lines.sort(key=lambda ln: ln.baseline(ln.x0))
    return lines


# --------------------------------------------------------------------------- alignment of one line
@dataclass
class Placed:
    char: str
    word: int
    x0: int  # page columns [x0, x1)
    x1: int
    mask: np.ndarray  # ink of this character inside the line box (line-local rows, columns x0..x1)
    cost: float
    size_cost: float
    shape_cost: float
    accepted: bool = False
    informed: bool = True  # its shape was compared with existing samples


def _boundaries(ink: np.ndarray, xh: float, stroke: float) -> list[tuple[int, int, float, bool]]:
    """Possible cut positions in a line: (left, right, cost, is_gap).

    Gaps between strokes cost nothing. Thin points (one joining stroke) cost a
    little. Columns crossing thick ink are never used.
    """
    prof = (ink > 0).sum(axis=0)
    W = len(prof)
    out: list[tuple[int, int, float, bool]] = []
    x = 0
    while x < W:
        if prof[x] == 0:
            s = x
            while x < W and prof[x] == 0:
                x += 1
            out.append((s, x, 0.0, True))
        else:
            x += 1
    # Thin points: local minima of the ink profile inside strokes.
    win = max(2, int(0.12 * xh))
    limit = 2.6 * stroke
    for x in range(1, W - 1):
        p = prof[x]
        if p == 0 or p > limit:
            continue
        lo, hi = max(0, x - win), min(W, x + win + 1)
        if p <= prof[lo:hi].min():
            if out and not out[-1][3] and x - out[-1][0] <= win:
                continue  # one candidate per valley
            out.append((x, x, 0.35 * p / max(stroke, 1.0), False))
    out.sort(key=lambda t: t[0])
    return out


SKIP = "~~"  # transcript token: one written word to ignore (unreadable, crossed out)


def align_line(
    line: Line, text: str, models: dict[str, _CharModel], stroke: float
) -> tuple[list[Placed], float] | None:
    """Cut one written line into the characters of ``text``. Returns (placements, mean cost).

    A ``~~`` word in ``text`` matches one written word of any width without
    labelling it. Spaces strongly prefer clear gaps but may fall elsewhere at a
    cost, so one wrong space only spoils the words next to it.
    """
    words = text.split()
    # Units: one per character, or one per skipped word.
    units: list[tuple[str, int]] = []
    for wi, w in enumerate(words):
        if w == SKIP:
            units.append((SKIP, wi))
        else:
            units.extend((c, wi) for c in w)
    n = len(units)
    if n == 0 or all(u[0] == SKIP for u in units):
        return None
    xh = line.xh
    ink = line.ink
    W = ink.shape[1]
    cands = _boundaries(ink, xh, stroke)
    B: list[tuple[int, int, float, bool]] = [(0, 0, 0.0, True), *cands, (W, W, 0.0, True)]
    nb = len(B)
    if nb - 1 < n:
        return None
    col = np.arange(W)
    base_line = line.baseline(line.x0 + col) - line.y0

    seg_cache: dict[tuple[int, int], tuple | None] = {}

    def seg_features(p: int, q: int):
        key = (p, q)
        if key in seg_cache:
            return seg_cache[key]
        a, b = B[p][1], B[q][0]
        feat = None
        if b > a:
            sl = ink[:, a:b]
            rows = np.nonzero(sl.any(axis=1))[0]
            cols = np.nonzero(sl.any(axis=0))[0]
            if rows.size:
                w = (cols[-1] - cols[0] + 1) / xh
                base = float(base_line[a + cols[0] : a + cols[-1] + 1].mean())
                feat = (w, (base - rows[0]) / xh, (rows[-1] + 1 - base) / xh, template(sl))
        seg_cache[key] = feat
        return feat

    def boundary_cost(p: int, space: bool, first: bool) -> float:
        bp = B[p]
        if first:
            return 0.0
        gap = (bp[1] - bp[0]) / xh
        if space:
            if not bp[3]:
                return 2.2 + bp[2]  # a space where the pen did not lift
            return 0.0 if gap >= 0.45 else (0.45 - gap) * 5
        # Inside a word: a wide gap here suggests a missing space.
        return bp[2] + (max(0.0, gap - 0.6) * 3 if bp[3] else 0.0)

    INF = float("inf")
    best = np.full((n + 1, nb), INF)
    back = np.full((n + 1, nb), -1, np.int32)
    unit_cost = np.zeros((n + 1, nb))
    best[0, 0] = 0.0
    for i in range(1, n + 1):
        ch, wi = units[i - 1]
        skip = ch == SKIP
        model = None if skip else _model(models, ch)
        space_before = i > 1 and units[i - 2][1] != wi
        max_w = 40 * xh if skip else max(2.6, 2.2 * model.width) * xh
        for q in range(1, nb):
            if (i == n) != (q == nb - 1):
                continue
            if skip and not B[q][3]:
                continue  # a skipped word ends at a gap
            for p in range(q - 1, -1, -1):
                if B[q][0] - B[p][1] > max_w:
                    break
                prev = best[i - 1, p]
                if prev == INF or (i > 1 and p == 0):
                    continue
                if skip and p > 0 and not B[p][3]:
                    continue
                bcost = boundary_cost(p, space_before, i == 1)
                f = seg_features(p, q)
                if f is None:
                    continue
                if skip:
                    c = 0.8
                else:
                    size, shape = model.cost(f[0], f[1], f[2], f[3])
                    c = size + shape
                total = prev + bcost + c
                if total < best[i, q]:
                    best[i, q] = total
                    back[i, q] = p
                    unit_cost[i, q] = bcost + c
    if best[n, nb - 1] == INF:
        return None
    path = [nb - 1]
    for i in range(n, 0, -1):
        path.append(int(back[i, path[-1]]))
    path.reverse()
    placed: list[Placed] = []
    for i in range(n):
        ch, wi = units[i]
        if ch == SKIP:
            continue
        p, q = path[i], path[i + 1]
        a, b = B[p][1], B[q][0]
        f = seg_features(p, q)
        model = _model(models, ch)
        size, shape = model.cost(f[0], f[1], f[2], f[3])
        placed.append(
            Placed(
                ch,
                wi,
                line.x0 + a,
                line.x0 + b,
                ink[:, a:b].copy(),
                float(unit_cost[i + 1, q]),
                size,
                shape,
                informed=model.templates is not None and f[3] is not None,
            )
        )
    return placed, float(best[n, nb - 1] / n)


def _accept_words(placed: list[Placed]) -> None:
    by_word: dict[int, list[Placed]] = {}
    for p in placed:
        by_word.setdefault(p.word, []).append(p)
    for items in by_word.values():
        ok = (
            all(
                p.size_cost <= (MAX_SIZE if p.informed else MAX_SIZE_BLIND) and p.shape_cost <= MAX_SHAPE for p in items
            )
            and max(p.size_cost + p.shape_cost for p in items) <= MAX_CHAR_COST
            and float(np.mean([p.size_cost + p.shape_cost for p in items])) <= MAX_WORD_MEAN
        )
        for p in items:
            p.accepted = bool(ok)


# --------------------------------------------------------------------------- matching lines to the transcript
def _expected_width(text: str, models: dict[str, _CharModel]) -> float:
    w = 0.0
    for word in text.split():
        w += 2.5 if word == SKIP else sum(_model(models, c).width + 0.12 for c in word)
        w += 0.6
    return max(w - 0.6, 0.3)


def _word_gaps(line: Line) -> int:
    """Number of clear gaps (at least half an x-height) inside a written line."""
    prof = (line.ink > 0).sum(axis=0)
    n, run = 0, 0
    for v in prof:
        if v == 0:
            run += 1
        else:
            if run >= 0.5 * line.xh:
                n += 1
            run = 0
    return n


def _match_at(lines, texts, exp, gaps, spaces, scale, ink_small):
    nl, nt = len(lines), len(texts)
    inf = float("inf")
    D = np.full((nl + 1, nt + 1), inf)
    D[0, :] = np.arange(nt + 1) * 2.0
    D[:, 0] = [0.0] + [0.3 if ink_small[i] else 2.5 for i in range(nl)]
    D[:, 0] = np.cumsum(D[:, 0])
    move = np.zeros((nl + 1, nt + 1), np.int8)
    for i in range(1, nl + 1):
        ln = lines[i - 1]
        skip_line = 0.3 if ink_small[i - 1] else 2.5
        for j in range(1, nt + 1):
            c_w = abs(math.log(max(ln.width, 1) / max(exp[j - 1] * scale * ln.xh, 1))) * 4
            c_g = abs(math.log((gaps[i - 1] + 1) / (spaces[j - 1] + 1))) * 1.2
            cands = ((D[i - 1, j] + skip_line, 1), (D[i, j - 1] + 2.0, 2), (D[i - 1, j - 1] + c_w + c_g, 3))
            D[i, j], move[i, j] = min(cands)
    j = min(range(nt + 1), key=lambda k: D[nl, k] + 2.0 * (nt - k))
    total = D[nl, j] + 2.0 * (nt - j)
    pairs, i = [], nl
    while i > 0 and j > 0:
        m = move[i, j]
        if m == 3:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif m == 1:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return total, pairs


def match_lines(
    lines: list[Line], texts: list[str], models: dict[str, _CharModel]
) -> tuple[list[tuple[int, int]], float]:
    """Monotonic matching of written lines to transcript lines; either side may be skipped.

    Lines are compared by width and by their number of word gaps. People space
    their letters differently, so the width scale of the page is found too.
    Returns (pairs, scale).
    """
    if not lines or not texts:
        return [], 1.0
    exp = [_expected_width(t, models) for t in texts]
    spaces = [len(t.split()) - 1 for t in texts]
    gaps = [_word_gaps(ln) for ln in lines]
    inks = [ln.ink.sum() / 255 for ln in lines]
    med_ink = float(np.median(inks))
    small = [v < 0.15 * med_ink for v in inks]
    best = None
    for scale in np.geomspace(0.6, 3.2, 31):
        total, pairs = _match_at(lines, texts, exp, gaps, spaces, float(scale), small)
        if best is None or total < best[0]:
            best = (total, pairs, float(scale))
    return best[1], best[2]


# --------------------------------------------------------------------------- a whole page
@dataclass
class PageResult:
    glyphs: list[RawGlyph]
    placed: list[tuple[Line, Placed]]
    lines_found: int
    lines_matched: int
    words_total: int
    words_accepted: int
    scale: float
    message: str
    angle: float = 0.0  # degrees the page was turned to make its lines level

    @property
    def per_char(self) -> dict[str, int]:
        return dict(Counter(g.char for g in self.glyphs).most_common())


def _stroke(dk: Darkness, blobs: list[Blob]) -> float:
    vals = []
    for b in blobs[:: max(1, len(blobs) // 60)]:
        # A blank border: with no background pixel the distance map is meaningless.
        m = np.pad((b.mask > 0).astype(np.uint8), 1)
        if m.sum() < 10:
            continue
        d = cv2.distanceTransform(m, cv2.DIST_L2, 3)
        ridge = d[d >= max(1.0, np.percentile(d[m > 0], 70))]
        if ridge.size:
            vals.append(2 * float(np.median(ridge)))
    return float(np.median(vals)) if vals else 3.0


def transcript_lines(text: str) -> list[str]:
    return [" ".join(normalize(ln).split()) for ln in text.splitlines() if ln.strip()]


def skew_angle(dk: Darkness, limit: float = 8.0) -> float:
    """The angle (degrees) that levels the page's lines: the one giving the sharpest row profile."""
    m = (dk.dark > dk.threshold).astype(np.float32)
    f = 800.0 / max(m.shape)
    if f < 1:
        m = cv2.resize(m, (max(1, int(m.shape[1] * f)), max(1, int(m.shape[0] * f))), interpolation=cv2.INTER_AREA)
    if m.sum() < 50:
        return 0.0
    h, w = m.shape
    c = (w / 2, h / 2)

    def score(a: float) -> float:
        r = cv2.warpAffine(m, cv2.getRotationMatrix2D(c, a, 1.0), (w, h), flags=cv2.INTER_LINEAR)
        prof = r.sum(axis=1)
        return float((prof**2).sum())

    angles = np.arange(-limit, limit + 1e-6, 0.5)
    best = max(angles, key=score)
    fine = np.arange(best - 0.5, best + 0.5 + 1e-6, 0.1)
    return float(max(fine, key=score))


def is_sideways(rgba: np.ndarray) -> bool:
    """True when the writing runs up or down the picture (a photo taken sideways).

    Lines of text make the ink profile across them spiky; along them it is even.
    """
    dk = ink_darkness(rgba)
    blobs = real_ink(dk)
    if len(blobs) < 8:
        return False
    m = np.zeros(dk.dark.shape, np.float32)
    for bl in blobs:
        m[bl.y : bl.y1, bl.x : bl.x1] += bl.mask > 0
    rows, cols = m.sum(axis=1), m.sum(axis=0)

    def spread(v: np.ndarray) -> float:
        return float(v.std() / (v.mean() + 1e-6))

    return spread(cols) > 1.5 * spread(rows)


def level_page(rgba: np.ndarray) -> tuple[np.ndarray, float]:
    """Turn a page so its lines run level. Returns (image, angle)."""
    a = skew_angle(ink_darkness(rgba))
    if abs(a) < 0.3:
        return rgba, 0.0
    h, w = rgba.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
    out = cv2.warpAffine(rgba, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return out, a


def learn_page(rgba: np.ndarray, transcript: str, samples: dict[str, list[tuple[np.ndarray, float]]]) -> PageResult:
    """Find the transcript's characters on a written page. ``samples``: the style's existing glyphs.

    The page is levelled first; positions in the result refer to the levelled
    page (see ``alignment_image``).
    """
    texts = transcript_lines(transcript)
    rgba, angle = level_page(rgba)
    dk = ink_darkness(rgba)
    blobs = real_ink(dk)
    lines = find_lines(blobs, dk.dark.shape)
    if not texts:
        return PageResult([], [], len(lines), 0, 0, 0, 1.0, "The transcript is empty.")
    if not lines:
        return PageResult([], [], 0, 0, 0, 0, 1.0, "No handwriting was found on this page.")
    models = build_models(samples)
    stroke = _stroke(dk, blobs)
    pairs, _spread = match_lines(lines, texts, models)
    placed_all: list[tuple[Line, Placed]] = []
    words_total = words_ok = 0
    matched = 0
    for li, tj in pairs:
        line = lines[li]
        res = align_line(line, texts[tj], models, stroke)
        words_total += len(texts[tj].split())
        if res is None:
            continue
        placed, mean = res
        matched += 1
        _accept_words(placed)
        words_ok += len({p.word for p in placed if p.accepted})
        placed_all.extend((line, p) for p in placed)
    glyphs = []
    order = 0
    xhs = [ln.xh for ln, _ in placed_all]
    page_xh = float(np.median(xhs)) if xhs else 20.0
    per_line: dict[int, list[RawGlyph]] = {}
    for line, p in placed_all:
        if not p.accepted or p.char in NOT_LEARNED:
            continue
        g = _glyph(dk, line, p, order)
        if g is not None:
            glyphs.append(g)
            per_line.setdefault(id(line), []).append(g)
            order += 1
    calibrate_sizes(per_line, samples)
    match_strokes(glyphs, samples)
    msg = (
        f"Matched {matched} of {len(texts)} transcript lines to {len(lines)} written lines; "
        f"kept {words_ok} of {words_total} words ({len(glyphs)} characters)."
    )
    return PageResult(
        glyphs, placed_all, len(lines), matched, words_total, words_ok, LIB_X_HEIGHT / page_xh, msg, angle
    )


def _reference_heights(samples: dict[str, list[tuple[np.ndarray, float]]]) -> dict[str, float]:
    ref = {c: float(np.median([a.shape[0] for a, _ in items])) for c, items in samples.items() if items}
    if not ref:
        # No samples yet: size rules in x-heights.
        ref = {c: (PRIORS[c][1] + max(PRIORS[c][2], 0.0)) * LIB_X_HEIGHT for c in PRIORS if c.isalnum()}
    return ref


def calibrate_sizes(per_line: dict[int, list[RawGlyph]], samples: dict[str, list[tuple[np.ndarray, float]]]) -> None:
    """Scale each line's characters to the size of the style's own samples.

    The x-height measured from a line's ink profile is only an estimate. The
    characters cut from the line give a better one: compared with the same
    characters' existing samples, their median size ratio says how much the
    whole line must grow or shrink. Lines with too few such characters use the
    page's ratio.
    """
    ref = _reference_heights(samples)
    ratios: dict[int, list[float]] = {}
    for key, items in per_line.items():
        ratios[key] = [ref[g.char] / g.alpha.shape[0] for g in items if g.char.isalnum() and g.char in ref]
    every = [r for rs in ratios.values() for r in rs]
    page = float(np.median(every)) if every else 1.0
    for key, items in per_line.items():
        rs = ratios[key]
        f = float(np.median(rs)) if len(rs) >= 3 else page
        f = float(np.clip(f, 0.6, 1.6))
        if abs(f - 1.0) < 0.03:
            continue
        for g in items:
            h, w = g.alpha.shape
            nh, nw = max(1, round(h * f)), max(1, round(w * f))
            g.alpha = cv2.resize(g.alpha, (nw, nh), interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
            g.baseline = g.baseline * nh / h


def match_strokes(glyphs: list[RawGlyph], samples: dict[str, list[tuple[np.ndarray, float]]]) -> None:
    """Thin a page's characters to the pen width of the style's samples.

    Pages are often written or scanned with a bolder line than the sample
    sheet; mixed in one document, the bold letters look patchy. One width is
    measured per page (single letters are too noisy), so the page's own small
    variations remain.
    """
    from .extract import stroke_width

    refs = [a for items in samples.values() for a, _ in items]
    if not refs or not glyphs:
        return
    ref_w = float(np.median([stroke_width(np.pad(a, 2)) for a in refs[:: max(1, len(refs) // 60)]]))
    page_w = float(np.median([stroke_width(np.pad(g.alpha, 2)) for g in glyphs[:: max(1, len(glyphs) // 60)]]))
    if page_w < 1.15 * ref_w:
        return
    r = min(int(round((page_w - ref_w) / 2)), int(page_w / 2 - 1.5))
    if r < 1:
        return
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    for g in glyphs:
        thin = cv2.erode(g.alpha, k)
        thin = cv2.GaussianBlur(thin, (0, 0), 0.6)
        if (thin > 110).sum() >= 0.25 * max(1, (g.alpha > 110).sum()):  # never erase a fine character
            # Thinning can break a cut joining stroke off into a loose dot.
            thin, _tx, ty = trim(drop_strays(thin, g.char))
            g.alpha = thin
            g.baseline -= ty


# Characters written with a separate small mark (a dot, a second stroke).
HAS_MARKS = set('ijJ!?;:="%&*#+<>^~')

# Largest size (in x-heights) of small marks learned from pages.
MARK_LIMITS = {".": (0.45, 0.45), "-": (0.35, 1.3), "_": (0.35, 1.6)}  # (height, width)


def drop_strays(alpha: np.ndarray, ch: str | None = None) -> np.ndarray:
    """Remove small marks that are not part of a character (a neighbour's dot or a speck).

    Marks above or below the main stroke, like the dot of an i, are kept.
    Characters that are never written with a separate small mark lose every
    small extra part.
    """
    m = (alpha > 60).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 2:
        return alpha
    main = 1 + int(np.argmax(st[1:, 4]))
    mx0, mx1 = st[main, 0], st[main, 0] + st[main, 2]
    my0, mh = st[main, 1], st[main, 3]
    my1 = my0 + mh
    tol = 0.12 * st[main, 2] + 1
    out = alpha.copy()
    for i in range(1, n):
        if i == main:
            continue
        x0, x1, area = st[i, 0], st[i, 0] + st[i, 2], st[i, 4]
        y0, y1 = st[i, 1], st[i, 1] + st[i, 3]
        level = y1 > my0 + 0.2 * mh and y0 < my1 - 0.2 * mh  # at the height of the main stroke
        beside = level and (x1 <= mx0 + tol or x0 >= mx1 - tol)
        lone = ch is not None and ch.isalnum() and ch not in HAS_MARKS and area < 0.12 * st[main, 4]
        if (area < 0.3 * st[main, 4] and beside) or lone:
            grow = cv2.dilate((lab == i).astype(np.uint8), np.ones((3, 3), np.uint8))
            out[(grow > 0) & (lab != main)] = 0
    return out


def _glyph(dk: Darkness, line: Line, p: Placed, order: int) -> RawGlyph | None:
    rows = np.nonzero(p.mask.any(axis=1))[0]
    cols = np.nonzero(p.mask.any(axis=0))[0]
    if rows.size == 0:
        return None
    y0 = line.y0 + int(rows[0])
    x0 = p.x0 + int(cols[0])
    h = int(rows[-1] - rows[0] + 1)
    w = int(cols[-1] - cols[0] + 1)
    mask = p.mask[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1]
    scale = LIB_X_HEIGHT / line.xh
    alpha, (ox, oy) = crop_and_upscale(dk, (x0, y0, w, h), mask, scale)
    alpha, _tx, ty = trim(drop_strays(alpha, p.char))
    if alpha.shape[0] < 3 or alpha.shape[1] < 2:
        return None
    lim = MARK_LIMITS.get(p.char)
    if lim and (alpha.shape[0] > lim[0] * LIB_X_HEIGHT or alpha.shape[1] > lim[1] * LIB_X_HEIGHT):
        return None
    base_src = line.baseline(x0 + w / 2)
    baseline = (base_src - oy) * scale - ty
    return RawGlyph(p.char, None, alpha, float(baseline), (x0, y0, w, h), -1, order)


# --------------------------------------------------------------------------- consistency across pages
def consistent(
    candidates: list[RawGlyph],
    existing: dict[str, list[tuple[np.ndarray, float]]],
    max_per_char: int = 16,
) -> tuple[list[RawGlyph], list[RawGlyph]]:
    """Keep samples that look like the rest of their character. Returns (kept, dropped).

    A sample is dropped when it matches its own character clearly worse than
    the others do, or when it looks more like another character's samples.
    Each character keeps at most ``max_per_char`` new samples (the most typical).
    """
    tpl: dict[int, np.ndarray | None] = {id(g): template(g.alpha) for g in candidates}
    groups: dict[str, list[RawGlyph]] = {}
    for g in candidates:
        groups.setdefault(g.char, []).append(g)
    # Reference shape per character: existing samples plus new candidates.
    refs: dict[str, np.ndarray] = {}
    for ch in set(groups) | set(existing):
        vecs = [t for t in (template(a) for a, _ in existing.get(ch, [])) if t is not None]
        vecs += [tpl[id(g)] for g in groups.get(ch, []) if tpl[id(g)] is not None]
        if vecs:
            refs[ch] = np.stack(vecs)
    kept: list[RawGlyph] = []
    dropped: list[RawGlyph] = []
    for ch, items in groups.items():
        R = refs.get(ch)
        # Much bigger or smaller than this character's existing samples: a bad cut.
        ex = [a.shape[0] for a, _ in existing.get(ch, [])]
        if len(ex) >= 2:
            med_h = float(np.median(ex))
            fits = [g for g in items if abs(g.alpha.shape[0] / med_h - 1.0) <= 0.25]
            fit_ids = {id(g) for g in fits}
            dropped.extend(g for g in items if id(g) not in fit_ids)
            items = fits
        scored = []
        for g in items:
            t = tpl[id(g)]
            if t is None or R is None:
                dropped.append(g)
                continue
            sims = R @ t
            # Similarity to the others of this character (ignore itself: the top match).
            own = float(np.median(np.sort(sims)[:-1])) if len(sims) > 1 else 1.0
            scored.append((own, g, t))
        if not scored:
            continue
        owns = np.array([s for s, _, _ in scored])
        med = float(np.median(owns))
        mad = float(np.median(np.abs(owns - med))) + 1e-3
        floor = med - 3.0 * mad if len(scored) >= 4 else 0.25
        survivors = []
        for own, g, t in scored:
            if own < min(floor, 0.9) or own < 0.2:
                dropped.append(g)
                continue
            # Looks more like another character?
            rival = 0.0
            for other, Ro in refs.items():
                if other == ch or len(Ro) < 2:
                    continue
                rival = max(rival, float(np.median(Ro @ t)))
            if rival > own + 0.08:
                dropped.append(g)
                continue
            survivors.append((own, g))
        survivors.sort(key=lambda s: -s[0])
        # Keep the most typical, but spread over the range for variety.
        if len(survivors) > max_per_char:
            idx = np.linspace(0, len(survivors) - 1, max_per_char).round().astype(int)
            chosen = {int(i) for i in idx}
            for k, (_, g) in enumerate(survivors):
                (kept if k in chosen else dropped).append(g)
        else:
            kept.extend(g for _, g in survivors)
    return kept, dropped


def alignment_image(rgba: np.ndarray, result: PageResult) -> np.ndarray:
    """The page with every aligned character boxed: green kept, red skipped (RGB)."""
    if result.angle:
        h, w = rgba.shape[:2]
        M = cv2.getRotationMatrix2D((w / 2, h / 2), result.angle, 1.0)
        rgba = cv2.warpAffine(rgba, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    vis = rgba[..., :3].copy()
    vis = (vis.astype(np.float32) * 0.85 + 38).astype(np.uint8)
    for line, p in result.placed:
        rows = np.nonzero(p.mask.any(axis=1))[0]
        if rows.size == 0:
            continue
        y0, y1 = line.y0 + int(rows[0]), line.y0 + int(rows[-1]) + 1
        col = (20, 150, 60) if p.accepted else (210, 40, 40)
        cv2.rectangle(vis, (p.x0, y0), (p.x1 - 1, y1), col, 1)
        cv2.putText(vis, p.char, (p.x0, max(10, y0 - 2)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, col, 1, cv2.LINE_AA)
    return vis
