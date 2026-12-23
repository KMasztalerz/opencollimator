"""Native ZWO ASI driver through the ``zwoasi`` package and ZWO's ASICamera2 SDK.

Native access runs the camera in video mode, which is much faster than ASCOM
for short exposures. The SDK library is found from the ZWO_ASI_LIB
environment variable, the copy Menu > Drivers downloads into the user folder, or the usual
install locations.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np

from .base import Camera, CameraError, CameraInfo

_initialised = False


def _lib_candidates() -> list[str]:
    from ...addons.base import user_driver_dir
    from ...addons.catalogue import zwo_library_name

    env = os.environ.get("ZWO_ASI_LIB")
    c = [env] if env else []
    c.append(str(user_driver_dir() / "zwo-sdk" / zwo_library_name()))
    if sys.platform == "win32":
        c += [r"C:\Program Files\ASIStudio\ASICamera2.dll", "ASICamera2.dll"]
    elif sys.platform == "darwin":
        c += ["/usr/local/lib/libASICamera2.dylib", "/opt/homebrew/lib/libASICamera2.dylib"]
    else:
        c += ["/usr/lib/libASICamera2.so", "/usr/local/lib/libASICamera2.so",
              "/usr/lib/x86_64-linux-gnu/libASICamera2.so", "/usr/lib/aarch64-linux-gnu/libASICamera2.so"]
    return c


def find_library() -> Path | None:
    """The ZWO library file that would be used, or None when it is missing."""
    for p in _lib_candidates():
        if p and Path(p).is_file():
            return Path(p)
    return None


def reset() -> None:
    """Forget a failed search so a freshly installed SDK is picked up."""
    global _initialised
    _initialised = False


def _init():
    global _initialised
    try:
        import zwoasi as asi  # type: ignore
    except ImportError as e:
        raise CameraError("Install the 'zwoasi' package for native ZWO support") from e
    if not _initialised:
        for p in _lib_candidates():
            if p and (Path(p).exists() or "/" not in p and "\\" not in p):
                try:
                    asi.init(p)
                    _initialised = True
                    break
                except Exception:  # noqa: BLE001
                    continue
        if not _initialised:
            raise CameraError("ZWO camera SDK not found. Set it up in Menu > Drivers.")
    return asi


def list_cameras() -> list[str]:
    try:
        asi = _init()
    except CameraError:
        return []
    return list(asi.list_cameras())


class ZwoCamera(Camera):
    driver_name = "ZWO (native)"

    def __init__(self, index: int = 0):
        super().__init__()
        self.index = index
        self.cam = None
        self._info: CameraInfo | None = None
        self._video = False
        self._ctl: dict = {}
        self._bw_safe = False
        self._misses = 0

    def connect(self) -> CameraInfo:
        asi = _init()
        if asi.get_num_cameras() <= self.index:
            raise CameraError("No ZWO camera found")
        self.cam = asi.Camera(self.index)
        p = self.cam.get_camera_property()
        ctl = self.cam.get_controls()
        # Full USB bandwidth and high-speed read-out: on a real ASI120MC full frames went from 7 to 31 fps.
        # grab() drops back to ZWO's safe setting if frames stop arriving (weak hubs, long cables).
        self._ctl = ctl
        self._bw_safe = False
        self._set_fast(True)
        fmts = []
        for t in p["SupportedVideoFormat"]:
            fmts.append({asi.ASI_IMG_RAW8: "RAW8", asi.ASI_IMG_RAW16: "RAW16",
                         asi.ASI_IMG_RGB24: "RGB24", asi.ASI_IMG_Y8: "Y8"}.get(t, str(t)))
        self._info = CameraInfo(
            name=p["Name"], width=p["MaxWidth"], height=p["MaxHeight"], pixel_um=p["PixelSize"],
            bits=8, is_color=bool(p["IsColorCam"]), formats=[f for f in fmts if f in ("RAW8", "RAW16")] or ["RAW8"],
            binnings=list(p["SupportedBins"]),
            gain_range=(ctl["Gain"]["MinValue"], ctl["Gain"]["MaxValue"]),
            offset_range=(ctl["Offset"]["MinValue"], ctl["Offset"]["MaxValue"]) if "Offset" in ctl else (0, 0),
            exposure_range_ms=(ctl["Exposure"]["MinValue"] / 1000.0, ctl["Exposure"]["MaxValue"] / 1000.0),
        )
        self._bitdepth = int(p.get("BitDepth", 12))
        self._apply()
        return self._info

    def _set_fast(self, fast: bool) -> None:
        import zwoasi as asi  # type: ignore

        ctl = self._ctl
        bw = ctl.get("BandWidth")
        if bw:
            val = bw["MaxValue"] if fast else max(bw["MinValue"], min(bw["MaxValue"], 40))
            self.cam.set_control_value(asi.ASI_BANDWIDTHOVERLOAD, int(val))
        hs = ctl.get("HighSpeedMode")
        if hs and hs.get("IsWritable", True):
            self.cam.set_control_value(hs["ControlType"], 1 if fast else 0)

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        i = self._info
        i.bits = 16 if self.format == "RAW16" else 8
        return i

    def _apply(self) -> None:
        import zwoasi as asi  # type: ignore

        was = self._video
        if was:
            self.stop()
        b = self.binning
        if self.roi:
            x, y, w, h = self.roi
            w, h = (w // b) // 8 * 8, (h // b) // 2 * 2
            self.cam.set_roi(start_x=x // b, start_y=y // b, width=w, height=h, bins=b,
                             image_type=asi.ASI_IMG_RAW16 if self.format == "RAW16" else asi.ASI_IMG_RAW8)
        else:
            self.cam.set_roi(bins=b, image_type=asi.ASI_IMG_RAW16 if self.format == "RAW16" else asi.ASI_IMG_RAW8)
        self.cam.set_control_value(asi.ASI_EXPOSURE, int(self.exposure_ms * 1000))
        self.cam.set_control_value(asi.ASI_GAIN, int(self.gain))
        if was:
            self.start()

    def set_exposure(self, ms: float) -> None:
        super().set_exposure(ms)
        if self.cam:
            import zwoasi as asi  # type: ignore
            self.cam.set_control_value(asi.ASI_EXPOSURE, int(ms * 1000))

    def set_gain(self, gain: int) -> None:
        super().set_gain(gain)
        if self.cam:
            import zwoasi as asi  # type: ignore
            self.cam.set_control_value(asi.ASI_GAIN, int(gain))

    def set_offset(self, offset: int) -> None:
        if self.cam:
            ctl = self.cam.get_controls()
            if "Offset" in ctl:
                lo, hi = ctl["Offset"]["MinValue"], ctl["Offset"]["MaxValue"]
                offset = max(lo, min(hi, int(offset)))  # the SDK accepts values outside the range silently
                self.cam.set_control_value(ctl["Offset"]["ControlType"], offset)
        super().set_offset(offset)

    def set_binning(self, b: int) -> None:
        super().set_binning(b)
        if self.cam:
            self._apply()

    def set_format(self, fmt: str) -> None:
        super().set_format(fmt)
        if self.cam:
            self._apply()

    def set_roi(self, roi) -> None:
        super().set_roi(roi)
        if self.cam:
            self._apply()

    def start(self) -> None:
        if self.cam and not self._video:
            self.cam.start_video_capture()
            self._video = True

    def stop(self) -> None:
        if self.cam and self._video:
            self.cam.stop_video_capture()
            self._video = False

    def grab(self) -> np.ndarray | None:
        if not self.cam:
            return None
        if not self._video:
            self.start()
        try:
            f = self.cam.capture_video_frame(timeout=int(self.exposure_ms * 2 + 1000))
        except Exception:  # noqa: BLE001 - SDK raises on timeout
            self._misses += 1
            if self._misses >= 2 and not self._bw_safe:
                # frames stopped at full bandwidth: use ZWO's safe 40 % without high-speed mode
                self._bw_safe = True
                self.note = "ZWO: frames dropped at full USB bandwidth, switched to 40 % without high-speed mode"
                self.stop()
                self._set_fast(False)
                self.start()
            return None
        self._misses = 0
        if self.format == "RAW16":
            # SDK delivers left-aligned 16-bit samples
            f = np.asarray(f, dtype=np.uint16)
        return f

    def disconnect(self) -> None:
        if self.cam:
            try:
                self.stop()
                self.cam.close()
            except Exception:  # noqa: BLE001
                pass
            self.cam = None

    def options(self) -> dict:
        if not self.cam:
            return {}
        ctl = self.cam.get_controls()
        out = {}
        for name in ("Offset", "BandWidth", "HighSpeedMode", "Flip", "MonoBin"):
            if name in ctl and ctl[name]["IsWritable"]:
                v = self.cam.get_control_value(ctl[name]["ControlType"])[0]
                out[name] = (v, "int", (ctl[name]["MinValue"], ctl[name]["MaxValue"]))
        return out

    def set_option(self, name: str, value) -> None:
        if self.cam:
            ctl = self.cam.get_controls()
            if name in ctl:
                self.cam.set_control_value(ctl[name]["ControlType"], int(value))
