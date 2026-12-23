"""UVC / DirectShow / V4L2 cameras through OpenCV (webcams, many planetary cameras)."""
from __future__ import annotations

import sys

import cv2
import numpy as np

from .base import Camera, CameraError, CameraInfo


def _open(index: int):
    # AVFoundation explicitly on macOS (the default probing can pick a backend that misbehaves)
    return cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION) if sys.platform == "darwin" else cv2.VideoCapture(index)


def probe(max_index: int = 4) -> list[int]:
    out = []
    for i in range(max_index):
        cap = _open(i)
        if cap.isOpened():
            out.append(i)
        cap.release()
    return out


class WebcamCamera(Camera):
    driver_name = "Webcam / UVC"

    def __init__(self, index: int = 0):
        super().__init__()
        self.index = index
        self.cap = None
        self._info: CameraInfo | None = None

    def connect(self) -> CameraInfo:
        self.cap = _open(self.index)
        if not self.cap.isOpened():
            raise CameraError(f"Cannot open video device {self.index}")
        w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self._info = CameraInfo(name=f"Video device {self.index}", width=w, height=h, gain_range=(0, 255))
        return self._info

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        return self._info

    def set_exposure(self, ms: float) -> None:
        super().set_exposure(ms)
        if self.cap is not None:
            self.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)  # manual on V4L2
            self.cap.set(cv2.CAP_PROP_EXPOSURE, ms)

    def set_gain(self, gain: int) -> None:
        super().set_gain(gain)
        if self.cap is not None:
            self.cap.set(cv2.CAP_PROP_GAIN, gain)

    def grab(self) -> np.ndarray | None:
        if self.cap is None:
            return None
        ok, f = self.cap.read()
        if not ok:
            return None
        return cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f

    def disconnect(self) -> None:
        if self.cap is not None:
            self.cap.release()
            self.cap = None
