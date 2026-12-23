"""ASCOM Alpaca camera (any platform)."""
from __future__ import annotations

import time

import numpy as np

from ..alpaca import AlpacaDevice
from .base import Camera, CameraError, CameraInfo


class AlpacaCamera(Camera):
    driver_name = "ASCOM Alpaca"

    def __init__(self, address: str, number: int = 0):
        super().__init__()
        self.dev = AlpacaDevice(address, "camera", number)
        self._info: CameraInfo | None = None

    def connect(self) -> CameraInfo:
        d = self.dev
        d.put("connected", Connected=True)
        w, h = int(d.get("cameraxsize")), int(d.get("cameraysize"))
        try:
            px = float(d.get("pixelsizex"))
        except Exception:  # noqa: BLE001
            px = 0.0
        try:
            maxadu = int(d.get("maxadu"))
            bits = max(8, int(np.ceil(np.log2(maxadu + 1))))
        except Exception:  # noqa: BLE001
            bits = 16
        try:
            gmin, gmax = int(d.get("gainmin")), int(d.get("gainmax"))
        except Exception:  # noqa: BLE001
            gmin = gmax = 0
        try:
            maxbin = int(d.get("maxbinx"))
        except Exception:  # noqa: BLE001
            maxbin = 1
        try:
            offsets = (int(d.get("offsetmin")), int(d.get("offsetmax")))
        except Exception:  # noqa: BLE001 - offset is optional (ICameraV3)
            offsets = (0, 0)
        name = str(d.get("name"))
        self._info = CameraInfo(name=name, width=w, height=h, pixel_um=px, bits=bits,
                                formats=[f"RAW{bits}"], binnings=list(range(1, maxbin + 1)),
                                gain_range=(gmin, gmax), offset_range=offsets)
        return self._info

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        return self._info

    def disconnect(self) -> None:
        try:
            self.dev.put("connected", Connected=False)
        except Exception:  # noqa: BLE001
            pass

    def _apply(self) -> None:
        d, i = self.dev, self.info
        d.put("binx", BinX=self.binning)
        d.put("biny", BinY=self.binning)
        if self.roi:
            x, y, w, h = self.roi
        else:
            x, y, w, h = 0, 0, i.width, i.height
        d.put("startx", StartX=x // self.binning)
        d.put("starty", StartY=y // self.binning)
        d.put("numx", NumX=w // self.binning)
        d.put("numy", NumY=h // self.binning)
        if i.gain_range != (0, 0):
            d.put("gain", Gain=int(self.gain))
        if i.offset_range != (0, 0):
            d.put("offset", Offset=int(self.offset))

    def grab(self) -> np.ndarray | None:
        self._apply()
        self.dev.put("startexposure", Duration=self.exposure_ms / 1000.0, Light=True)
        deadline = time.monotonic() + self.exposure_ms / 1000.0 + 30
        while not self.dev.get("imageready"):
            if time.monotonic() > deadline:
                raise CameraError("Exposure timed out")
            time.sleep(min(0.05, self.exposure_ms / 4000.0 + 0.005))
        a = self.dev.image_array()
        return a.astype(np.uint16 if self.info.bits > 8 else np.uint8, copy=False)

    def stop(self) -> None:
        try:
            self.dev.put("abortexposure")
        except Exception:  # noqa: BLE001
            pass
