"""Altair (ToupTek-family) camera driver against a fake SDK with the same calls."""
import numpy as np
import pytest

from opencollimator.drivers.camera import touptek
from opencollimator.drivers.camera.base import CameraError


class FakeApi:
    def __init__(self, depth=12, devices=None):
        self.depth = depth
        self.devices = devices if devices is not None else [
            touptek.DeviceEntry("tp-1-2", "Hypercam 178M", touptek.FLAG_MONO | touptek.FLAG_RAW12
                                | touptek.FLAG_BLACKLEVEL, 2.4, 3096, 2080)]
        self.calls = []
        self.cb = None
        self.callback_type = lambda f: f
        self.opts = {}

    def enum(self):
        return list(self.devices)

    def open(self, cam_id):
        self.calls.append(("open", cam_id))
        return 1

    def close(self, h):
        self.calls.append(("close",))

    def start(self, h, cb):
        self.cb = cb
        self.calls.append(("start",))

    def stop(self, h):
        self.calls.append(("stop",))

    def put_option(self, h, opt, val, what=""):
        self.opts[opt] = val

    def put_expo_us(self, h, us):
        self.expo = us

    def expo_range_us(self, h):
        return 10, 3_600_000_000

    def put_gain(self, h, g):
        self.gain = g

    def gain_range(self, h):
        return 100, 5000

    def auto_expo(self, h, on):
        self.auto = on

    def put_roi(self, h, x, y, w, hh):
        self.roi = (x, y, w, hh)

    def max_bitdepth(self, h):
        return self.depth

    def size(self, h):
        return 3096, 2080

    def max_speed(self, h):
        return 2

    def put_speed(self, h, s):
        self.speed = s

    def pull(self, h, buf):
        r = self.roi
        w, hh = (r[2], r[3]) if r[2] else (3096, 2080)
        b = self.opts.get(touptek.OPTION_BINNING, 1)
        w, hh = w // b, hh // b
        buf[: w * hh] = np.arange(w * hh) % 4096
        return w, hh


def test_connect_settings_and_frames():
    api = FakeApi()
    cam = touptek.TouptekCamera("tp-1-2", api_obj=api)
    info = cam.connect()
    assert info.name == "Altair Hypercam 178M" and (info.width, info.height) == (3096, 2080)
    assert info.pixel_um == pytest.approx(2.4) and not info.is_color
    assert info.formats == ["RAW8", "RAW16"] and info.gain_range == (100, 5000)
    assert info.offset_range == (0, 31 * 16)  # 12-bit: black level scales with depth
    assert api.opts[touptek.OPTION_RAW] == 1 and api.auto is False
    assert api.speed == 2  # fastest read-out
    cam.set_exposure(4.0)
    cam.set_gain(300)
    assert api.expo == 4000 and api.gain == 300
    cam.set_roi((101, 51, 301, 201))  # odd numbers are rounded to even, as the SDK requires
    assert api.roi == (100, 50, 300, 200)
    cam.set_format("RAW16")
    assert api.opts[touptek.OPTION_BITDEPTH] == 1 and cam.info.bits == 16
    cam.start()
    api.cb(touptek.EVENT_IMAGE, None)
    f = cam.grab()
    assert f.shape == (200, 300) and f.dtype == np.uint16
    assert f.max() == (4095 << 4)  # 12-bit samples moved to full 16-bit scale
    cam.set_format("RAW8")
    cam.set_binning(2)
    api.cb(touptek.EVENT_IMAGE, None)
    f = cam.grab()
    assert f.shape == (100, 150) and f.dtype == np.uint8
    api.cb(touptek.EVENT_DISCONNECTED, None)
    with pytest.raises(CameraError):
        cam.grab()
    cam.disconnect()
    assert ("close",) in api.calls


def test_no_camera_and_no_library(monkeypatch, tmp_path):
    with pytest.raises(CameraError):
        touptek.TouptekCamera(api_obj=FakeApi(devices=[])).connect()
    monkeypatch.setenv("ALTAIRCAM_LIB", str(tmp_path / "missing.so"))
    monkeypatch.setattr(touptek, "_lib_candidates", lambda brand=touptek.ALTAIR: [str(tmp_path / "missing.so")])
    touptek.reset()
    assert touptek.list_cameras() == []
    assert touptek.find_library() is None


def test_brand_library_names():
    assert touptek.ALTAIR.library_name("win32") == "altaircam.dll"
    assert touptek.ALTAIR.library_name("darwin") == "libaltaircam.dylib"
    assert touptek.ALTAIR.library_name("linux") == "libaltaircam.so"
