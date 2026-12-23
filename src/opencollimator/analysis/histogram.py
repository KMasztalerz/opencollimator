"""Histogram statistics and display stretching."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class HistogramStats:
    counts: np.ndarray  # 256 bins over 0..max_adu
    max_adu: float
    median: float
    p999: float
    maximum: float
    saturated_pct: float


def histogram(img: np.ndarray, max_adu: float, bins: int = 256) -> HistogramStats:
    a = np.asarray(img)
    step = max(1, int(np.sqrt(a.size / 300_000)))
    s = a[::step, ::step].ravel()
    counts, edges = np.histogram(s, bins=bins, range=(0, max_adu))
    cum = np.cumsum(counts)
    total = max(int(cum[-1]), 1)
    width = edges[1] - edges[0]
    med = float(edges[np.searchsorted(cum, 0.5 * total)])
    p999 = float(edges[min(bins - 1, np.searchsorted(cum, 0.999 * total))] + width)
    mx = float(a.max())  # full frame so a single saturated pixel is never missed
    sat = float((s >= max_adu * 0.999).mean() * 100.0)
    return HistogramStats(counts, max_adu, med, min(p999, max_adu), mx, sat)


def auto_levels(stats: HistogramStats) -> tuple[float, float]:
    """Pick black and white points: black just above the sky, white at the brightest core."""
    black = stats.median
    white = max(stats.maximum, black + 1)
    return black, white


def stretch(img: np.ndarray, black: float, white: float, mode: str = "linear") -> np.ndarray:
    """Map to 8-bit for display. mode: linear | asinh."""
    a = (np.asarray(img, dtype=np.float32) - black) / max(white - black, 1e-6)
    a = np.clip(a, 0, 1)
    if mode == "asinh":
        beta = 10.0
        a = np.arcsinh(a * beta) / np.arcsinh(beta)
    return (a * 255.0 + 0.5).astype(np.uint8)
