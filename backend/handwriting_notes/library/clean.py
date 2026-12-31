"""Turn photos and scans of handwriting into clean ink-coverage masks.

The result of cleaning is an "ink darkness" map in [0, 1]: 0 is paper, 1 is the
darkest ink. Paper colour, shadows and uneven light are removed by dividing by
an estimate of the local paper brightness. Soft stroke edges are kept because
the map is continuous, not thresholded.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps

# Bump when cleaning changes so cached results are rebuilt.
CLEAN_VERSION = 3


class ImageLoadError(ValueError):
    """The file is not an image we can read."""


def load_rgba(path_or_bytes) -> np.ndarray:
    """Load an image as an RGBA uint8 array, honouring EXIF rotation."""
    try:
        if isinstance(path_or_bytes, (bytes, bytearray)):
            import io

            im = Image.open(io.BytesIO(path_or_bytes))
        else:
            im = Image.open(path_or_bytes)
        im.load()
    except Exception as exc:  # Pillow raises many different types
        raise ImageLoadError(f"Could not read the image: {exc}") from exc
    im = ImageOps.exif_transpose(im)
    return np.asarray(im.convert("RGBA"))


@dataclass
class Darkness:
    """Ink darkness of a whole image plus statistics used for thresholds."""

    dark: np.ndarray  # float32 HxW in [0, 1]
    ink_level: float  # typical darkness of solid ink
    noise_level: float  # typical darkness of empty paper
    has_alpha: bool

    @property
    def threshold(self) -> float:
        # Halfway between paper noise and solid ink, biased towards paper so
        # thin strokes stay connected; faint show-through from the back of the
        # page sits well below this.
        return self.noise_level + 0.42 * (self.ink_level - self.noise_level)


def ink_darkness(rgba: np.ndarray) -> Darkness:
    """Compute an ink darkness map, removing paper colour and shadows."""
    alpha = rgba[..., 3].astype(np.float32) / 255.0
    has_alpha = bool((alpha < 0.98).mean() > 0.02)
    rgb = rgba[..., :3].astype(np.float32)

    if has_alpha:
        # Transparent PNG: coverage is the alpha, weighted by how dark the ink is.
        lum = rgb.mean(axis=2) / 255.0
        dark = alpha * np.clip(1.15 - lum, 0.35, 1.0)
        dark = dark / max(float(np.percentile(dark[alpha > 0.5], 90)) if (alpha > 0.5).any() else 1.0, 1e-3)
        dark = np.clip(dark, 0, 1).astype(np.float32)
        return Darkness(dark, 1.0, 0.0, True)

    # Blue and black pens are both dark in red and green; yellowish paper is
    # bright there. Ignoring blue gives the best ink/paper contrast.
    gray = 0.5 * rgb[..., 0] + 0.5 * rgb[..., 1]
    h, w = gray.shape
    # Estimate paper brightness: closing removes thin dark strokes, then blur.
    k = max(15, (min(h, w) // 25) | 1)
    paper = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    paper = cv2.GaussianBlur(paper, (0, 0), k / 2)
    paper = np.maximum(paper, gray)  # ink can never be brighter than paper
    dark = 1.0 - gray / np.maximum(paper, 1.0)
    dark = np.clip(dark, 0, 1).astype(np.float32)

    flat = dark.ravel()
    noise = float(np.percentile(flat, 60))
    strong = flat[flat > noise + 0.12]
    ink = float(np.percentile(strong, 75)) if strong.size > 50 else max(noise + 0.3, 0.5)
    return Darkness(dark, max(ink, noise + 0.15), noise, False)


def to_alpha(dark: np.ndarray, noise: float, ink: float) -> np.ndarray:
    """Map darkness to ink coverage with a smooth ramp (keeps soft edges)."""
    lo = noise + 0.12 * (ink - noise)
    hi = noise + 0.85 * (ink - noise)
    t = np.clip((dark - lo) / max(hi - lo, 1e-3), 0, 1)
    a = t * t * (3 - 2 * t)
    return (a * 255).astype(np.uint8)


def crop_and_upscale(
    dk: Darkness,
    box: tuple[int, int, int, int],
    mask: np.ndarray | None,
    scale: float,
    pad: int = 2,
    others: np.ndarray | None = None,
) -> tuple[np.ndarray, tuple[float, float]]:
    """Cut a glyph out of a darkness map and resample it to library resolution.

    ``box`` is (x, y, w, h) in source pixels. ``mask`` (same size as the box)
    limits ink to the glyph's own strokes so neighbours do not leak in.
    Returns the alpha image and the (x, y) source position of its top-left
    corner, so callers can convert source coordinates (like a baseline).
    """
    x, y, w, h = box
    H, W = dk.dark.shape
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    patch = dk.dark[y0:y1, x0:x1].copy()
    if mask is not None:
        m = np.zeros(patch.shape, np.uint8)
        m[y - y0 : y - y0 + h, x - x0 : x - x0 + w] = mask
        # Grow the mask slightly so soft stroke edges are kept.
        m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=2)
        if others is not None:
            o = others[y0:y1, x0:x1]
            o = cv2.dilate((o > 0).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1)
            m[o > 0] = 0
        m = cv2.GaussianBlur(m.astype(np.float32), (0, 0), 0.8)
        patch *= np.clip(m, 0, 1)
    if scale != 1.0:
        nw, nh = max(1, round(patch.shape[1] * scale)), max(1, round(patch.shape[0] * scale))
        interp = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
        patch = cv2.resize(patch, (nw, nh), interpolation=interp)
        if scale > 1.5:
            # Upscaled JPEG strokes are blocky; a light blur matched to the
            # scale restores a smooth pen edge without thinning the line.
            patch = cv2.GaussianBlur(patch, (0, 0), 0.35 * scale)
    alpha = to_alpha(patch, dk.noise_level, dk.ink_level)
    return drop_edge_specks(alpha), (x0, y0)


def drop_edge_specks(alpha: np.ndarray) -> np.ndarray:
    """Remove small fragments touching the crop edge (bits of a neighbour).

    Small parts that do not touch the edge, such as the dot of an i, stay.
    """
    m = (alpha > 40).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 2:
        return alpha
    total = float(st[1:, 4].sum())
    H, W = m.shape
    out = alpha.copy()
    for i in range(1, n):
        x, y, w, h, area = st[i]
        edge = x <= 1 or y <= 1 or x + w >= W - 1 or y + h >= H - 1
        if (edge and area < 0.06 * total) or area < 0.004 * total:
            out[lab == i] = 0
    # Faint halos (JPEG ringing, show-through) never reach full ink strength.
    m2 = (out > 6).astype(np.uint8)
    n2, lab2 = cv2.connectedComponents(m2, connectivity=8)
    if n2 > 2:
        peak = np.zeros(n2, np.float32)
        np.maximum.at(peak, lab2.ravel(), out.ravel().astype(np.float32))
        for i in range(1, n2):
            if peak[i] < 120:
                out[lab2 == i] = 0
    return out


def trim(alpha: np.ndarray, level: int = 8) -> tuple[np.ndarray, int, int]:
    """Remove empty margins. Returns the trimmed image and the cut offsets."""
    ys, xs = np.nonzero(alpha > level)
    if ys.size == 0:
        return alpha[:1, :1] * 0, 0, 0
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    return alpha[y0:y1, x0:x1].copy(), int(x0), int(y0)
