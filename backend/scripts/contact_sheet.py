"""Draw every extracted glyph with its baseline (red) for visual checking."""

import sys

import cv2
import numpy as np

from handwriting_notes.library.clean import load_rgba
from handwriting_notes.library.extract import glyphs_from_sheet, set_metrics
from handwriting_notes.library.sheet import split_sheet

src, out = sys.argv[1], sys.argv[2]
res = split_sheet(load_rgba(src))
gl, scale, measured = glyphs_from_sheet(res)
print("scale", round(scale, 2), "measured", measured, "glyphs", len(gl))
m = set_metrics([(g.char, g.alpha, g.baseline) for g in gl if g.char])
print("metrics", m.as_dict())
cell = 150
cols = 16
rows = (len(gl) + cols - 1) // cols
sheet = np.full((rows * cell, cols * cell), 255, np.uint8)
for i, g in enumerate(gl):
    r, c = divmod(i, cols)
    a = g.alpha
    by_ = cell * 0.62
    f = min(
        1.0,
        (cell - 10) / a.shape[1],
        (by_ - 16) / max(g.baseline, 1),
        (cell - by_ - 2) / max(a.shape[0] - g.baseline, 1),
    )
    a2 = cv2.resize(a, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else a
    by = int(cell * 0.62)
    top = int(by - g.baseline * f)
    x0 = c * cell + 5
    y0 = r * cell + top
    ys, ye = max(y0, r * cell), min(y0 + a2.shape[0], (r + 1) * cell)
    if ye > ys:
        sub = a2[ys - y0 : ye - y0, : cell - 10]
        reg = sheet[ys:ye, x0 : x0 + sub.shape[1]]
        np.minimum(reg, 255 - sub, out=reg)
    sheet[r * cell + by, c * cell : (c + 1) * cell - 2] = 120
    cv2.putText(sheet, g.char or "?", (c * cell + 3, r * cell + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, 0, 1)
cv2.imwrite(out, sheet)
