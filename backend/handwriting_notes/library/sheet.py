"""Split a photo or scan holding many handwritten characters into glyphs.

Pipeline: ink darkness -> binary mask -> connected components -> merge broken
strokes and dots -> text rows -> glyphs -> groups (runs separated by wide
gaps). A sheet written in a known order ("aaaa bbbb ...") is then labelled by
assigning groups to that order. Anything that does not fit is returned
unlabelled so the user can label it on screen; nothing is guessed silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .clean import Darkness, ink_darkness

DEFAULT_ORDER = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"


@dataclass
class Blob:
    """One glyph candidate in source-image pixels."""

    x: int
    y: int
    w: int
    h: int
    mask: np.ndarray  # uint8 0/255, h x w, only this glyph's strokes
    area: int
    row: int = -1
    group: int = -1

    @property
    def x1(self) -> int:
        return self.x + self.w

    @property
    def y1(self) -> int:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2


@dataclass
class Row:
    index: int
    blobs: list[Blob] = field(default_factory=list)

    @property
    def top(self) -> int:
        return min(b.y for b in self.blobs)

    @property
    def bottom(self) -> int:
        return max(b.y1 for b in self.blobs)


@dataclass
class SheetResult:
    darkness: Darkness
    rows: list[Row]
    groups: list[list[Blob]]  # in reading order
    labels: list[str | None]  # one per group; None = needs labelling
    order_matched: bool
    message: str

    @property
    def blobs(self) -> list[Blob]:
        return [b for g in self.groups for b in g]


def _merge(a: Blob, b: Blob, labels: np.ndarray | None = None) -> Blob:
    x, y = min(a.x, b.x), min(a.y, b.y)
    x1, y1 = max(a.x1, b.x1), max(a.y1, b.y1)
    m = np.zeros((y1 - y, x1 - x), np.uint8)
    m[a.y - y : a.y1 - y, a.x - x : a.x1 - x] |= a.mask
    m[b.y - y : b.y1 - y, b.x - x : b.x1 - x] |= b.mask
    return Blob(x, y, x1 - x, y1 - y, m, a.area + b.area)


def find_blobs(dk: Darkness) -> list[Blob]:
    """Connected ink components, with paper edges and specks removed.

    Uses hysteresis: faint pixels count as ink only when they touch clearly
    dark ink. This keeps thin, light parts of a stroke attached to the rest of
    the letter while ignoring faint show-through from the back of the page.
    """
    span = dk.ink_level - dk.noise_level
    strong = (dk.dark > dk.threshold).astype(np.uint8)
    weak = (dk.dark > dk.noise_level + 0.2 * span).astype(np.uint8)
    weak = cv2.morphologyEx(weak, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(weak * 255, connectivity=8)
    has_strong = np.zeros(n, bool)
    has_strong[np.unique(lab[strong > 0])] = True
    has_strong[0] = False
    H, W = weak.shape
    raw: list[Blob] = []
    for i in range(1, n):
        if not has_strong[i]:
            continue
        x, y, w, h, area = (int(v) for v in st[i])
        if area < 4:
            continue
        # Shapes touching the border are usually the table or page edge.
        if x <= 1 or y <= 1 or x + w >= W - 1 or y + h >= H - 1:
            continue
        # Very long thin shapes are page edges, folds or ruled lines.
        if max(w, h) > 0.25 * max(H, W) or (w > 12 * h and w > 40):
            continue
        m = (lab[y : y + h, x : x + w] == i).astype(np.uint8) * 255
        raw.append(Blob(x, y, w, h, m, area))
    if not raw:
        return []
    areas = np.array([b.area for b in raw])
    typical = float(np.percentile(areas, 75))
    return [b for b in raw if b.area >= max(5, 0.03 * typical) or max(b.w, b.h) >= 0.5 * np.sqrt(typical)]


def _attach_dots(blobs: list[Blob]) -> list[Blob]:
    """Join small marks (i/j dots, accents) to the letter right below them."""
    if len(blobs) < 2:
        return blobs
    med_h = float(np.median([b.h for b in blobs]))
    med_a = float(np.median([b.area for b in blobs]))
    blobs = sorted(blobs, key=lambda b: b.area)
    out = list(blobs)
    for d in blobs:
        if d not in out or d.area > 0.35 * med_a or d.h > 0.6 * med_h:
            continue
        best, best_gap = None, None
        for b in out:
            if b is d or (b.area < 1.5 * d.area and b.h < 1.3 * d.h):
                continue
            ov = min(d.x1, b.x1) - max(d.x, b.x)
            gap = b.y - d.y1
            if ov >= -0.6 * med_h and -0.1 * med_h <= gap <= 0.9 * med_h:
                if best_gap is None or gap < best_gap:
                    best, best_gap = b, gap
        if best is not None:
            out.remove(d)
            out.remove(best)
            out.append(_merge(best, d))
    return out


def _rows(blobs: list[Blob]) -> list[Row]:
    """Group blobs into text rows by splitting at large jumps in centre height."""
    if not blobs:
        return []
    med_h = float(np.median([b.h for b in blobs]))
    items = sorted(blobs, key=lambda b: b.y + b.h / 2)
    rows: list[list[Blob]] = [[items[0]]]
    for prev, b in zip(items, items[1:]):
        if (b.y + b.h / 2) - (prev.y + prev.h / 2) > 1.0 * med_h:
            rows.append([])
        rows[-1].append(b)
    return [Row(i, sorted(r, key=lambda b: b.x)) for i, r in enumerate(rows)]


def _merge_in_row(row: Row, med_w: float, med_h: float) -> None:
    """Join pieces of one character: i/j dots, broken strokes, crossbars."""
    changed = True
    blobs = sorted(row.blobs, key=lambda b: b.x)
    while changed:
        changed = False
        for i in range(len(blobs)):
            for j in range(i + 1, len(blobs)):
                a, b = blobs[i], blobs[j]
                ov = min(a.x1, b.x1) - max(a.x, b.x)
                if ov <= -0.15 * med_w:
                    continue
                small = min(a.w, b.w)
                # Strong horizontal overlap: same character (dot over stem,
                # a stroke broken by compression, the bar of a t or f).
                ratio = min(a.area, b.area) / max(a.area, b.area)
                tiny = ratio < 0.3 and min(a.h, b.h) < 0.6 * med_h
                # Two whole letters can overlap (the hook of a j under the
                # next j), so overlap alone only merges clearly unequal parts.
                if (
                    (ov >= 0.7 * small and ratio < 0.55)
                    or (ov >= 0.45 * small and ratio < 0.3)
                    or (ov > -0.08 * med_w and tiny)
                ):
                    blobs[i] = _merge(a, b)
                    del blobs[j]
                    changed = True
                    break
            if changed:
                break
    row.blobs = sorted(blobs, key=lambda b: b.x)


def _split_groups(rows: list[Row]) -> list[list[Blob]]:
    """Split each row into groups separated by gaps much wider than letter gaps."""
    gaps = []
    for r in rows:
        for a, b in zip(r.blobs, r.blobs[1:]):
            gaps.append(max(1, b.x - a.x1))
    if not gaps:
        return [r.blobs[:] for r in rows if r.blobs]
    g = np.log(np.array(gaps, np.float32))
    # Two-cluster split of log gap sizes (Otsu on 1-D data).
    vals = np.sort(g)
    best, thr = -1.0, float(vals[-1]) + 1
    for k in range(1, len(vals)):
        w0, w1 = k / len(vals), 1 - k / len(vals)
        m0, m1 = vals[:k].mean(), vals[k:].mean()
        score = w0 * w1 * (m0 - m1) ** 2
        if score > best:
            best, thr = score, (vals[k - 1] + vals[k]) / 2
    # Only trust the split when the two clusters are clearly apart.
    small = vals[vals < thr]
    large = vals[vals >= thr]
    if not len(small) or not len(large) or np.exp(large.mean() - small.mean()) < 2.0:
        thr = float(vals[-1]) + 1
    groups: list[list[Blob]] = []
    for r in rows:
        cur: list[Blob] = []
        for b in r.blobs:
            if cur and np.log(max(1, b.x - cur[-1].x1)) >= thr:
                groups.append(cur)
                cur = []
            cur.append(b)
        if cur:
            groups.append(cur)
    return groups


def _groups_for_count(rows: list[Row], want: int) -> list[list[Blob]] | None:
    """Split rows into exactly ``want`` groups, one per expected character.

    A sample sheet usually repeats each character the same number of times,
    so the split maximises the width of the chosen gaps while keeping group
    sizes close to the typical size. Solved exactly with dynamic programming:
    per row (cost of each possible number of groups), then across rows.
    The result is rejected (manual labelling instead) unless every chosen gap
    is clearly wider than every gap left inside a group of the same row.
    """
    total = sum(len(r.blobs) for r in rows)
    if want < len(rows) or want > total:
        return None
    s = max(1.0, total / want)
    lam = 0.6
    INF = float("inf")
    row_best: list[dict[int, tuple[float, list[int]]]] = []
    for r in rows:
        n = len(r.blobs)
        h = float(np.median([b.h for b in r.blobs])) or 1.0
        rel = [max(0.02, (b.x - a.x1) / h) for a, b in zip(r.blobs, r.blobs[1:])]
        base = float(np.median(rel)) if rel else 1.0
        reward = [float(np.log(g / max(base, 0.05))) for g in rel]  # reward for cutting before blob k+1
        # f[m][j]: best cost putting first j blobs into m groups (last group ends at j)
        maxg = n
        f = [[INF] * (n + 1) for _ in range(maxg + 1)]
        back = [[-1] * (n + 1) for _ in range(maxg + 1)]
        f[0][0] = 0.0
        for m in range(1, maxg + 1):
            for j in range(1, n + 1):
                for i in range(m - 1, j):
                    if f[m - 1][i] == INF:
                        continue
                    c = f[m - 1][i] + lam * (j - i - s) ** 2
                    if i > 0:
                        c -= reward[i - 1]
                    if c < f[m][j]:
                        f[m][j], back[m][j] = c, i
        opts: dict[int, tuple[float, list[int]]] = {}
        for m in range(1, maxg + 1):
            if f[m][n] < INF:
                cuts, j = [], n
                for mm in range(m, 0, -1):
                    i = back[mm][j]
                    if i > 0:
                        cuts.append(i)
                    j = i
                opts[m] = (f[m][n], sorted(cuts))
        row_best.append(opts)
    # Knapsack over rows: choose groups per row summing to ``want``.
    dp: dict[int, tuple[float, list[int]]] = {0: (0.0, [])}
    for opts in row_best:
        nd: dict[int, tuple[float, list[int]]] = {}
        for tot, (c0, picks) in dp.items():
            for m, (c1, _) in opts.items():
                t = tot + m
                if t > want:
                    continue
                if t not in nd or c0 + c1 < nd[t][0]:
                    nd[t] = (c0 + c1, picks + [m])
        dp = nd
    if want not in dp:
        return None
    picks = dp[want][1]
    out: list[list[Blob]] = []
    for r, m, opts in zip(rows, picks, row_best):
        cuts = set(opts[m][1])
        h = float(np.median([b.h for b in r.blobs])) or 1.0
        rel = [(b.x - a.x1) / h for a, b in zip(r.blobs, r.blobs[1:])]
        cut_g = [rel[k - 1] for k in cuts]
        keep_g = [g for k, g in enumerate(rel, start=1) if k not in cuts]
        if cut_g and keep_g and min(cut_g) < 1.15 * max(keep_g):
            return None
        cur: list[Blob] = []
        for k, b in enumerate(r.blobs):
            if k and k in cuts:
                out.append(cur)
                cur = []
            cur.append(b)
        out.append(cur)
    return out


def _split_blob(b: Blob) -> tuple[Blob, Blob] | None:
    """Cut a blob holding two touching letters at its thinnest column."""
    col = (b.mask > 0).sum(axis=0).astype(np.float32)
    lo, hi = int(b.w * 0.3), int(b.w * 0.7)
    if hi - lo < 2:
        return None
    cut = lo + int(np.argmin(col[lo:hi]))
    parts = []
    for x0, x1 in ((0, cut), (cut, b.w)):
        m = b.mask[:, x0:x1]
        ys = np.nonzero(m.any(axis=1))[0]
        if ys.size == 0:
            return None
        m = m[ys[0] : ys[-1] + 1]
        parts.append(Blob(b.x + x0, b.y + int(ys[0]), x1 - x0, m.shape[0], m.copy(), int((m > 0).sum())))
    return parts[0], parts[1]


def _repair_groups(groups: list[list[Blob]]) -> list[list[Blob]]:
    """Make group sizes agree with the usual number of samples per character.

    Only used when most groups share one size (a sample sheet). Extra blobs
    are narrow fragments, so the narrowest is joined to its nearest neighbour;
    a missing blob means two letters touch, so the widest blob is split.
    """
    sizes = [len(g) for g in groups]
    if not sizes:
        return groups
    vals, counts = np.unique(sizes, return_counts=True)
    mode = int(vals[np.argmax(counts)])
    if counts.max() < 0.7 * len(groups) or mode < 2:
        return groups
    out = []
    for g in groups:
        g = sorted(g, key=lambda b: b.x)
        for _ in range(4):
            if len(g) <= mode:
                break
            med_w = float(np.median([b.w for b in g]))
            k = min(range(len(g)), key=lambda i: g[i].w)
            if g[k].w > 0.75 * med_w:
                break
            nbrs = [j for j in (k - 1, k + 1) if 0 <= j < len(g)]
            j = min(nbrs, key=lambda j: max(g[j].x, g[k].x) - min(g[j].x1, g[k].x1))
            merged = _merge(g[min(j, k)], g[max(j, k)])
            g = g[: min(j, k)] + [merged] + g[max(j, k) + 1 :]
        for _ in range(2):
            if len(g) >= mode:
                break
            widths = [b.w for b in g]
            k = int(np.argmax(widths))
            others = [w for i, w in enumerate(widths) if i != k] or widths
            if widths[k] < 1.6 * float(np.median(others)):
                break
            sp = _split_blob(g[k])
            if sp is None:
                break
            g = g[:k] + list(sp) + g[k + 1 :]
        out.append(g)
    return out


def split_sheet(rgba: np.ndarray, order: str | None = DEFAULT_ORDER) -> SheetResult:
    """Find every glyph on a sheet and label groups using ``order``."""
    dk = ink_darkness(rgba)
    blobs = find_blobs(dk)
    if not blobs:
        return SheetResult(dk, [], [], [], False, "No handwriting was found in this image.")
    blobs = _attach_dots(blobs)
    rows = _rows(blobs)
    med_w = float(np.median([b.w for b in blobs]))
    med_h = float(np.median([b.h for b in blobs]))
    for r in rows:
        _merge_in_row(r, med_w, med_h)
    # Re-estimate sizes after merging and drop leftover specks.
    all_b = [b for r in rows for b in r.blobs]
    med_area = float(np.median([b.area for b in all_b]))
    for r in rows:
        r.blobs = [b for b in r.blobs if b.area >= 0.08 * med_area or b.h >= 0.5 * med_h]
    rows = [r for r in rows if r.blobs]
    for i, r in enumerate(rows):
        r.index = i
        for b in r.blobs:
            b.row = i
    groups = _split_groups(rows)
    for gi, g in enumerate(groups):
        for b in g:
            b.group = gi

    chars = [c for c in (order or "") if not c.isspace()]
    if chars and len(groups) != len(chars):
        fitted = _groups_for_count(rows, len(chars))
        if fitted is not None:
            groups = _repair_groups(fitted)
            for gi, g in enumerate(groups):
                for b in g:
                    b.group = gi
    if chars and len(groups) == len(chars):
        return SheetResult(
            dk, rows, groups, list(chars), True, f"Found {len(groups)} groups matching the expected order."
        )
    msg = (
        (
            f"Found {len(groups)} groups of characters but the expected order has {len(chars)}. "
            "Please label them on the 'Label this character' screen."
        )
        if chars
        else "Please label these characters."
    )
    return SheetResult(dk, rows, groups, [None] * len(groups), False, msg)


def debug_image(rgba: np.ndarray, res: SheetResult) -> np.ndarray:
    """Draw boxes and labels on the image (for the label screen and reports)."""
    vis = cv2.cvtColor(rgba[..., :3].copy(), cv2.COLOR_RGB2BGR)
    colors = [(0, 0, 255), (0, 160, 0), (255, 0, 0), (0, 140, 255)]
    for gi, g in enumerate(res.groups):
        col = colors[gi % len(colors)]
        for b in g:
            cv2.rectangle(vis, (b.x, b.y), (b.x1, b.y1), col, 1)
        lab = res.labels[gi] if gi < len(res.labels) else None
        cv2.putText(vis, lab if lab else "?", (g[0].x, g[0].y - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)
    return vis
