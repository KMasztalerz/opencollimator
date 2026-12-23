"""Regression tests for the 1.6.0 bug hunt on a Mac (crashes, measurement and UI glitches)."""
import os

import numpy as np
import pytest

from opencollimator.analysis.pipeline import Analyzer
from opencollimator.control.recenter import Calibration, RecenterController, State
from opencollimator.simulation import SkyModel

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _Mount:
    blocked = False

    def __init__(self):
        self.pulses = []

    def pulse(self, d, ms):
        self.pulses.append((d, ms))

    def is_pulse_guiding(self):
        return False

    def release(self):
        pass

    def emergency_stop(self):
        pass


def _guiding(mount):
    c = RecenterController(mount, log=lambda *_: None)
    c.calibration = Calibration((0.1, 0.0), (0.0, 0.1))
    c.settle_s = c.average_s = 0.0
    c.start_guiding((400.0, 300.0), 0.0)
    return c


def test_binning_change_rescales_reference_and_calibration():
    m = _Mount()
    c = _guiding(m)
    c.frame_changed(0.5, 0.5, 1.0)  # bin 1 -> bin 2
    assert c.target == (200.0, 150.0)
    assert c.calibration.ra_px_per_ms == (0.05, 0.0)
    c.update((200.0, 150.0), 2.0)
    c.update((200.0, 150.0), 2.1)
    assert m.pulses == []  # the star did not move: no 712 px phantom error


def test_far_error_pauses_instead_of_slewing():
    m = _Mount()
    c = _guiding(m)
    c.max_error_px = 200
    c.update((1100.0, 700.0), 1.0)
    c.update((1100.0, 700.0), 1.1)
    assert m.pulses == [] and c.state == State.IDLE and c.paused


def test_roi_change_drops_the_reference():
    c = _guiding(_Mount())
    c.frame_changed(0.5, 0.75, 1.0)
    assert c.target is None and c.calibration.ra_px_per_ms == (0.1, 0.0)


def test_calibration_gives_up_without_a_star():
    c = RecenterController(_Mount(), log=lambda *_: None)
    c.start_calibration(0.0)
    c.update(None, 5.0)
    assert c.state == State.CAL_RA_OUT
    c.update(None, 60.0)
    assert c.state == State.IDLE and c.paused


def test_estop_release_clears_stopped_state():
    c = _guiding(_Mount())
    c.emergency_stop()
    assert c.state == State.STOPPED
    c.release()
    assert c.state == State.IDLE


def test_faint_large_ring_is_a_ring_not_a_focused_star():
    sky = SkyModel(rng_seed=2, defocus_px=200, quality="high")
    a = Analyzer(255, sky.arcsec_per_px)
    for i in range(5):
        m = a.process(sky.render(), i * 0.1)
    assert m.defocused and m.donut is not None and m.donut.valid
    assert not np.isfinite(m.fwhm_arcsec)


def test_fwhm_sanity_limits():
    yy, xx = np.mgrid[:200, :200]
    a = Analyzer(255, 1.0)
    wide = (10 + 120 * np.exp(-((xx - 100) ** 2 + (yy - 100) ** 2) / (2 * 12.0 ** 2))).astype(np.uint8)
    m = a.process(wide, 0.0)
    assert m.star is not None and not np.isfinite(m.fwhm_arcsec)  # 28″ wide: not "in focus"
    assert any("too wide" in n.lower() for n in m.notes)
    a = Analyzer(255, 1.0)
    a.min_star_px = 0.0
    a.hot_pixel_filter = False
    dot = np.full((200, 200), 10, np.uint8)
    dot[100, 100] = 250
    m = a.process(dot, 0.0)
    assert not (np.isfinite(m.fwhm_arcsec) and m.fwhm_arcsec < 0.5)


def test_overexposed_frame_says_so():
    a = Analyzer(255, 1.0)
    m = a.process(np.full((100, 120), 255, np.uint8), 0.0)
    assert m.overexposed and "overexposed" in m.notes[0]


def test_friendly_error():
    from opencollimator.ui.capture import friendly_error
    e = Exception("HTTPConnectionPool(host='10.0.0.9', port=11111): Max retries exceeded with url: /x "
                  "(Caused by NewConnectionError(...))")
    assert friendly_error(e) == ("No answer from the device at 10.0.0.9:11111: check that it is on and the "
                                 "address is right")
    assert friendly_error(ValueError("bad\nsecond line")) == "bad"


# --- UI -------------------------------------------------------------------
@pytest.fixture
def win(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow
    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    w.resize(1280, 800)
    w.show()
    yield w
    w.stop_capture()
    w.close()


def _wait(ms):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _sim(w):
    for i in range(w.cmb_camera.count()):
        if w.cmb_camera.itemData(i)[0] == "sim":
            w.cmb_camera.setCurrentIndex(i)
            w._camera_selected(i)
            return i
    raise AssertionError("no simulator entry")


def test_saving_to_unwritable_folder_does_not_crash(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    _sim(win)
    for _ in range(20):
        _wait(150)
        if win.last_frame is not None and win.analyzer.stack.image is not None:
            break
    bad = str(tmp_path / "missing" / "dir")
    logs = []
    monkeypatch.setattr(win, "log", logs.append)
    for name, ext in (("save_snapshot", ".png"), ("save_snapshot", ".fits"), ("save_stack", ".png"),
                      ("save_stack", ".fits")):
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, e=ext: (bad + e, "")))
        getattr(win, name)()
    assert logs and all(s.startswith("Could not save") for s in logs), logs
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a: (bad + ".ser", "")))
    win.act_record.setChecked(True)
    assert not win.act_record.isChecked() and win.worker.recorder is None
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a: (bad + ".csv", "")))
    win.act_csv.setChecked(True)
    assert not win.act_csv.isChecked() and win.csv is None


def test_start_after_stop_resumes_camera(win):
    i = _sim(win)
    _wait(300)
    win.toggle_capture()  # Stop
    assert win.worker is None and win.cmb_camera.currentIndex() == i
    win.toggle_capture()  # Start
    assert win.worker is not None


def test_failed_connection_resets_the_view(win):
    _sim(win)
    for _ in range(20):
        _wait(150)
        if win.last_frame is not None:
            break

    def broken():
        raise ConnectionError("HTTPConnectionPool(host='10.1.2.3', port=11111): Max retries exceeded")
    win.start_capture(broken, "Alpaca camera")
    for _ in range(20):
        _wait(100)
        if win.worker is None:
            break
    assert win.worker is None and win.btn_capture.text() == "Start"
    assert win.last_frame is None
    assert "10.1.2.3:11111" in win.lbl_status.text()


def test_long_status_does_not_widen_window(win):
    win.log("x" * 800)
    win.lbl_state.setText("y" * 500)
    _wait(50)
    assert win.minimumSizeHint().width() < 1280


def test_readouts_cleared_when_star_lost(win):
    _sim(win)
    for _ in range(30):
        _wait(150)
        if win.last is not None and win.last.defocused:
            break
    win.analyzer.select_star(5.0, 5.0)  # a dark corner, as by a stray click
    win.analyzer.track_radius = 5.0
    for _ in range(10):
        _wait(150)
        if win.last is not None and win.last.star is None:
            break
    assert win.last.star is None
    assert win.lbl_dr.text() == "—" and win.lbl_gi.text() == "—"
    assert win.analyzer.star_near(win.last_frame, 5.0, 5.0) is None


def test_binning_change_with_autocentre_keeps_reference(win):
    win.ctrl.calibration = Calibration((0.1, 0.0), (0.0, 0.1))
    win.ctrl.target = (640.0, 480.0)
    win.ctrl.state = State.GUIDING
    win.last_frame = np.zeros((960, 1280), np.uint8)
    win._check_geometry(np.zeros((480, 640), np.uint8), 1.0)
    assert win.ctrl.target == (320.0, 240.0)
    assert win.ctrl.max_error_px == pytest.approx(0.35 * 480)



def test_rapid_start_stop_ignores_late_connect(win):
    _sim(win)
    workers = []
    for _ in range(6):
        win.toggle_capture()
        if win.worker is not None:
            workers.append(win.worker)
        _wait(20)
    old = win.worker
    win.stop_capture()
    if old is not None:
        old.wait(3000)
    from opencollimator.drivers.camera.base import CameraInfo
    info = CameraInfo(name="late", width=10, height=10, bits=8, formats=["RAW8"])
    win._camera_connected(info, "late", old if old is not None else object())  # must not raise
    _wait(300)
    if win.worker is not None:
        win.stop_capture()
    for w in list(win._retired):
        assert w.wait(10000)  # a stop() before the thread ran used to be lost: it kept capturing forever
    assert not any(w.isRunning() for w in workers if w is not win.worker)


def test_no_stale_offset_beside_an_unreadable_blob(win):
    from opencollimator.analysis.pipeline import Measurement
    _sim(win)
    for _ in range(30):
        _wait(150)
        if win.last is not None and win.last.defocused:
            break
    win.stop_capture()
    m = win.last
    blob = Measurement(m.t, m.frame_index, m.background, m.hist, star=m.star,
                       last_defocused=win.analyzer.last_defocused,
                       notes=["Star too wide to be in focus, but no ring found: expose longer or defocus less"])
    assert blob.last_defocused is not None
    win.last = blob
    win._refresh(blob)
    assert win.lbl_dr.text() == "—" and win.lbl_gi.text() == "—"
    assert "too wide" in win.lbl_state.text()
