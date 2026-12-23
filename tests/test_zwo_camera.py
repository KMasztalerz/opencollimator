"""Native ZWO driver defaults against a fake zwoasi module."""
import sys
import types

import numpy as np


def _fake_asi():
    asi = types.ModuleType("zwoasi")
    asi.ASI_BANDWIDTHOVERLOAD, asi.ASI_EXPOSURE, asi.ASI_GAIN = 6, 1, 0
    asi.ASI_IMG_RAW8, asi.ASI_IMG_RAW16, asi.ASI_IMG_RGB24, asi.ASI_IMG_Y8 = 0, 2, 1, 3
    ctl = {"Gain": {"MinValue": 0, "MaxValue": 100, "ControlType": 0, "IsWritable": True},
           "Exposure": {"MinValue": 32, "MaxValue": 10**9, "ControlType": 1, "IsWritable": True},
           "Offset": {"MinValue": 0, "MaxValue": 20, "ControlType": 8, "IsWritable": True},
           "BandWidth": {"MinValue": 40, "MaxValue": 100, "ControlType": 6, "IsWritable": True},
           "HighSpeedMode": {"MinValue": 0, "MaxValue": 1, "ControlType": 14, "IsWritable": True}}

    class Cam:
        values: dict = {}
        fail = False

        def __init__(self, i):
            self.values = {}

        def get_camera_property(self):
            return {"Name": "ZWO ASI120MC", "MaxWidth": 1280, "MaxHeight": 960, "PixelSize": 3.75,
                    "SupportedVideoFormat": [0, 2], "IsColorCam": True, "SupportedBins": [1, 2], "BitDepth": 12}

        def get_controls(self):
            return ctl

        def set_control_value(self, t, v):
            self.values[t] = v

        def set_roi(self, **kw):
            pass

        def start_video_capture(self):
            pass

        def stop_video_capture(self):
            pass

        def capture_video_frame(self, timeout=0):
            if Cam.fail:
                raise RuntimeError("timeout")
            return np.zeros((960, 1280), np.uint8)

        def close(self):
            pass

    asi.Camera = Cam
    asi.get_num_cameras = lambda: 1
    asi.list_cameras = lambda: ["ZWO ASI120MC"]
    asi.init = lambda p: None
    return asi, Cam


def test_zwo_fast_by_default_falls_back_and_clamps_offset(monkeypatch):
    asi, Cam = _fake_asi()
    monkeypatch.setitem(sys.modules, "zwoasi", asi)
    from opencollimator.drivers.camera import zwo

    monkeypatch.setattr(zwo, "_init", lambda: asi)
    cam = zwo.ZwoCamera(0)
    info = cam.connect()
    assert info.formats == ["RAW8", "RAW16"] and cam.format == "RAW8"
    assert cam.cam.values[6] == 100 and cam.cam.values[14] == 1  # full bandwidth, high-speed on
    cam.set_offset(30)
    assert cam.cam.values[8] == 20 and cam.offset == 20
    assert cam.grab().shape == (960, 1280)
    Cam.fail = True
    cam.grab()
    cam.grab()
    assert cam.cam.values[6] == 40 and cam.cam.values[14] == 0 and "40 %" in cam.note
    Cam.fail = False
