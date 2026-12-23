import os

import pytest

from opencollimator.analysis.focus import focus_hint, focus_target


def test_band_follows_seeing_and_scale():
    t = focus_target(200, 0.25, 0.6, 2.5)
    assert 30 < t.r_min < t.r_best < t.r_max < 70
    worse = focus_target(200, 0.25, 0.6, 4.0)
    assert worse.r_min > t.r_min  # poorer seeing needs a bigger ring
    sct = focus_target(203, 0.35, 0.15, 2.0)
    assert sct.r_best > t.r_best  # finer image scale: more pixels for the same ring


def test_hint_texts():
    t = focus_target(200, 0.25, 0.6, 2.5)
    assert focus_hint(None, t)[0].startswith("Defocus until")
    assert focus_hint(t.r_min * 0.5, t)[0].startswith("Defocus more")
    assert focus_hint(t.r_max * 1.5, t)[0].startswith("Defocus less")
    assert focus_hint(t.r_best, t) == ("Focus OK for collimating", "good")


def test_frame_too_small():
    t = focus_target(300, 0.35, 0.05, 3.0, frame_short_px=200)
    assert t.too_big_for_frame
    assert "too big" in focus_hint(50, t)[0]


def test_practice_best_focus_button(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.drivers.camera.simulator import shared_sky
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    w.show()
    w.start_practice()
    w.practice.focus.setValue(10)
    w.practice.best_focus()
    t = w.focus_target()
    assert t.r_min <= shared_sky().defocus_px <= t.r_max
    # slow CI machines may still show frames from the old focus for a while
    for _ in range(40):
        loop = QEventLoop()
        QTimer.singleShot(250, loop.quit)
        loop.exec()
        if "Focus OK" in w.lbl_state.text():
            break
    assert "Focus OK" in w.lbl_state.text()
    w.stop_capture()
    w.close()


def test_hint_shown_with_saturation_note(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    w.show()
    w.start_practice()
    w.practice.focus.setValue(15)
    w.spn_exp.setValue(200)  # bright enough to saturate
    text = ""
    for _ in range(40):
        loop = QEventLoop()
        QTimer.singleShot(250, loop.quit)
        loop.exec()
        text = w.lbl_state.text()
        if "Defocus" in text:
            break
    assert "Defocus" in text
    w.stop_capture()
    w.close()
