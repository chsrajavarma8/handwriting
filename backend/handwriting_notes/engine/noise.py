"""Seeded randomness and smooth 1-D noise.

Real handwriting drifts: the baseline wanders, slant and size change slowly
across a line. Independent random jitter per letter looks fake, so every
varying quantity is sampled from smooth noise along the line instead.
"""

from __future__ import annotations

import hashlib

import numpy as np


def derive_seed(*parts: object) -> int:
    """A stable 64-bit seed from any parts (same parts -> same seed, on every run)."""
    h = hashlib.blake2b(repr(parts).encode("utf-8"), digest_size=8)
    return int.from_bytes(h.digest(), "little")


def rng_for(*parts: object) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(derive_seed(*parts)))


class SmoothNoise:
    """Sum of octaves of cosine-interpolated value noise, range about [-1, 1].

    ``wavelength`` is the distance between random control points of the
    lowest octave, in the same units as the positions you sample with.
    """

    def __init__(self, rng: np.random.Generator, wavelength: float, octaves: int = 2, length: float = 4000.0):
        self.wl = max(wavelength, 1e-6)
        self.octaves = octaves
        n = int(length / self.wl) + 4
        self.tables = [rng.uniform(-1, 1, n * (2**o) + 4) for o in range(octaves)]
        self.norm = sum(0.5**o for o in range(octaves))

    def __call__(self, x: float | np.ndarray) -> np.ndarray | float:
        x = np.asarray(x, dtype=np.float64)
        total = np.zeros_like(x)
        for o, tab in enumerate(self.tables):
            t = np.clip(x / (self.wl / 2**o), 0, len(tab) - 2.0001)
            i = np.floor(t).astype(int)
            f = t - i
            f = (1 - np.cos(f * np.pi)) / 2
            total += (tab[i] * (1 - f) + tab[i + 1] * f) * 0.5**o
        out = total / self.norm
        return float(out) if out.ndim == 0 else out
