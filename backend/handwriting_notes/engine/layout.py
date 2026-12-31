"""Turn blocks of text into lines and pages.

Layout uses only the text, the settings and the handwriting set: never a
page's random seed. Regenerating a page therefore changes how it is written
but never moves text to another page.

Widths are estimated from each character's average sample width plus the
spacing, with a safety allowance; the renderer then fits each line exactly
inside the margins.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .glyphset import GlyphSet
from .settings import MM, Geometry, RenderSettings, geometry
from .text import Block, parse, words_of

SAFETY = 0.94  # lines are filled to this share of the width (variation room)
START_JITTER = 0.45  # line starts move right by up to this many x-heights
GAP_CHAR_WIDTH = 0.6  # width of the visible gap left for a missing character (x-heights)


@dataclass
class Line:
    kind: str  # text | h1 | h2 | blank | pagenum
    words: list[str]
    x0: float  # where the text starts (px)
    width: float  # room available from x0 (px)
    scale: float = 1.0
    marker: str = ""  # "•" for bullets, "3." for numbers
    marker_x: float = 0.0
    block: int = -1
    index_in_block: int = 0
    block_len: int = 1
    last_in_para: bool = True
    src: int = 0  # which typed line this came from (forced breaks end a line)
    row: int = 0  # line number on its page (set during pagination)

    @property
    def text(self) -> str:
        return " ".join(self.words)


@dataclass
class Page:
    index: int
    lines: list[Line]
    number: int | None = None


@dataclass
class Plan:
    pages: list[Page]
    geom: Geometry
    missing: Counter = field(default_factory=Counter)
    base_scale: float = 1.0  # library px -> page px for body text

    @property
    def page_count(self) -> int:
        return len(self.pages)


class Measurer:
    def __init__(self, gs: GlyphSet, s: RenderSettings):
        self.gs = gs
        self.s = s
        self.xh_px = s.size_mm * MM
        self.base = self.xh_px / gs.x_height
        self.missing: Counter = Counter()
        self.ratio = 1.0  # real/estimated word width (see render.width_ratio)

    def resolve(self, ch: str) -> str | None:
        """The character actually written for ``ch`` (None = leave a gap)."""
        if self.gs.has(ch):
            return ch
        if self.s.missing == "replace":
            r = self.s.replacements.get(ch)
            if r and self.gs.has(r):
                return r
        return None

    def letter_gap(self, scale: float) -> float:
        return 0.2 * self.xh_px * self.s.letter_spacing * scale

    def word_gap(self, scale: float) -> float:
        return 1.0 * self.xh_px * self.s.word_spacing * scale

    def word_width(self, word: str, scale: float, count: bool = False) -> float:
        w = 0.0
        for c in word:
            r = self.resolve(c)
            if r is None:
                if count:
                    self.missing[c] += 1
                w += GAP_CHAR_WIDTH * self.xh_px * scale
            else:
                w += self.gs.advance(r) * self.base * scale
        return (w + max(0, len(word) - 1) * self.letter_gap(scale)) * self.ratio


def _break_word(word: str, avail: float, m: Measurer, scale: float) -> list[str]:
    """Split a word that is wider than a whole line, adding hyphens when available."""
    hy = "-" if m.gs.has("-") else ""
    parts, cur = [], ""
    for c in word:
        if cur and m.word_width(cur + c + hy, scale) > avail:
            parts.append(cur + hy)
            cur = c
        else:
            cur += c
    if cur:
        parts.append(cur)
    return parts


def _wrap(
    text: str, first_x0: float, rest_x0: float, right: float, m: Measurer, scale: float
) -> list[tuple[float, list[str]]]:
    out: list[tuple[float, list[str]]] = []
    x0 = first_x0
    cur: list[str] = []
    cur_w = 0.0
    jitter = START_JITTER * m.xh_px

    def avail_for(x):
        return (right - x - jitter) * SAFETY

    queue = words_of(text)
    while queue:
        w = queue.pop(0)
        ww = m.word_width(w, scale)
        av = avail_for(x0)
        if ww > av:
            parts = _break_word(w, avail_for(rest_x0 if cur else x0), m, scale)
            if len(parts) > 1:
                queue = parts + queue
                continue
        add = ww if not cur else m.word_gap(scale) * 1.15 + ww
        if cur and cur_w + add > av:
            out.append((x0, cur))
            x0, cur, cur_w = rest_x0, [], 0.0
            queue.insert(0, w)
            continue
        cur.append(w)
        cur_w += add
    if cur or not out:
        out.append((x0, cur))
    return out


def build_lines(blocks: list[Block], s: RenderSettings, m: Measurer, left: float, right: float) -> list[Line]:
    lines: list[Line] = []
    xh = m.xh_px
    prev_kind = None
    for bi, b in enumerate(blocks):
        if b.kind == "blank":
            n = s.paragraph_spacing + max(0, b.blank_lines - 1)
            lines.extend(Line("blank", [], left, 0, block=bi) for _ in range(n))
            prev_kind = "blank"
            continue
        # Space before headings (unless the text already has an empty line there).
        if b.kind in ("h1", "h2") and prev_kind not in (None, "blank"):
            lines.extend(Line("blank", [], left, 0, block=bi) for _ in range(s.paragraph_spacing))
        scale = s.heading_scale if b.kind == "h1" else s.subheading_scale if b.kind == "h2" else 1.0
        kind = b.kind if b.kind in ("h1", "h2") else "text"
        block_lines: list[Line] = []
        if b.kind in ("bullet", "number"):
            hang = (2.0 if b.kind == "bullet" else 2.2 + 0.6 * max(0, len(b.marker) - 2)) * xh
            mx = left + b.level * 2.4 * xh
            for x0, ws in _wrap(b.lines[0], mx + hang, mx + hang, right, m, scale):
                block_lines.append(Line(kind, ws, x0, right - x0, scale))
            block_lines[0].marker = "\u2022" if b.kind == "bullet" else b.marker
            block_lines[0].marker_x = mx
        else:
            for li, src in enumerate(b.lines):
                lead = len(src) - len(src.lstrip(" "))
                x_first = left + (s.indent_mm * MM if (li == 0 and kind == "text") else 0) + lead * 0.5 * xh
                for x0, ws in _wrap(src.strip(), x_first, left + lead * 0.5 * xh, right, m, scale):
                    block_lines.append(Line(kind, ws, x0, right - x0, scale, src=li))
        for i, ln in enumerate(block_lines):
            ln.block, ln.index_in_block, ln.block_len = bi, i, len(block_lines)
        lines.extend(block_lines)
        prev_kind = b.kind
    # Count characters that will be missing (once, over the whole text).
    for ln in lines:
        for w in ln.words:
            m.word_width(w, ln.scale, count=True)
    return lines


def _mark_line_ends(lines: list[Line]) -> None:
    """Justified text must not stretch the last line of a paragraph or a forced break."""
    for i, ln in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        ln.last_in_para = nxt is None or nxt.block != ln.block or nxt.kind == "blank" or nxt.src != ln.src


def paginate(lines: list[Line], rows: int) -> list[list[Line]]:
    """Fill pages, avoiding lone paragraph lines and headings at the bottom."""
    pages: list[list[Line]] = []
    i, n = 0, len(lines)
    while i < n:
        while i < n and lines[i].kind == "blank":
            i += 1
        if i >= n:
            break
        end = min(i + rows, n)
        if end < n:
            end = _adjust_break(lines, i, end)
        pages.append(lines[i:end])
        i = end
    return pages


def _adjust_break(lines: list[Line], start: int, end: int) -> int:
    """Move a page break back so that headings stay with their text and no
    paragraph leaves a single line alone. Rules are applied until stable."""
    original = end
    for _ in range(8):
        e = _keep_headings(lines, start, end)
        e = _widow_orphan(lines, start, e)
        if e <= start:
            return original
        if e == end:
            break
        end = e
    # The page must never end on a heading (or a heading + empty line).
    e = _keep_headings(lines, start, end)
    return e if e > start else original


def _keep_headings(lines: list[Line], start: int, end: int) -> int:
    e = end
    while e - 1 > start and (
        lines[e - 1].kind in ("h1", "h2")
        or (lines[e - 1].kind == "blank" and e - 2 > start and lines[e - 2].kind in ("h1", "h2"))
    ):
        e -= 1
    return e


def _widow_orphan(lines: list[Line], start: int, end: int) -> int:
    if end >= len(lines):
        return end
    last, first_next = lines[end - 1], lines[end]
    if last.kind == "blank" or last.block != first_next.block or last.block_len < 2:
        return end
    block_start = end - 1 - last.index_in_block
    on_this = last.index_in_block + 1
    on_next = last.block_len - on_this
    if on_this == 1:  # a lone first line at the bottom: move it over
        return end - 1
    if on_next == 1:  # a lone last line at the top: bring one more line
        return end - 1 if on_this >= 3 else block_start
    return end


def plan_document(text: str, gs: GlyphSet, s: RenderSettings) -> Plan:
    from .render import width_ratio

    m = Measurer(gs, s)
    m.ratio = width_ratio(gs, s)
    blocks = parse(text)
    # Room above and below the line for the tallest/deepest letters (incl. headings).
    max_up = max((smp.baseline for v in gs.chars.values() for smp in v), default=gs.x_height * 1.5)
    max_down = max(
        (smp.alpha.shape[0] - smp.baseline for v in gs.chars.values() for smp in v), default=gs.x_height * 0.6
    )
    up = max_up * m.base * max(s.heading_scale, s.subheading_scale, 1.0) * 1.12 + 0.2 * m.xh_px
    down = max(max_down * m.base * max(s.heading_scale, 1.0) * 1.12, 0.6 * m.xh_px) + 0.15 * m.xh_px
    geom = geometry(s, up, down)
    lines = build_lines(blocks, s, m, geom.left, geom.right)
    _mark_line_ends(lines)
    rows = geom.rows - (2 if s.page_numbers else 0)
    pages = []
    for pi, pl in enumerate(paginate(lines, max(1, rows))):
        for r, ln in enumerate(pl):
            ln.row = r
        pages.append(Page(pi, pl, pi + 1 if s.page_numbers else None))
    if not pages:
        pages = [Page(0, [], 1 if s.page_numbers else None)]
    return Plan(pages, geom, m.missing, m.base)


def missing_report(text: str, gs: GlyphSet) -> dict[str, int]:
    """Characters in ``text`` with no sample in the set, and how often they occur."""
    c = Counter(ch for ch in parse_text_chars(text) if not gs.has(ch))
    return dict(c.most_common())


def parse_text_chars(text: str) -> str:
    out = []
    for b in parse(text):
        for ln in b.lines:
            out.append(ln.replace(" ", ""))
        if b.kind == "number":
            out.append(b.marker)
    return "".join(out)
