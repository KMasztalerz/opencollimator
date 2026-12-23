"""Common camera interface.

Every camera driver delivers frames as 2-D numpy arrays (uint8 or uint16).
Drivers are used from a capture thread, so ``grab`` may block for up to one
exposure, and every other method must be quick.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field

import numpy as np


class CameraError(RuntimeError):
    pass


@dataclass
class CameraInfo:
    name: str
    width: int
    height: int
    pixel_um: float = 0.0  # 0 = unknown
    bits: int = 8
    is_color: bool = False
    formats: list[str] = field(default_factory=lambda: ["RAW8"])
    binnings: list[int] = field(default_factory=lambda: [1])
    gain_range: tuple[int, int] = (0, 0)  # (0, 0) = no gain control
    offset_range: tuple[int, int] = (0, 0)  # (0, 0) = no offset (black level) control
    exposure_range_ms: tuple[float, float] = (0.01, 60_000.0)

    @property
    def max_adu(self) -> float:
        return float((1 << self.bits) - 1)


class Camera(abc.ABC):
    #: name shown in the camera list
    driver_name = "camera"
    #: True for sources like files where exposure and gain are fixed
    fixed_exposure = False
    #: last automatic change the driver made (e.g. slower USB after dropped frames), for the log
    note = ""

    def __init__(self) -> None:
        self.exposure_ms = 10.0
        self.gain = 100
        self.offset = 0
        self.binning = 1
        self.format = "RAW8"
        self.roi: tuple[int, int, int, int] | None = None  # x, y, w, h

    @abc.abstractmethod
    def connect(self) -> CameraInfo: ...

    @abc.abstractmethod
    def disconnect(self) -> None: ...

    @abc.abstractmethod
    def grab(self) -> np.ndarray | None:
        """Return the next frame, or None when no frame is available (end of file, timeout)."""

    def start(self) -> None:
        """Start continuous capture (video mode) if the camera supports it."""

    def stop(self) -> None:
        """Stop continuous capture."""

    def set_exposure(self, ms: float) -> None:
        self.exposure_ms = ms

    def set_gain(self, gain: int) -> None:
        self.gain = gain

    def set_offset(self, offset: int) -> None:
        """Black level / offset added by the camera, in its own units."""
        self.offset = offset

    def set_binning(self, b: int) -> None:
        self.binning = b

    def set_format(self, fmt: str) -> None:
        self.format = fmt

    def set_roi(self, roi: tuple[int, int, int, int] | None) -> None:
        self.roi = roi

    def options(self) -> dict:
        """Driver specific settings shown in the Options dialog: name -> (value, kind, choices)."""
        return {}

    def set_option(self, name: str, value) -> None:
        pass

    @property
    @abc.abstractmethod
    def info(self) -> CameraInfo: ...
