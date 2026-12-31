"""Render settings, presets and page geometry."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

import numpy as np

DPI = 300
MM = DPI / 25.4  # pixels per millimetre
A4_MM = (210.0, 297.0)

PAPERS = ("plain", "ruled", "ruled_blue", "margin", "grid")
INKS = {"blue": (28, 46, 130), "black": (32, 32, 38)}


@dataclass
class RenderSettings:
    # Handwriting size: lower-case x-height in millimetres.
    size_mm: float = 2.7
    letter_spacing: float = 1.0  # multiplier of the natural gap between letters
    word_spacing: float = 1.0  # multiplier of the natural gap between words
    line_spacing_mm: float = 8.5  # distance between lines (and ruled lines)
    paragraph_spacing: int = 1  # empty lines between paragraphs
    rotation: float = 1.0  # how much letters turn, degrees (amplitude)
    baseline_variation: float = 1.0  # how much the writing wanders off the line (0-2)
    randomness: float = 1.0  # overall natural variation (0 = very regular, 2 = messy)
    slant: float = 0.0  # extra slant in degrees, positive leans right
    indent_mm: float = 0.0  # first-line indent of paragraphs
    margin_top_mm: float = 20.0
    margin_bottom_mm: float = 18.0
    margin_left_mm: float = 25.0
    margin_right_mm: float = 15.0
    align: str = "left"  # left | center | right | justify
    paper: str = "ruled"
    orientation: str = "portrait"  # portrait | landscape
    ink: str = "blue"  # blue | black | #rrggbb
    ink_variation: float = 1.0  # pen pressure changes (0-2)
    heading_scale: float = 1.4
    subheading_scale: float = 1.18
    underline_headings: bool = True
    page_numbers: bool = False
    missing: str = "gap"  # gap | replace
    replacements: dict[str, str] = field(default_factory=dict)
    preset: str = "natural"
    seed: int = 1
    page_seeds: dict[str, int] = field(default_factory=dict)  # page index (str) -> override seed

    @classmethod
    def from_dict(cls, d: dict | None) -> RenderSettings:
        d = dict(d or {})
        names = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in d.items() if k in names})
        s.validate()
        return s

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        def clamp(name, lo, hi):
            setattr(self, name, float(min(hi, max(lo, float(getattr(self, name))))))

        clamp("size_mm", 1.2, 8.0)
        clamp("letter_spacing", 0.3, 3.0)
        clamp("word_spacing", 0.3, 4.0)
        clamp("line_spacing_mm", 4.0, 25.0)
        clamp("rotation", 0.0, 6.0)
        clamp("baseline_variation", 0.0, 3.0)
        clamp("randomness", 0.0, 2.5)
        clamp("slant", -20.0, 20.0)
        clamp("indent_mm", 0.0, 50.0)
        clamp("ink_variation", 0.0, 2.0)
        clamp("heading_scale", 1.0, 2.5)
        clamp("subheading_scale", 1.0, 2.0)
        for m in ("margin_top_mm", "margin_bottom_mm", "margin_left_mm", "margin_right_mm"):
            clamp(m, 5.0, 60.0)
        self.paragraph_spacing = int(min(4, max(0, int(self.paragraph_spacing))))
        if self.align not in ("left", "center", "right", "justify"):
            self.align = "left"
        if self.paper not in PAPERS:
            self.paper = "ruled"
        if self.orientation not in ("portrait", "landscape"):
            self.orientation = "portrait"
        if self.missing not in ("gap", "replace"):
            self.missing = "gap"
        self.seed = int(self.seed) & 0x7FFFFFFF
        self.page_seeds = {str(k): int(v) for k, v in (self.page_seeds or {}).items()}
        self.replacements = {str(k): str(v) for k, v in (self.replacements or {}).items() if k and v}
        # Handwriting must fit between the lines.
        if self.size_mm * 2.6 > self.line_spacing_mm:
            self.size_mm = self.line_spacing_mm / 2.6

    def ink_rgb(self) -> tuple[int, int, int]:
        if self.ink in INKS:
            return INKS[self.ink]
        s = self.ink.lstrip("#")
        if len(s) == 6:
            try:
                return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
            except ValueError:
                pass
        return INKS["blue"]


# Presets change how the writing varies, not its size or the page.
PRESETS: dict[str, dict] = {
    "neat": {
        "randomness": 0.55,
        "rotation": 0.6,
        "baseline_variation": 0.5,
        "letter_spacing": 1.05,
        "word_spacing": 1.0,
        "slant": 0.0,
        "ink_variation": 0.7,
    },
    "natural": {
        "randomness": 1.0,
        "rotation": 1.0,
        "baseline_variation": 1.0,
        "letter_spacing": 1.0,
        "word_spacing": 1.0,
        "slant": 0.0,
        "ink_variation": 1.0,
    },
    "fast": {
        "randomness": 1.6,
        "rotation": 1.8,
        "baseline_variation": 1.7,
        "letter_spacing": 0.85,
        "word_spacing": 0.9,
        "slant": 5.0,
        "ink_variation": 1.4,
    },
}


def apply_preset(s: RenderSettings, name: str) -> RenderSettings:
    d = s.to_dict()
    d.update(PRESETS.get(name, PRESETS["natural"]))
    d["preset"] = name if name in PRESETS else "natural"
    return RenderSettings.from_dict(d)


@dataclass
class Geometry:
    """Page size and writing area in pixels at 300 DPI."""

    width: int
    height: int
    left: float
    right: float
    top: float
    bottom: float
    line_px: float
    first_baseline: float
    rows: int  # writing lines per page

    @property
    def text_width(self) -> float:
        return self.right - self.left


def geometry(s: RenderSettings, ascent_px: float, descent_px: float) -> Geometry:
    w_mm, h_mm = A4_MM if s.orientation == "portrait" else A4_MM[::-1]
    W, H = round(w_mm * MM), round(h_mm * MM)
    left = s.margin_left_mm * MM
    right = W - s.margin_right_mm * MM
    top = s.margin_top_mm * MM
    bottom = H - s.margin_bottom_mm * MM
    line = s.line_spacing_mm * MM
    if s.paper == "grid":  # sit on grid lines: a whole number of 5 mm squares
        line = max(1, round(s.line_spacing_mm / 5.0)) * 5.0 * MM
    # First line: low enough that the tallest letters stay below the top margin,
    # and on the ruled-line grid.
    first = top + max(line, ascent_px)
    if s.paper == "grid":
        step = 5.0 * MM
        first = np.ceil(first / step) * step
    rows = int((bottom - descent_px - first) // line) + 1
    return Geometry(W, H, left, right, top, bottom, line, first, max(1, rows))
