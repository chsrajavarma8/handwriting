"""Synthetic "handwriting" made of simple drawn shapes, for tests.

No real handwriting is ever used in tests. Each character gets a distinct
shape built from strokes (ellipses and lines) with the right size class:
x-height letters are small, capitals and ascenders are tall, and g j p q y
hang below the line.
"""

from __future__ import annotations

import cv2
import numpy as np

from handwriting_notes.library.names import ASCENDER_CHARS, CAPITALS, DESCENDER_CHARS, DIGITS

INK = (40, 50, 150)  # blue ballpoint (RGB)


def char_shape(ch: str, xh: int, rng: np.random.Generator) -> tuple[np.ndarray, int]:
    """Return (coverage uint8, baseline y) for one shape-glyph."""
    code = ord(ch)
    tall = ch in CAPITALS or ch in DIGITS or ch in ASCENDER_CHARS
    desc = ch in DESCENDER_CHARS
    top = int(xh * (1.5 if tall else 1.0))
    below = int(xh * 0.5) if desc else 0
    w = int(xh * (0.7 + 0.25 * ((code * 7) % 4) / 3))
    pad = 6
    H, W = top + below + 2 * pad, w + 2 * pad
    img = np.zeros((H, W), np.uint8)
    base = pad + top
    t = max(2, xh // 9)
    j = lambda v: int(v + rng.normal(0, 0.6))  # noqa: E731
    kind = code % 5
    if kind == 0:
        cv2.ellipse(img, (W // 2, base - xh // 2), (w // 2, xh // 2), 0, 0, 360, 255, t, cv2.LINE_AA)
    elif kind == 1:
        cv2.line(img, (j(pad), j(base - top)), (j(pad + w), j(base)), 255, t, cv2.LINE_AA)
        cv2.line(img, (j(pad), j(base)), (j(pad + w), j(base - top)), 255, t, cv2.LINE_AA)
    elif kind == 2:
        cv2.line(img, (j(pad + w // 2), j(base - top)), (j(pad + w // 2), j(base)), 255, t, cv2.LINE_AA)
        cv2.ellipse(img, (W // 2, base - xh // 2), (w // 2, xh // 2), 0, 90, 360, 255, t, cv2.LINE_AA)
    elif kind == 3:
        pts = np.array([[pad, base], [pad + w // 2, base - top], [pad + w, base]], np.int32)
        cv2.polylines(img, [pts], False, 255, t, cv2.LINE_AA)
    else:
        cv2.rectangle(img, (pad, base - top), (pad + w, base), 255, t, cv2.LINE_AA)
    if desc:
        cv2.line(img, (pad + w, base - xh // 2), (pad + w - 3, base + below), 255, t, cv2.LINE_AA)
    # A dot above every 4th character, like an i.
    if code % 4 == 1:
        cv2.circle(img, (W // 2, max(3, base - top - 4)), max(2, t), 255, -1, cv2.LINE_AA)
        img = np.vstack([np.zeros((0, W), np.uint8), img])
    return img, base


def paper(h: int, w: int, rng: np.random.Generator, shadow: bool = True) -> np.ndarray:
    base = np.full((h, w, 3), (236, 232, 222), np.float32)
    if shadow:
        g = np.linspace(1.0, 0.78, w, dtype=np.float32)[None, :, None]
        base *= g
    base += rng.normal(0, 2.0, base.shape).astype(np.float32)
    return base


def ink_onto(page: np.ndarray, cov: np.ndarray, x: int, y: int) -> None:
    a = cov.astype(np.float32)[..., None] / 255.0
    h, w = cov.shape
    reg = page[y : y + h, x : x + w]
    reg[:] = reg * (1 - a) + np.array(INK, np.float32) * a


def make_sheet(order: str, samples: int = 4, xh: int = 18, per_row: int = 5, seed: int = 1) -> np.ndarray:
    """A sample sheet: rows of groups like 'aaaa  bbbb  cccc', as RGBA."""
    rng = np.random.default_rng(seed)
    rows = [order[i : i + per_row] for i in range(0, len(order), per_row)]
    row_h = int(xh * 3.6)
    W = int(per_row * (samples * xh * 1.4 + xh * 3)) + 80
    H = len(rows) * row_h + 80
    page = paper(H, W, rng)
    for r, chars in enumerate(rows):
        base_y = 40 + int(r * row_h + xh * 2.0)
        x = 40
        for ch in chars:
            for _ in range(samples):
                cov, base = char_shape(ch, xh, rng)
                ink_onto(page, cov, x, base_y - base)
                x += cov.shape[1] + int(xh * 0.25)
            x += int(xh * 2.4)
    rgb = np.clip(page, 0, 255).astype(np.uint8)
    return np.dstack([rgb, np.full(rgb.shape[:2], 255, np.uint8)])


def make_single(ch: str, xh: int = 40, transparent: bool = False, seed: int = 2) -> np.ndarray:
    rng = np.random.default_rng(seed + ord(ch))
    cov, _ = char_shape(ch, xh, rng)
    cov = np.pad(cov, 10)
    if transparent:
        rgb = np.zeros(cov.shape + (3,), np.uint8)
        rgb[:] = INK
        return np.dstack([rgb, cov])
    page = paper(*cov.shape, rng, shadow=False)
    ink_onto(page, cov, 0, 0)
    rgb = np.clip(page, 0, 255).astype(np.uint8)
    return np.dstack([rgb, np.full(rgb.shape[:2], 255, np.uint8)])


def save_png(arr: np.ndarray, path) -> None:
    from PIL import Image

    Image.fromarray(arr, "RGBA").save(path)
