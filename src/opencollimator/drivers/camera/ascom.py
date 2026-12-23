"""ASCOM camera through COM (Windows only, needs pywin32 and the ASCOM Platform)."""
from __future__ import annotations

import sys
import time

import numpy as np

from .base import Camera, CameraError, CameraInfo


def choose(device_type: str = "Camera", current: str = "") -> str | None:
    """Show the ASCOM Chooser and return the selected ProgID."""
    if sys.platform != "win32":
        raise CameraError("ASCOM COM drivers need Windows. Use ASCOM Alpaca on other systems.")
    import win32com.client  # type: ignore

    ch = win32com.client.Dispatch("ASCOM.Utilities.Chooser")
    ch.DeviceType = device_type
    return ch.Choose(current) or None


class AscomCamera(Camera):
    driver_name = "ASCOM"

    def __init__(self, prog_id: str):
        super().__init__()
        self.prog_id = prog_id
        self.cam = None
        self._info: CameraInfo | None = None

    def connect(self) -> CameraInfo:
        if sys.platform != "win32":
            raise CameraError("ASCOM COM drivers need Windows. Use ASCOM Alpaca on other systems.")
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        pythoncom.CoInitialize()
        self.cam = win32com.client.Dispatch(self.prog_id)
        self.cam.Connected = True
        c = self.cam
        try:
            bits = max(8, int(np.ceil(np.log2(int(c.MaxADU) + 1))))
        except Exception:  # noqa: BLE001
            bits = 16
        try:
            gains = (int(c.GainMin), int(c.GainMax))
        except Exception:  # noqa: BLE001
            gains = (0, 0)
        try:
            offsets = (int(c.OffsetMin), int(c.OffsetMax))
        except Exception:  # noqa: BLE001 - offset is optional (ICameraV3)
            offsets = (0, 0)
        self._info = CameraInfo(name=str(c.Name), width=int(c.CameraXSize), height=int(c.CameraYSize),
                                pixel_um=float(c.PixelSizeX), bits=bits, formats=[f"RAW{bits}"],
                                binnings=list(range(1, int(c.MaxBinX) + 1)), gain_range=gains,
                                offset_range=offsets)
        return self._info

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        return self._info

    def disconnect(self) -> None:
        if self.cam is not None:
            try:
                self.cam.Connected = False
            except Exception:  # noqa: BLE001
                pass
            self.cam = None

    def grab(self) -> np.ndarray | None:
        c, i = self.cam, self.info
        if c is None:
            return None
        # COM calls must happen on the thread that created the object; the
        # capture worker connects and grabs on the same thread.
        c.BinX = c.BinY = self.binning
        x, y, w, h = self.roi or (0, 0, i.width, i.height)
        c.StartX, c.StartY = x // self.binning, y // self.binning
        c.NumX, c.NumY = w // self.binning, h // self.binning
        if i.gain_range != (0, 0):
            c.Gain = int(self.gain)
        if i.offset_range != (0, 0):
            c.Offset = int(self.offset)
        c.StartExposure(self.exposure_ms / 1000.0, True)
        deadline = time.monotonic() + self.exposure_ms / 1000.0 + 30
        while not c.ImageReady:
            if time.monotonic() > deadline:
                raise CameraError("Exposure timed out")
            time.sleep(0.005)
        a = np.asarray(c.ImageArray).T  # ASCOM arrays are [x][y]
        return a.astype(np.uint16 if i.bits > 8 else np.uint8, copy=False)

    def stop(self) -> None:
        if self.cam is not None:
            try:
                self.cam.AbortExposure()
            except Exception:  # noqa: BLE001
                pass
