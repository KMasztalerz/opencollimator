"""Physically simulated star images with known truth (tools/synthstar.py): what the app says must be right.

A small, fast part of ``tools/stress_test.py``, one test for each kind of mistake found with it.
"""
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from synthstar import Air, Camera, Optics, StarMovie, place  # noqa: E402

from opencollimator.analysis.donut import spread_index  # noqa: E402
from opencollimator.analysis.pipeline import Analyzer  # noqa: E402
from opencollimator.analysis.star import estimate_background, find_star, remove_hot_pixels  # noqa: E402

DT = 0.25


def shoot(optics, air=None, n=1, peak=0.5, sky=5.0, seed=3, exposure=0.02, at=(320.0, 240.0), **cam):
    """Camera frames of one star; ``peak`` is the brightness of its brightest pixels (fraction of full scale)."""
    c = Camera(width=640, height=480, **{"hot_pixels": 40, "seed": seed, **cam})
    rng = np.random.default_rng(seed)
    movie = StarMovie(optics, air, exposure, DT, seed=seed)
    stamps = [movie.frame() for _ in range(n)]
    unit = np.percentile(np.partition(stamps[0].ravel(), -100)[-100:], 5) if optics.defocus else stamps[0].max()
    for s in stamps:
        scene = np.full((c.height, c.width), sky, np.float32)
        place(scene, s, *at, peak * c.full_e / unit)
        yield c.expose(scene, rng, exposure)


def watch(frames, optics, bits=8, select=True):
    a = Analyzer((1 << bits) - 1, optics.arcsec_per_px)
    out = []
    for i, f in enumerate(frames):
        m = a.process(f, i * DT)
        if select and a.selected is None and m.star is not None:
            a.select_star(m.star.x, m.star.y)
        out.append((m, a.collimated(m)))
    return out


def error(m, optics):
    tx, ty = optics.true_offset
    return math.hypot(m.offset_x / optics.ring_px - tx, m.offset_y / optics.ring_px - ty)


@pytest.mark.parametrize("side", [-1, 1])
def test_offset_is_right_on_both_sides_of_focus(side):
    o = Optics.for_ring(70, 0.12, side, arcsec_per_px=0.3, coma_deg=40)
    m, green = watch(shoot(o, n=4), o)[-1]
    assert m.defocused and not green
    assert error(m, o) < 0.03
    assert m.donut.outer.r == pytest.approx(70, rel=0.08)


def test_ring_is_read_through_poor_seeing_without_a_false_collimated():
    o = Optics.for_ring(60, 0.12, 1, arcsec_per_px=0.35, coma_deg=200)
    res = watch(shoot(o, Air(seeing_arcsec=2.6), n=14, exposure=0.01, hot_pixels=300), o)
    assert not any(green for _, green in res)
    m = res[-1][0]
    assert m.averaged > 1  # single frames are torn into speckles, so their mean was measured
    assert error(m, o) < 0.06


def test_collimated_needs_several_steady_readings():
    o = Optics.for_ring(70, 0.0, 1, arcsec_per_px=0.3)
    res = watch(shoot(o, Air(seeing_arcsec=1.0), n=12), o)
    assert not any(green for _, green in res[:4])  # one good frame is luck, not proof
    assert res[-1][1]


def test_sharp_star_on_big_pixels_is_not_a_hot_pixel():
    o = Optics(defocus=0.0, arcsec_per_px=1.0)
    for m, _ in watch(shoot(o, Air(seeing_arcsec=1.2), n=4, hot_pixels=200), o):
        assert m.star is not None and math.hypot(m.star.x - 320, m.star.y - 240) < 3
        assert not m.defocused
    assert 0.7 < m.fwhm_arcsec < 3.5


@pytest.mark.parametrize("kw", [
    dict(hot_clusters=12, hot_pixels=1500),  # groups of hot pixels
    dict(bits=8, read_noise_e=0.5, sky=1.0),  # noise below one step of an 8-bit camera
    dict(amp_glow_e=80.0, bits=16, banding_e=2.0),  # glow in a corner of the sensor
])
def test_empty_sky_has_no_star(kw):
    o = Optics(defocus=0.0)
    for m, green in watch(shoot(o, n=3, peak=0.0, **kw), o, bits=kw.get("bits", 8), select=False):
        assert m.star is None and not m.defocused and not green


def test_hot_pixel_filter_keeps_the_peak_of_a_sharp_star():
    o = Optics(defocus=0.0, arcsec_per_px=1.0)
    img = next(shoot(o, Air(seeing_arcsec=1.0), hot_pixels=0)).astype(np.float32)
    bg = estimate_background(img)
    clean = remove_hot_pixels(img, bg.sigma, level=bg.level)
    assert clean[230:250, 310:330].max() > 0.95 * img[230:250, 310:330].max()
    img[100, 100] = 250.0
    assert remove_hot_pixels(img, bg.sigma, level=bg.level)[100, 100] < bg.level + 6 * bg.sigma
    assert find_star(img, bg) is not None


def test_very_large_error_points_the_right_way():
    o = Optics.for_ring(70, 0.45, 1, arcsec_per_px=0.3, coma_deg=130)
    res = watch(shoot(o, Air(seeing_arcsec=1.5), n=8), o)
    assert not any(green for _, green in res)
    m = res[-1][0]
    assert m.defocused and m.delta_r > 0.1 * o.ring_px
    turn = math.degrees(math.atan2(m.offset_y, m.offset_x)) - 130
    assert abs((turn + 180) % 360 - 180) < 20


def test_spread_tells_a_filled_disc_from_a_wide_focused_star():
    disc = Optics.for_ring(18, 0.0, 1, arcsec_per_px=0.3)
    star = Optics(defocus=0.0, arcsec_per_px=0.15)
    vals = []
    for o, see in ((disc, 1.5), (star, 2.5)):
        img = np.mean([f.astype(np.float32) for f in shoot(o, Air(seeing_arcsec=see), n=6, hot_pixels=0)], axis=0)
        bg = estimate_background(img)
        vals.append(spread_index(img[160:320, 240:400], bg.level, bg.sigma))
    assert vals[0] < Analyzer().max_star_spread < vals[1]


def test_held_values_need_a_history_and_expire():
    o = Optics.for_ring(50, 0.1, 1, arcsec_per_px=0.35)
    a = Analyzer(255, o.arcsec_per_px)
    good, *rest = shoot(o, n=5)
    m = a.process(good, 0.0)
    a.select_star(m.star.x, m.star.y)
    a.process(good, 0.1)
    blocked = good.copy()
    blocked[:, 325:] = 9  # half of the light is covered
    a.min_ring_roundness = 2.0  # every ring from here on counts as "not round"
    assert math.isnan(a.process(good, 0.2).offset_x)  # a single reading is not kept on screen
    a.min_ring_roundness = 0.9
    for i, f in enumerate(rest):
        assert math.isfinite(a.process(f, 0.3 + 0.1 * i).offset_x)
    a.min_ring_roundness = 2.0
    assert math.isfinite(a.process(good, 1.5).offset_x)
    assert math.isnan(a.process(good, 1.5 + 2 * a.max_hold_s).offset_x)


def test_whole_app_reads_a_synthetic_camera(tmp_path, monkeypatch):
    """Camera driver -> capture thread -> analysis -> what the main window shows."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QEventLoop, QTimer

    from opencollimator.config import Settings
    from opencollimator.drivers.camera.base import Camera as Driver
    from opencollimator.drivers.camera.base import CameraInfo
    from opencollimator.ui.main_window import MainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    o = Optics.for_ring(60, 0.15, 1, arcsec_per_px=0.3, coma_deg=300)
    movie = list(shoot(o, Air(seeing_arcsec=1.5), n=8))

    class Synthetic(Driver):
        k = 0

        def connect(self):
            return self.info

        def disconnect(self):
            pass

        def grab(self):
            QThread.msleep(40)
            self.k += 1
            return movie[self.k % len(movie)]

        @property
        def info(self):
            return CameraInfo("Synthetic camera", 640, 480, 2.9)

    from PySide6.QtCore import QThread

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    w = MainWindow(Settings())
    try:
        w.show()
        w.start_capture(Synthetic, "Synthetic camera")
        loop = QEventLoop()
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        m = w.last
        assert m is not None and m.defocused
        assert error(m, o) < 0.06
        assert not w._collimation_verdict(m, m.donut)[0]
    finally:
        w.close()
        app.processEvents()
