import json
import socket
import struct
import threading
import time
import urllib.request

import numpy as np
import pytest

from opencollimator.analysis.pipeline import Analyzer
from opencollimator.companion.api import CompanionAPI
from opencollimator.control.recenter import RecenterController, State
from opencollimator.drivers.alpaca import parse_imagebytes
from opencollimator.drivers.camera.ser import SerReader, SerWriter
from opencollimator.drivers.camera.video import VideoFileCamera
from opencollimator.drivers.camera.watch import WatchFolderCamera
from opencollimator.drivers.mount.base import Direction, MountError
from opencollimator.drivers.mount.lx200 import LX200Mount
from opencollimator.drivers.mount.simulator import SimulatorMount
from opencollimator.fits import read_fits, write_fits
from opencollimator.simulation import SkyModel


def _run(ctrl, sky, analyzer, seconds, t0=0.0, dt=0.05):
    t = t0
    while t < t0 + seconds:
        m = analyzer.process(sky.render(), t)
        ctrl.update((m.star.x, m.star.y) if m.star else None, t)
        t += dt
    return t


def test_calibration_and_recentring():
    sky = SkyModel(rng_seed=2, jitter_px=0.3, drift_x_px_s=0, drift_y_px_s=0)
    mount = SimulatorMount(sky, px_per_ms=0.05, camera_angle_deg=30, realtime=False)
    ctrl = RecenterController(mount, log=lambda *_: None)
    ctrl.settle_s = 0.1
    ctrl.average_s = 0.2
    a = Analyzer(255, 0.5)
    ctrl.start_calibration(0.0)
    t = 0.0
    # calibration length depends on how many pulse retries it needs, so run
    # in steps until it finishes (bounded) instead of a fixed 6 s window
    while ctrl.state != State.IDLE and t < 20.0:
        t = _run(ctrl, sky, a, 1.0, t)
    assert ctrl.calibration is not None
    assert ctrl.calibration.orthogonality_error_deg < 5
    assert ctrl.state == State.IDLE
    start = (sky.star_x, sky.star_y)
    ctrl.start_guiding(start, t)
    sky.turn_screw(0, 0.3)  # star jumps away like after a collimation adjustment
    _run(ctrl, sky, a, 8.0, t)
    assert np.hypot(sky.star_x - start[0], sky.star_y - start[1]) < ctrl.tolerance_px + 2


def test_emergency_stop_blocks_pulses():
    sky = SkyModel(rng_seed=1)
    mount = SimulatorMount(sky, realtime=False)
    ctrl = RecenterController(mount, log=lambda *_: None)
    ctrl.emergency_stop()
    with pytest.raises(MountError):
        mount.pulse(Direction.EAST, 100)
    ctrl.release()
    mount.pulse(Direction.EAST, 100)


def test_ser_roundtrip_and_replay(tmp_path):
    p = tmp_path / "a.ser"
    w = SerWriter(p, 32, 24, 16)
    frames = [np.full((24, 32), i * 1000, np.uint16) for i in range(5)]
    for f in frames:
        w.write(f)
    w.close()
    r = SerReader(p)
    assert len(r) == 5 and r.depth == 16
    assert np.array_equal(r.frame(3), frames[3])
    cam = VideoFileCamera(p, loop=False, fps=1000)
    cam.connect()
    got = [cam.grab() for _ in range(6)]
    assert got[-1] is None and cam.finished


def test_fits_roundtrip(tmp_path):
    for dtype in (np.uint8, np.uint16, np.float32):
        a = (np.arange(35).reshape(5, 7) * 100).astype(dtype)
        write_fits(tmp_path / "x.fits", a, {"EXPTIME": 0.01})
        b, h = read_fits(tmp_path / "x.fits")
        assert np.array_equal(a, b.astype(dtype))
        assert h["EXPTIME"] == pytest.approx(0.01)


def test_alpaca_imagebytes():
    w, h = 4, 3
    img = np.arange(w * h, dtype="<u2").reshape(h, w)
    payload = img.T.copy().tobytes()  # Alpaca is [x][y], y fastest
    hdr = struct.pack("<11i", 1, 0, 1, 1, 44, 2, 8, 2, w, h, 0)
    out = parse_imagebytes(hdr + payload)
    assert np.array_equal(out, img)


def test_watch_folder_picks_new_files(tmp_path):
    write_fits(tmp_path / "old.fits", np.zeros((4, 4), np.uint16))
    cam = WatchFolderCamera(tmp_path, poll_s=0.01, settle_s=0.0)
    cam.connect()
    assert cam.grab() is None  # existing files are ignored
    write_fits(tmp_path / "new.fits", np.full((8, 6), 7, np.uint16))
    f = cam.grab()
    assert f.shape == (8, 6) and f[0, 0] == 7
    assert cam.grab() is None


def test_companion_api():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    hits = []
    api = CompanionAPI(lambda: {"delta_r_px": 1.5, "x": float("nan")},
                       lambda which: np.zeros((4, 4), np.uint8), {"stop": lambda: hits.append(1)}, port=port)
    api.start()
    try:
        d = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/status").read())
        assert d == {"delta_r_px": 1.5, "x": None}
        png = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/stack.png").read()
        assert png[:4] == b"\x89PNG"
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/stop", method="POST"))
        assert hits == [1]
    finally:
        api.stop()


def test_lx200_pulse_commands_over_tcp():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    received = []

    def serve():
        conn, _ = srv.accept()
        conn.settimeout(2)
        try:
            while True:
                data = conn.recv(64)
                if not data:
                    break
                received.append(data.decode())
                if b":GVP#" in data:
                    conn.sendall(b"On-Step#")
        except OSError:
            pass
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    m = LX200Mount(f"127.0.0.1:{port}")
    assert m.connect() == "On-Step"
    m.pulse(Direction.WEST, 250)
    m.emergency_stop()
    time.sleep(0.2)
    m.disconnect()
    srv.close()
    joined = "".join(received)
    assert ":Mgw0250#" in joined and ":Q#" in joined
