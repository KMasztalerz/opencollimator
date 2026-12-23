"""Native driver for Altair cameras (and other cameras built on the same ToupTek-family library).

Altair's camera SDK is a C library (altaircam.dll / libaltaircam.dylib / libaltaircam.so) with a
documented C header. This module is our own ctypes binding of the few functions a collimation tool
needs: list cameras, open, exposure, gain, black level, region of interest, RAW 8/16-bit video frames.

The library is not shipped with OpenCollimator: the user downloads Altair's SDK and picks the zip in
Menu > Drivers, which copies the library for this computer into the user's driver folder.

The same API is used, with another function prefix and library name, by ToupTek, Omegon, OGMA and
others; ``BRANDS`` is where they would be added once someone can test them.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .base import Camera, CameraError, CameraInfo


@dataclass(frozen=True)
class Brand:
    key: str  # driver folder name and camera-list key
    label: str  # shown in the camera list
    prefix: str  # C function prefix, e.g. "Altaircam"
    lib: str  # library base name, e.g. "altaircam"
    env: str  # environment variable that may point at the library

    def library_name(self, plat: str | None = None) -> str:
        plat = plat or sys.platform
        if plat == "win32":
            return f"{self.lib}.dll"
        if plat == "darwin":
            return f"lib{self.lib}.dylib"
        return f"lib{self.lib}.so"


ALTAIR = Brand("altair", "Altair", "Altaircam", "altaircam", "ALTAIRCAM_LIB")
BRANDS = {b.key: b for b in (ALTAIR,)}

# constants from the published header (they are the same for every brand of this family)
MAX = 128
FLAG_MONO = 0x00000010
FLAG_USB30 = 0x00000040
FLAG_RAW10, FLAG_RAW12, FLAG_RAW14, FLAG_RAW16 = 0x1000, 0x2000, 0x4000, 0x8000
FLAG_BLACKLEVEL = 0x00400000
OPTION_RAW = 0x04
OPTION_BITDEPTH = 0x06
OPTION_TRIGGER = 0x0B
OPTION_BLACKLEVEL = 0x15
OPTION_BINNING = 0x17
OPTION_ZERO_PADDING = 0x78
EVENT_IMAGE = 0x0004
EVENT_ERROR = 0x0080
EVENT_DISCONNECTED = 0x0081
EVENT_NOFRAMETIMEOUT = 0x0082
E_PENDING = 0x8000000A
BLACKLEVEL_MAX_8BIT = 31  # black level range is 0..31 per 8 bits of depth (scaled by 2**(bits-8))

_CHAR = ctypes.c_wchar if sys.platform == "win32" else ctypes.c_char


class _Resolution(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint), ("height", ctypes.c_uint)]


class _ModelV2(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p if sys.platform == "win32" else ctypes.c_char_p),
                ("flag", ctypes.c_ulonglong), ("maxspeed", ctypes.c_uint), ("preview", ctypes.c_uint),
                ("still", ctypes.c_uint), ("maxfanspeed", ctypes.c_uint), ("ioctrol", ctypes.c_uint),
                ("xpixsz", ctypes.c_float), ("ypixsz", ctypes.c_float), ("res", _Resolution * 16)]


class _DeviceV2(ctypes.Structure):
    _fields_ = [("displayname", _CHAR * 64), ("id", _CHAR * 64), ("model", ctypes.POINTER(_ModelV2))]


class _FrameInfoV3(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint), ("height", ctypes.c_uint), ("flag", ctypes.c_uint),
                ("seq", ctypes.c_uint), ("timestamp", ctypes.c_ulonglong), ("shutterseq", ctypes.c_uint),
                ("expotime", ctypes.c_uint), ("expogain", ctypes.c_ushort), ("blacklevel", ctypes.c_ushort)]


class _FrameInfoV2(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint), ("height", ctypes.c_uint), ("flag", ctypes.c_uint),
                ("seq", ctypes.c_uint), ("timestamp", ctypes.c_ulonglong)]


@dataclass
class DeviceEntry:
    id: str
    name: str
    flag: int
    pixel_um: float
    width: int
    height: int


def _text(v) -> str:
    if isinstance(v, bytes):
        return v.split(b"\0", 1)[0].decode("utf-8", "replace")
    return (v or "").split("\0", 1)[0]


class Api:
    """Thin ctypes layer. Every call returns plain Python values and raises CameraError on failure."""

    def __init__(self, path: str, brand: Brand = ALTAIR):
        self.brand = brand
        loader = ctypes.WinDLL if sys.platform == "win32" else ctypes.CDLL  # stdcall on Windows
        if sys.platform == "darwin":
            # the universal macOS library looks for libusb next to itself or in the usual places
            os.environ.setdefault("DYLD_FALLBACK_LIBRARY_PATH", str(Path(path).parent))
        self.lib = loader(path)
        self.functype = ctypes.WINFUNCTYPE if sys.platform == "win32" else ctypes.CFUNCTYPE
        self.callback_type = self.functype(None, ctypes.c_uint, ctypes.c_void_p)
        u, i, p = ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
        self._sig("EnumV2", u, [ctypes.POINTER(_DeviceV2)])
        self._sig("Open", p, [ctypes.c_wchar_p if sys.platform == "win32" else ctypes.c_char_p])
        self._sig("Close", None, [p])
        self._sig("StartPullModeWithCallback", i, [p, self.callback_type, p])
        self._sig("Stop", i, [p])
        self._sig("put_Option", i, [p, u, i])
        self._sig("get_Option", i, [p, u, ctypes.POINTER(i)])
        self._sig("put_ExpoTime", i, [p, u])
        self._sig("get_ExpTimeRange", i, [p, ctypes.POINTER(u), ctypes.POINTER(u), ctypes.POINTER(u)])
        us = ctypes.c_ushort
        self._sig("put_ExpoAGain", i, [p, us])
        self._sig("get_ExpoAGainRange", i, [p, ctypes.POINTER(us), ctypes.POINTER(us), ctypes.POINTER(us)])
        self._sig("put_AutoExpoEnable", i, [p, i])
        self._sig("put_Roi", i, [p, u, u, u, u])
        self._sig("get_MaxBitDepth", i, [p])
        self._sig("get_Size", i, [p, ctypes.POINTER(i), ctypes.POINTER(i)])
        self._sig("put_Speed", i, [p, us])
        self._sig("get_MaxSpeed", i, [p])
        self.has_v3 = self._sig("PullImageV3", i, [p, p, i, i, i, ctypes.POINTER(_FrameInfoV3)], required=False)
        self._sig("PullImageV2", i, [p, p, i, ctypes.POINTER(_FrameInfoV2)], required=False)

    def _sig(self, name: str, res, args, required: bool = True) -> bool:
        try:
            f = getattr(self.lib, f"{self.brand.prefix}_{name}")
        except AttributeError:
            if required:
                raise CameraError(f"{self.brand.label} library is too old: {name} is missing") from None
            return False
        f.restype, f.argtypes = res, args
        return True

    def _f(self, name: str):
        return getattr(self.lib, f"{self.brand.prefix}_{name}")

    @staticmethod
    def ok(hr: int, what: str) -> None:
        if hr is not None and hr < 0:
            raise CameraError(f"{what} failed (0x{hr & 0xFFFFFFFF:08x})")

    # -- calls
    def enum(self) -> list[DeviceEntry]:
        arr = (_DeviceV2 * MAX)()
        n = self._f("EnumV2")(arr)
        out = []
        for d in arr[:n]:
            m = d.model.contents
            out.append(DeviceEntry(_text(d.id), _text(d.displayname) or _text(m.name), int(m.flag),
                                   float(m.xpixsz), int(m.res[0].width), int(m.res[0].height)))
        return out

    def open(self, cam_id: str):
        h = self._f("Open")(cam_id if sys.platform == "win32" else cam_id.encode())
        if not h:
            raise CameraError(f"Could not open the {self.brand.label} camera (is another program using it?)")
        return h

    def close(self, h) -> None:
        self._f("Close")(h)

    def start(self, h, cb) -> None:
        self.ok(self._f("StartPullModeWithCallback")(h, cb, None), "Start")

    def stop(self, h) -> None:
        self._f("Stop")(h)

    def put_option(self, h, opt: int, val: int, what: str = "Option") -> None:
        self.ok(self._f("put_Option")(h, opt, int(val)), what)

    def get_option(self, h, opt: int) -> int:
        v = ctypes.c_int()
        self.ok(self._f("get_Option")(h, opt, ctypes.byref(v)), "get_Option")
        return v.value

    def put_expo_us(self, h, us: int) -> None:
        self.ok(self._f("put_ExpoTime")(h, int(us)), "Exposure")

    def expo_range_us(self, h) -> tuple[int, int]:
        a, b, c = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
        self.ok(self._f("get_ExpTimeRange")(h, ctypes.byref(a), ctypes.byref(b), ctypes.byref(c)), "ExpTimeRange")
        return a.value, b.value

    def put_gain(self, h, pct: int) -> None:
        self.ok(self._f("put_ExpoAGain")(h, int(pct)), "Gain")

    def gain_range(self, h) -> tuple[int, int]:
        a, b, c = ctypes.c_ushort(), ctypes.c_ushort(), ctypes.c_ushort()
        self.ok(self._f("get_ExpoAGainRange")(h, ctypes.byref(a), ctypes.byref(b), ctypes.byref(c)), "GainRange")
        return a.value, b.value

    def auto_expo(self, h, on: bool) -> None:
        self._f("put_AutoExpoEnable")(h, 1 if on else 0)

    def put_roi(self, h, x: int, y: int, w: int, hgt: int) -> None:
        self.ok(self._f("put_Roi")(h, x, y, w, hgt), "Region of interest")

    def max_bitdepth(self, h) -> int:
        r = self._f("get_MaxBitDepth")(h)
        return r if r > 0 else 8

    def size(self, h) -> tuple[int, int]:
        w, hh = ctypes.c_int(), ctypes.c_int()
        self.ok(self._f("get_Size")(h, ctypes.byref(w), ctypes.byref(hh)), "get_Size")
        return w.value, hh.value

    def max_speed(self, h) -> int:
        r = self._f("get_MaxSpeed")(h)
        return max(r, 0)

    def put_speed(self, h, s: int) -> None:
        self._f("put_Speed")(h, int(s))

    def pull(self, h, buf: np.ndarray) -> tuple[int, int] | None:
        """Copy the newest frame into buf. Returns (width, height), or None when none is waiting."""
        if self.has_v3:
            info = _FrameInfoV3()
            hr = self._f("PullImageV3")(h, buf.ctypes.data, 0, 0, -1, ctypes.byref(info))
        else:
            info = _FrameInfoV2()
            hr = self._f("PullImageV2")(h, buf.ctypes.data, 0, ctypes.byref(info))
        if hr < 0:
            if (hr & 0xFFFFFFFF) == E_PENDING:
                return None
            self.ok(hr, "Reading the frame")
        return info.width, info.height


# ------------------------------------------------------------------ library discovery
_apis: dict[str, Api] = {}


def _lib_candidates(brand: Brand = ALTAIR) -> list[str]:
    from ...addons.base import user_driver_dir

    env = os.environ.get(brand.env)
    c = [env] if env else []
    c.append(str(user_driver_dir() / f"{brand.key}-sdk" / brand.library_name()))
    if sys.platform == "darwin":
        c += [f"/usr/local/lib/{brand.library_name()}", f"/opt/homebrew/lib/{brand.library_name()}"]
    elif sys.platform != "win32":
        c += [f"/usr/lib/{brand.library_name()}", f"/usr/local/lib/{brand.library_name()}",
              f"/usr/lib/x86_64-linux-gnu/{brand.library_name()}",
              f"/usr/lib/aarch64-linux-gnu/{brand.library_name()}"]
    return c


def find_library(brand: Brand = ALTAIR) -> Path | None:
    for p in _lib_candidates(brand):
        if p and Path(p).is_file():
            return Path(p)
    return None


def reset(brand: Brand = ALTAIR) -> None:
    _apis.pop(brand.key, None)


def api(brand: Brand = ALTAIR) -> Api:
    a = _apis.get(brand.key)
    if a is None:
        p = find_library(brand)
        if p is None:
            raise CameraError(f"{brand.label} camera library not found. Set it up in Menu > Drivers.")
        try:
            a = Api(str(p), brand)
        except OSError as e:
            raise CameraError(f"Could not load the {brand.label} library: {e}") from e
        _apis[brand.key] = a
    return a


def list_cameras(brand: Brand = ALTAIR) -> list[DeviceEntry]:
    try:
        return api(brand).enum()
    except CameraError:
        return []


# ------------------------------------------------------------------ camera
class TouptekCamera(Camera):
    """One camera of the ToupTek family, in RAW video mode with frames pulled on the capture thread."""

    def __init__(self, cam_id: str = "", brand: Brand = ALTAIR, api_obj: Api | None = None):
        super().__init__()
        self.brand = brand
        self.cam_id = cam_id
        self.driver_name = f"{brand.label} (native)"
        self._api = api_obj
        self.h = None
        self._info: CameraInfo | None = None
        self._running = False
        self._frame = threading.Event()
        self._error = ""
        self._cb = None
        self._depth = 8
        self._buf = np.zeros(1, np.uint8)
        self._full = (0, 0)
        self._bl_max = 0

    # -- connection
    def connect(self) -> CameraInfo:
        a = self._api or api(self.brand)
        self._api = a
        devs = a.enum()
        if not devs:
            raise CameraError(f"No {self.brand.label} camera found")
        dev = next((d for d in devs if d.id == self.cam_id), devs[0])
        self.cam_id = dev.id
        self.h = a.open(dev.id)
        a.put_option(self.h, OPTION_RAW, 1, "RAW mode")
        a.auto_expo(self.h, False)
        # fastest read-out, as Altair's own software does; collimation uses short exposures
        a.put_speed(self.h, a.max_speed(self.h))
        self._depth = a.max_bitdepth(self.h)
        self._full = a.size(self.h)  # the size actually delivered (can differ from the model's sensor size)
        lo_us, hi_us = a.expo_range_us(self.h)
        g_lo, g_hi = a.gain_range(self.h)
        high = dev.flag & (FLAG_RAW10 | FLAG_RAW12 | FLAG_RAW14 | FLAG_RAW16) or self._depth > 8
        self._bl_max = BLACKLEVEL_MAX_8BIT * (1 << max(self._depth - 8, 0)) if dev.flag & FLAG_BLACKLEVEL else 0
        self._info = CameraInfo(
            name=f"{self.brand.label} {dev.name}", width=self._full[0], height=self._full[1],
            pixel_um=dev.pixel_um, bits=8, is_color=not (dev.flag & FLAG_MONO),
            formats=["RAW8", "RAW16"] if high else ["RAW8"], binnings=[1, 2, 3, 4],
            gain_range=(int(g_lo), int(g_hi)), offset_range=(0, self._bl_max),
            exposure_range_ms=(lo_us / 1000.0, hi_us / 1000.0))
        self._apply()
        return self._info

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        self._info.bits = 16 if self.format == "RAW16" else 8
        return self._info

    def _on_event(self, event: int, _ctx) -> None:  # runs on the SDK's thread: no SDK calls here
        if event == EVENT_IMAGE:
            self._frame.set()
        elif event in (EVENT_ERROR, EVENT_DISCONNECTED, EVENT_NOFRAMETIMEOUT):
            self._error = {EVENT_DISCONNECTED: "camera disconnected", EVENT_NOFRAMETIMEOUT: "no frames arrive"}.get(
                event, "camera error")
            self._frame.set()

    def _apply(self) -> None:
        a, h = self._api, self.h
        was = self._running
        if was:
            self.stop()
        a.put_option(h, OPTION_BITDEPTH, 1 if self.format == "RAW16" else 0, "Bit depth")
        a.put_option(h, OPTION_BINNING, max(1, int(self.binning)), "Binning")
        if self.roi:
            x, y, w, hh = self.roi
            x, y = max(0, x) // 2 * 2, max(0, y) // 2 * 2
            w, hh = max(8, w // 2 * 2), max(8, hh // 2 * 2)
            w, hh = min(w, self._full[0] - x), min(hh, self._full[1] - y)
            a.put_roi(h, x, y, w, hh)
        else:
            a.put_roi(h, 0, 0, 0, 0)  # 0 width/height = full frame
        a.put_expo_us(h, int(self.exposure_ms * 1000))
        a.put_gain(h, int(self.gain))
        if self._bl_max:
            a.put_option(h, OPTION_BLACKLEVEL, min(int(self.offset), self._bl_max), "Black level")
        if was:
            self.start()

    # -- settings
    def set_exposure(self, ms: float) -> None:
        super().set_exposure(ms)
        if self.h:
            self._api.put_expo_us(self.h, int(ms * 1000))

    def set_gain(self, gain: int) -> None:
        super().set_gain(gain)
        if self.h:
            self._api.put_gain(self.h, int(gain))

    def set_offset(self, offset: int) -> None:
        super().set_offset(offset)
        if self.h and self._bl_max:
            self._api.put_option(self.h, OPTION_BLACKLEVEL, min(int(offset), self._bl_max), "Black level")

    def set_binning(self, b: int) -> None:
        super().set_binning(b)
        if self.h:
            self._apply()

    def set_format(self, fmt: str) -> None:
        super().set_format(fmt)
        if self.h:
            self._apply()

    def set_roi(self, roi) -> None:
        super().set_roi(roi)
        if self.h:
            self._apply()

    # -- capture
    def start(self) -> None:
        if self.h and not self._running:
            self._frame.clear()
            self._error = ""
            self._cb = self._api.callback_type(self._on_event)  # keep a reference while running
            self._api.start(self.h, self._cb)
            self._running = True

    def stop(self) -> None:
        if self.h and self._running:
            self._api.stop(self.h)
            self._running = False

    def grab(self) -> np.ndarray | None:
        if not self.h:
            return None
        if not self._running:
            self.start()
        if not self._frame.wait(timeout=self.exposure_ms / 1000.0 * 2 + 1.0):
            return None
        self._frame.clear()
        if self._error:
            raise CameraError(f"{self.brand.label}: {self._error}")
        w0, h0 = self._full
        b = max(1, int(self.binning))
        if self.roi:
            w0, h0 = self.roi[2] + 8, self.roi[3] + 8
        n = (w0 // b + 8) * (h0 // b + 8)
        sixteen = self.format == "RAW16"
        if self._buf.size < n or self._buf.dtype != (np.uint16 if sixteen else np.uint8):
            self._buf = np.zeros(n, np.uint16 if sixteen else np.uint8)
        got = self._api.pull(self.h, self._buf)
        if got is None:
            return None
        w, hh = got
        img = self._buf[: w * hh].reshape(hh, w).copy()
        if sixteen and self._depth < 16:
            img <<= 16 - self._depth  # the SDK puts samples in the low bits; the app expects full scale
        return img

    def disconnect(self) -> None:
        if self.h:
            try:
                self.stop()
                self._api.close(self.h)
            except Exception:  # noqa: BLE001
                pass
            self.h = None
