"""Replay of recorded videos (SER, AVI, MP4...) as if they were a camera."""
from __future__ import annotations

import struct
import time
from pathlib import Path

import cv2
import numpy as np

from .base import Camera, CameraError, CameraInfo
from .avi import AviReader, UnsupportedAvi
from .ser import SerReader


class VideoFileCamera(Camera):
    driver_name = "Video file"
    fixed_exposure = True

    def __init__(self, path: str | Path, loop: bool = False, fps: float | None = None):
        super().__init__()
        self.path = Path(path)
        self.loop = loop
        self.fps = fps
        self.index = 0
        self._ser: SerReader | None = None
        self._avi: AviReader | None = None
        self._cap = None
        self._info: CameraInfo | None = None
        self._last = 0.0
        self.finished = False

    def connect(self) -> CameraInfo:
        if not self.path.exists():
            raise CameraError(f"File not found: {self.path}")
        if self.path.suffix.lower() == ".ser":
            self._ser = SerReader(self.path)
            bits = self._ser.depth
            w, h, n = self._ser.width, self._ser.height, len(self._ser)
            self.fps = self.fps or 25.0
        elif self.path.suffix.lower() == ".avi" and self._open_avi():
            # uncompressed AVI (what capture programs write): read it ourselves, bit for bit,
            # because OpenCV's FFmpeg crashes the process on some of these files
            bits = 8
            w, h, n = self._avi.width, self._avi.height, len(self._avi)
            self.fps = self.fps or self._avi.fps or 25.0
        else:
            self._cap = cv2.VideoCapture(str(self.path))
            if not self._cap.isOpened():
                raise CameraError(f"Cannot open video: {self.path}")
            w = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            n = int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT))
            self.fps = self.fps or (self._cap.get(cv2.CAP_PROP_FPS) or 25.0)
            bits = 8
        self.frame_count = n
        self._info = CameraInfo(name=self.path.name, width=w, height=h, bits=bits)
        self.index = 0
        self.finished = False
        return self._info

    def _open_avi(self) -> bool:
        try:
            self._avi = AviReader(self.path)
        except (UnsupportedAvi, OSError, struct.error, ValueError):
            self._avi = None
        return self._avi is not None

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        return self._info

    def disconnect(self) -> None:
        if self._ser:
            self._ser.close()
        if self._avi:
            self._avi.close()
        if self._cap is not None:
            self._cap.release()
        self._ser = self._avi = self._cap = None

    def _read(self) -> np.ndarray | None:
        if self._ser is not None:
            if self.index >= len(self._ser):
                return None
            return self._ser.frame(self.index)
        if self._avi is not None:
            if self.index >= len(self._avi):
                return None
            f = self._avi.frame(self.index)
            return cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) if f.ndim == 3 else f
        ok, f = self._cap.read()
        if not ok:
            return None
        return cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f

    def _rewind(self) -> None:
        self.index = 0
        if self._cap is not None:
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

    def grab(self) -> np.ndarray | None:
        wait = self._last + 1.0 / max(self.fps or 25.0, 1) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        f = self._read()
        if f is None and self.loop and self.index > 0:
            self._rewind()
            f = self._read()
        if f is None:
            self.finished = True
            return None
        self.index += 1
        return f
