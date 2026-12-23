"""Smoothing of noisy measurements (seeing, wind, mount vibration).

The filter is an exponential moving average with a half-life in seconds
(the Response setting): after one half-life a step change is half absorbed. It is
time based, so it behaves the same at 5 fps and 100 fps.
"""
from __future__ import annotations

import math
from collections import deque


class HalfLifeFilter:
    def __init__(self, half_life_s: float = 2.0, history_s: float = 10.0):
        self.half_life_s = half_life_s
        self.history_s = history_s
        self.reset()

    def reset(self) -> None:
        self.value: float | None = None
        self._t: float | None = None
        self._hist: deque[tuple[float, float]] = deque()

    def update(self, x: float, t: float) -> float:
        if x is None or not math.isfinite(x):
            return self.value if self.value is not None else float("nan")
        if self.value is None or self._t is None or self.half_life_s <= 0:
            self.value = x
        else:
            dt = max(0.0, t - self._t)
            alpha = 1.0 - 0.5 ** (dt / self.half_life_s)
            self.value += alpha * (x - self.value)
        self._t = t
        self._hist.append((t, x))
        while self._hist and t - self._hist[0][0] > self.history_s:
            self._hist.popleft()
        return self.value

    floor = 0.0  # values below this are treated as this when dividing (avoids huge % near zero)

    @property
    def stability_pct(self) -> float | None:
        """Scatter of raw values over the history window, as % of their mean.

        Low numbers mean steady seeing and a steady mount; above ~20% the
        readings are dominated by turbulence and adjustments should wait.
        """
        if len(self._hist) < 5:
            return None
        vals = [v for _, v in self._hist]
        m = sum(vals) / len(vals)
        denom = max(abs(m), self.floor)
        if denom < 1e-9:
            return None
        sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1))
        return 100.0 * sd / denom


class VectorFilter:
    """Two half-life filters for an (x, y) quantity."""

    def __init__(self, half_life_s: float = 2.0):
        self.fx = HalfLifeFilter(half_life_s)
        self.fy = HalfLifeFilter(half_life_s)

    def set_half_life(self, s: float) -> None:
        self.fx.half_life_s = self.fy.half_life_s = s

    def reset(self) -> None:
        self.fx.reset()
        self.fy.reset()

    def update(self, x: float, y: float, t: float) -> tuple[float, float]:
        return self.fx.update(x, t), self.fy.update(y, t)
