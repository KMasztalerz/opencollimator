"""Simulated camera showing a synthetic star (see ``opencollimator.simulation``)."""
from __future__ import annotations

import threading
import time

import numpy as np

from ...simulation import SkyModel
from .base import Camera, CameraInfo

_shared_sky: SkyModel | None = None
_shared_lock = threading.Lock()


def shared_sky() -> SkyModel:
    """The sky shared by the simulated camera and the simulated mount."""
    global _shared_sky
    with _shared_lock:  # camera and mount threads may ask at the same moment
        if _shared_sky is None:
            _shared_sky = SkyModel()
        return _shared_sky


class SimulatorCamera(Camera):
    driver_name = "Simulator"

    def __init__(self, sky: SkyModel | None = None, fps_limit: float = 30.0):
        super().__init__()
        self.sky = sky or shared_sky()
        self.fps_limit = fps_limit
        self._last = None
        self._connected = False

    def connect(self) -> CameraInfo:
        self._connected = True
        self._last = time.monotonic()
        return self.info

    def disconnect(self) -> None:
        self._connected = False

    @property
    def info(self) -> CameraInfo:
        return CameraInfo(
            name="OpenCollimator star simulator",
            width=self.sky.width, height=self.sky.height, pixel_um=2.9,
            bits=16 if self.format == "RAW16" else 8,
            formats=["RAW8", "RAW16"], binnings=[1, 2, 3, 4],
            gain_range=(0, 500), offset_range=(0, 100), exposure_range_ms=(0.05, 10000.0),
        )

    def grab(self) -> np.ndarray | None:
        if not self._connected:
            return None
        frame_time = max(self.exposure_ms / 1000.0, 1.0 / self.fps_limit)
        now = time.monotonic()
        wait = self._last + frame_time - now
        if wait > 0:
            time.sleep(wait)
        now = time.monotonic()
        self.sky.step(now - self._last)
        self._last = now
        bits = 16 if self.format == "RAW16" else 8
        f = self.sky.render(self.exposure_ms, self.gain, bits=bits, binning=self.binning)
        if self.offset:
            maxv = (1 << bits) - 1
            f = np.clip(f.astype(np.int32) + int(self.offset * maxv / 1000), 0, maxv).astype(f.dtype)
        return f

    def options(self) -> dict:
        s = self.sky
        return {
            "Defocus (px)": (s.defocus_px, "float", (0.0, 300.0)),
            "Seeing (px)": (s.seeing_px, "float", (0.0, 10.0)),
            "Image jitter (px)": (s.jitter_px, "float", (0.0, 10.0)),
            "Obstruction": (s.obstruction, "float", (0.0, 0.6)),
            "Collimation error X": (s.collim_x, "float", (-0.5, 0.5)),
            "Collimation error Y": (s.collim_y, "float", (-0.5, 0.5)),
            "FPS limit": (self.fps_limit, "float", (1.0, 120.0)),
        }

    def set_option(self, name: str, value) -> None:
        s = self.sky
        attr = {
            "Defocus (px)": "defocus_px", "Seeing (px)": "seeing_px", "Image jitter (px)": "jitter_px",
            "Obstruction": "obstruction", "Collimation error X": "collim_x", "Collimation error Y": "collim_y",
        }.get(name)
        if attr:
            with s.lock:
                setattr(s, attr, float(value))
        elif name == "FPS limit":
            self.fps_limit = float(value)
