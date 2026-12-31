"""Synthetic written pages for the learning tests (no real handwriting).

Text is drawn with OpenCV's Hershey font. Every character's true column range
is recorded, so a test can check each label the learner assigns.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

FONT = cv2.FONT_HERSHEY_SIMPLEX


@dataclass
class TrueChar:
    char: str
    line: int
    x0: int
    x1: int
    y0: int
    y1: int


def page(
    lines: list[str],
    *,
    scale: float = 1.5,
    thick: int = 3,
    letter_gap: int = 3,
    word_gap: int = 30,
    joined: bool = False,
    size: tuple[int, int] = (1400, 1100),
    ink: tuple[int, int, int] = (30, 40, 120),
) -> tuple[np.ndarray, list[TrueChar]]:
    """An RGBA page of the given lines and the true position of every character.

    ``joined`` links neighbouring letters of a word with a thin stroke at the
    writing line, as in joined-up handwriting.
    """
    w, h = size
    img = np.full((h, w, 3), 246, np.uint8)
    truth: list[TrueChar] = []
    y = 110
    for li, text in enumerate(lines):
        x = 70
        for word in text.split(" "):
            prev_end = None
            for ch in word:
                (cw, chh), base = cv2.getTextSize(ch, FONT, scale, thick)
                cv2.putText(img, ch, (x, y), FONT, scale, ink, thick, cv2.LINE_AA)
                m = (img.min(axis=2) < 200)[:, x - 2 : x + cw + 4]
                ys, xs = np.nonzero(m[y - 70 : y + 40])
                x0 = x - 2 + int(xs.min()) if xs.size else x
                x1 = x - 2 + int(xs.max()) + 1 if xs.size else x + cw
                y0 = y - 70 + int(ys.min()) if ys.size else y - chh
                y1 = y - 70 + int(ys.max()) + 1 if ys.size else y
                if joined and prev_end is not None and ch.isalpha():
                    cv2.line(img, (prev_end - 1, y - 2), (x0 + 1, y - 2), ink, 1, cv2.LINE_AA)
                truth.append(TrueChar(ch, li, x0, x1, y0, y1))
                prev_end = x1 if ch.isalpha() else None
                x = x1 + letter_gap
            x += word_gap
        y += 95
    rgba = np.dstack([img, np.full((h, w), 255, np.uint8)])
    return rgba, truth


def score(placed, truth: list[TrueChar]) -> tuple[int, int]:
    """(correct, wrong) among accepted placements, by best column overlap on the same line."""
    good = bad = 0
    for line, p in placed:
        if not p.accepted:
            continue
        rows = np.nonzero(p.mask.any(axis=1))[0]
        py0, py1 = line.y0 + int(rows[0]), line.y0 + int(rows[-1]) + 1
        best, best_o = None, 0
        for t in truth:
            if min(py1, t.y1) - max(py0, t.y0) <= 0:
                continue
            o = min(p.x1, t.x1) - max(p.x0, t.x0)
            if o > best_o:
                best, best_o = t, o
        if best is not None and best.char == p.char:
            good += 1
        else:
            bad += 1
    return good, bad
