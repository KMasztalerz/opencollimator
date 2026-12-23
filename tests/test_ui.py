import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_main_window_runs_simulator(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    w.show()
    idx = w.cmb_camera.count() - 1
    w.cmb_camera.setCurrentIndex(idx)
    w._camera_selected(idx)
    loop = QEventLoop()
    QTimer.singleShot(2500, loop.quit)
    loop.exec()
    assert w.last is not None and w.last.star is not None
    assert w.status_dict()["camera"]
    w.close()
    assert (tmp_path / "settings.json").exists()


def test_themes_switch(app, tmp_path, monkeypatch):
    from opencollimator.config import Settings
    from opencollimator.ui import theme
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    assert theme.NAME == "Navy"
    w.set_theme("Night (red)")
    assert theme.RED_ONLY and theme.BG == "#0a0000"
    w.set_accent("#123456")  # ignored in night mode: no colours but red
    assert theme.ACCENT != "#123456"
    w.set_theme("Light")
    assert theme.ACCENT == "#123456"
    w.close()
    assert '"theme": "Light"' in (tmp_path / "settings.json").read_text()
    theme.apply("Navy")


def test_image_and_detection_controls(app, tmp_path, monkeypatch):
    import numpy as np

    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow
    from opencollimator.ui.widgets import SliderRow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    row = SliderRow("Exposure", 0.05, 10000, 10, 2, " ms", log=True)
    seen = []
    row.value_changed.connect(seen.append)
    row.slider.setValue(1000)
    assert abs(row.value() - 10000) < 1 and seen
    row.setValue(1.0)
    assert 0 < row.slider.value() < 1000 and seen[-1] == 1.0

    w = MainWindow(Settings())
    w.spn_sigma.setValue(3.0)
    w.spn_ring.setValue(45)
    w.spn_avg.setValue(4)
    assert w.analyzer.star_sigma == 3.0 and abs(w.analyzer.ring_fraction - 0.45) < 1e-9
    assert w.analyzer.average_frames == 4
    img = np.linspace(0, 100, 256, dtype=np.float32).reshape(16, 16)
    plain = w._display(img, 0, 100, "linear")
    w.spn_dgain.setValue(4.0)
    w.spn_gamma.setValue(0.5)
    bright = w._display(img, 0, 100, "linear")
    assert bright.mean() > plain.mean() * 1.5  # display gain and gamma brighten faint detail
    w.close()
    saved = (tmp_path / "settings.json").read_text()
    assert '"average_frames": 4' in saved and '"display_gain": 4.0' in saved


def test_frame_averaging_lowers_noise():
    import numpy as np

    from opencollimator.analysis.pipeline import Analyzer

    rng = np.random.default_rng(1)
    a1, a8 = Analyzer(255, 1.0, 1.0), Analyzer(255, 1.0, 1.0)
    a8.average_frames = 8
    for _ in range(8):
        f = (50 + rng.normal(0, 8, (64, 64))).clip(0, 255).astype(np.float32)
        m1 = a1.process(f, 0.0)
        m8 = a8.process(f, 0.0)
    assert m1 is not None and m8 is not None
    assert m8.background.sigma < m1.background.sigma * 0.6


def test_arrow_points_from_shadow_to_centre_and_collimated_banner(app, tmp_path, monkeypatch):
    import math

    from opencollimator.analysis.donut import Circle, DonutResult
    from opencollimator.analysis.pipeline import Measurement
    from opencollimator.analysis.star import Background
    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    fields = DonutResult.__dataclass_fields__
    kw = {k: 0.0 for k in fields}
    kw.update(outer=Circle(50, 50, 40, 80, 80, 0), inner=Circle(56, 50, 13, 26, 26, 0), valid=True, ring_profile=None)
    d = DonutResult(**{k: v for k, v in kw.items() if k in fields})
    m = Measurement(0.0, 1, Background(10, 1), None)
    m.offset_x, m.offset_y = 6.0, 0.0
    ok, text = w._collimation_verdict(m, d)
    assert not ok and not text
    m.offset_x = 0.4  # 1 % of the ring radius
    m.donut, m.defocused = d, True
    assert not w._collimation_verdict(m, d)[0]  # one good frame proves nothing
    w.analyzer._steady.extend((0.1 * i - 1.0, 0.01, 0.0) for i in range(11))
    ok, text = w._collimation_verdict(m, d)
    assert ok and "Collimated" in text
    w.settings.optics.aperture_mm = 20.0  # diffraction this wide makes a 40 px ring too close to focus to tell
    assert not w._collimation_verdict(m, d)[0]
    # arrow geometry used in _refresh: from the shadow centre towards the ring centre
    ang = math.degrees(math.atan2(d.outer.y - d.inner.y, d.outer.x - d.inner.x))
    assert abs(abs(ang) - 180) < 1e-6
    w.close()


def test_stack_overlays_and_stacked_view(app, tmp_path, monkeypatch):
    """The stack is measured on its own, and the main view can show it with steady readouts."""
    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    w.show()
    w.start_practice()
    w.practice.focus.setValue(60)  # the shared simulator may keep another test's focus
    w.spn_exp.setValue(10)
    w.chk_stacked.setChecked(True)
    for _ in range(40):
        loop = QEventLoop()
        QTimer.singleShot(250, loop.quit)
        loop.exec()
        if w.view_stack.outer is not None and w.view_star.badge == "Stacked view":
            break
    assert w.view_stack.outer is not None and w.view_stack.inner is not None
    assert "ΔR" in w.lbl_stack.text()
    assert w.view_star.badge == "Stacked view"
    assert w.lbl_state.text().startswith("Stacked")
    w.stop_capture()
    w.close()


def test_practice_mount_autocentre_and_hold_to_move(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.drivers.camera.simulator import shared_sky
    from opencollimator.ui.main_window import MainWindow

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    w.show()
    w.practice.focus.setValue(60)
    w.start_practice()
    assert w.mount is not None and w._practice_owns_mount  # simulated mount on by default
    for _ in range(80):
        wait(250)
        if w.ctrl.state.name == "GUIDING":
            break
    assert w.ctrl.state.name == "GUIDING"  # calibrated and auto-centring by itself
    w.rb_manual.setChecked(True)
    sky = shared_sky()
    x0 = sky.star_x
    w._dir_pressed("RA+")
    wait(1200)
    w._dir_released("RA+")
    wait(200)
    assert abs(sky.star_x - x0) > 40  # held: moved like a hand controller
    w.stop_capture()
    assert w.mount is None  # the practice mount goes away with the simulator
    w.close()


def test_save_diagnostics_zip(app, tmp_path, monkeypatch):
    import json
    import zipfile

    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    s = Settings()
    s.site_lat, s.site_lon = 51.123, 17.456
    w = MainWindow(s)
    w.show()
    w.start_practice()
    for _ in range(20):
        loop = QEventLoop()
        QTimer.singleShot(200, loop.quit)
        loop.exec()
        if len(w._recent_frames) >= 3:
            break
    w.log(f"a path in the home folder: {tmp_path.home()}/secret")
    out = w.save_diagnostics(str(tmp_path / "diag.zip"))
    w.stop_capture()
    w.close()
    z = zipfile.ZipFile(out)
    names = z.namelist()
    assert {"README.txt", "log.txt", "settings.json", "status.json", "system.json", "drivers.json",
            "camera.json"} <= set(names)
    assert any(n.startswith("frames/") and n.endswith(".fits") for n in names) and "clip.ser" in names
    st = json.loads(z.read("settings.json"))
    assert st["site_lat"] == "(removed)" and "51.123" not in z.read("settings.json").decode()
    assert str(tmp_path.home()) not in z.read("log.txt").decode() and "~/secret" in z.read("log.txt").decode()
    assert json.loads(z.read("system.json"))["opencollimator"]
    assert json.loads(z.read("camera.json"))["width"] > 0
