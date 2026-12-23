"""Live stacking of star crops, registered on the star centroid."""
from __future__ import annotations

import cv2
import numpy as np


class LiveStack:
    """Running average of the last ``window`` star-centred crops.

    Each new crop is shifted with sub-pixel accuracy so its centroid sits in
    the middle. The oldest crop drops out as a new one comes in, so the stack
    follows collimation changes with a delay of ``window`` frames and nothing
    older lingers (a true moving average, not an exponential one).
    """

    MAX_BYTES = 256 * 1024 * 1024  # memory cap for the frame buffer

    def __init__(self, size: int = 128, window: int = 50):
        self.size = size
        self.window = max(1, int(window))
        self.reset()

    def reset(self) -> None:
        self._sum: np.ndarray | None = None
        self._buf: list[np.ndarray] = []
        self.count = 0

    @property
    def max_window(self) -> int:
        return max(1, int(self.MAX_BYTES // (self.size * self.size * 4)))

    def set_window(self, n: int) -> None:
        self.window = max(1, int(n))
        self._trim()

    def _trim(self) -> None:
        limit = min(self.window, self.max_window)
        while len(self._buf) > limit:
            self._sum -= self._buf.pop(0)
        self.count = len(self._buf)

    def add(self, frame: np.ndarray, cx: float, cy: float, background: float = 0.0) -> None:
        half = self.size / 2.0
        m = np.float32([[1, 0, half - cx], [0, 1, half - cy]])
        img = np.asarray(frame, dtype=np.float32) - background
        reg = cv2.warpAffine(img, m, (self.size, self.size), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        if self._sum is None or self._sum.shape != reg.shape:
            self.reset()
            self._sum = np.zeros_like(reg, dtype=np.float64)
        self._buf.append(reg)
        self._sum += reg
        self._trim()
        if len(self._buf) == 1:  # stop slow floating point drift of the running sum
            self._sum = self._buf[0].astype(np.float64)

    def resize(self, size: int) -> None:
        if size != self.size:
            self.size = size
            self.reset()

    def recent(self, n: int) -> np.ndarray | None:
        """Mean of the last ``n`` crops (same size and registration as ``image``)."""
        part = self._buf[-max(1, int(n)):]
        return np.mean(part, axis=0, dtype=np.float32) if part else None

    @property
    def image(self) -> np.ndarray | None:
        if self._sum is None or self.count == 0:
            return None
        return (self._sum / self.count).astype(np.float32)
