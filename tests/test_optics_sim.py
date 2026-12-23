import time

import numpy as np
import pytest

from opencollimator.analysis.donut import analyse_donut
from opencollimator.optics_sim import FourierStar, coma_for_offset
from opencollimator.simulation import SkyModel


def test_defocused_ring_size_and_coma_direction():
    fs = FourierStar(seed=1)
    aps = 0.3
    lod = fs.lambda_over_d_arcsec() / aps
    R = 120
    a4 = (R / lod / 4) / (2 * np.sqrt(3))
    img, half = fs.render(R, coma_for_offset(0.12, a4, 0.33), 0.0, 0.33, aps, 0.0)
    assert img.shape[0] == img.shape[1] == 2 * half and img.min() >= 0
    d = analyse_donut((img / np.percentile(img, 99.8) * 200).astype(np.float32), 0, 1)
    assert d is not None and d.valid
    assert abs(d.outer.r - R) < 0.15 * R  # ring radius follows the requested defocus
    assert 0.07 < d.offset_x / d.outer.r < 0.17 and abs(d.offset_y) < 0.03 * d.outer.r  # shadow moved +x


def test_in_focus_airy_core_size():
    fs = FourierStar(seed=1)
    img, half = fs.render(0, 0, 0, 0.25, 0.3, 0.0)
    y, x = np.unravel_index(np.argmax(img), img.shape)
    assert abs(x - half) <= 2 and abs(y - half) <= 2
    # FWHM of a diffraction-limited 203 mm star is about 1.03 lambda/D = 0.57", ~1.9 px at 0.3"/px
    row = img[y] / img[y, x]
    width = np.count_nonzero(row > 0.5)
    assert 1 <= width <= 4


def test_high_quality_simulator_is_fast_enough_and_measurable():
    sky = SkyModel(rng_seed=2, quality="high", defocus_px=60)
    for _ in range(6):
        sky.render()
    t = time.perf_counter()
    for _ in range(10):
        f = sky.render()
    per_frame = (time.perf_counter() - t) / 10
    assert f.shape == (960, 1280) and f.max() > 50
    assert per_frame < 0.25, per_frame  # generous: CI machines are slow and shared
    assert sky.quality == "high"


def test_slow_high_quality_only_flags(monkeypatch):
    """Too slow for 24 fps: flagged for the app to ask; the simulator itself changes nothing."""
    sky = SkyModel(rng_seed=3, quality="high", defocus_px=40, live_turbulence=True)
    import opencollimator.optics_sim as osim

    real = osim.FourierStar.render

    def slow(self, *a, **k):
        time.sleep(0.09)
        return real(self, *a, **k)

    monkeypatch.setattr(osim.FourierStar, "render", slow)
    for _ in range(25):
        sky.render()
    assert sky.quality == "high" and sky.live_turbulence and sky.too_slow
    assert sky.hq_ms > 1000 / 24
    sky.reset_timing()
    assert not sky.too_slow


def test_practice_asks_before_simple_optics(tmp_path, monkeypatch):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("APPDATA", raising=False)
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from opencollimator.config import Settings
    from opencollimator.ui.practice import PracticePanel

    sky = SkyModel(rng_seed=5, quality="high")
    s = Settings()
    p = PracticePanel(sky, s, log=lambda *_: None)
    p.sync()
    assert p.slow_box is None  # fast enough: nothing asked
    sky.too_slow, sky.hq_ms = True, 60.0
    p.sync()
    box = p.slow_box
    assert box is not None and sky.quality == "high"  # asked, not switched
    p.sync()
    assert p.slow_box is box  # asked once
    box.checkBox().setChecked(True)
    simple = next(b for b in box.buttons() if b.text() == "Use simple optics")
    simple.click()
    assert sky.quality == "simple" and not s.sim_hq and p.slow_box is None
    assert not s.sim_slow_prompt and Settings.load().sim_slow_prompt is False
    # with the question turned off, it is never shown again and nothing changes by itself
    p.chk_hq.setChecked(True)
    sky.too_slow, sky.hq_ms = True, 60.0
    p.sync()
    assert p.slow_box is None and sky.quality == "high"


def test_practice_panel_turns_screws(tmp_path, monkeypatch):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from opencollimator.config import Settings
    from opencollimator.ui.practice import PracticePanel

    sky = SkyModel(rng_seed=4)
    p = PracticePanel(sky, Settings())
    x0, y0 = sky.collim_x, sky.collim_y
    p.pad.buttons[0][1].click()  # screw 1, +
    assert (sky.collim_x, sky.collim_y) != (x0, y0) and p.pad.turns[0] == pytest.approx(0.05)
    p.chk_hq.setChecked(False)
    assert sky.quality == "simple"


def test_steady_air_gives_stable_measurements():
    """Default high quality: the ring stays steady enough to read the collimation frame by frame."""
    from opencollimator.analysis.pipeline import Analyzer

    sky = SkyModel(rng_seed=3, quality="high", arcsec_per_px=0.6, seeing_px=2.0)
    a = Analyzer(255, 0.6)
    rel = []
    for i in range(30):
        m = a.process(sky.render(), i / 24)
        d = m.donut
        assert d is not None and d.valid
        rel.append((d.offset_x / d.outer.r, d.offset_y / d.outer.r))
    rel = np.array(rel)
    true = np.hypot(sky.collim_x, sky.collim_y)
    assert rel.std(axis=0).max() < 0.03
    assert abs(np.hypot(*rel.mean(axis=0)) - true) < 0.04
