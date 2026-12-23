import math

import numpy as np
import pytest

from opencollimator.analysis.donut import analyse_donut, centring_score
from opencollimator.analysis.histogram import auto_levels, histogram, stretch
from opencollimator.analysis.pipeline import Analyzer
from opencollimator.analysis.psf import measure_psf
from opencollimator.analysis.stack import LiveStack
from opencollimator.analysis.star import crop, estimate_background, find_star
from opencollimator.analysis.vibration import HalfLifeFilter
from opencollimator.simulation import SkyModel


def gaussian(size=64, sigma=3.0, cx=32.3, cy=31.6, peak=200.0, bg=10.0):
    y, x = np.mgrid[0:size, 0:size]
    return bg + peak * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * sigma ** 2))


@pytest.mark.parametrize("cx_err,cy_err", [(0.0, 0.0), (0.1, 0.0), (-0.08, 0.12), (0.0, -0.2)])
def test_donut_offset_matches_model(cx_err, cy_err):
    sky = SkyModel(rng_seed=3, collim_x=cx_err, collim_y=cy_err, jitter_px=0, seeing_px=1.5)
    frame = sky.render()
    img = frame.astype(np.float32)
    bg = estimate_background(img)
    star = find_star(img, bg)
    assert star is not None
    c, _, _ = crop(img, star.x, star.y, int(star.radius * 2.2))
    d = analyse_donut(c, bg.level, bg.sigma)
    assert d is not None and d.valid
    expected = (cx_err * sky.defocus_px, cy_err * sky.defocus_px)
    assert d.offset_x == pytest.approx(expected[0], abs=1.2)
    assert d.offset_y == pytest.approx(expected[1], abs=1.2)
    assert d.obstruction == pytest.approx(sky.obstruction, abs=0.05)
    if cx_err == cy_err == 0:
        assert d.centring_score > 90
    else:
        # the arrow points to the thin side, i.e. along the shadow offset
        assert abs((d.thin_side_deg - math.degrees(math.atan2(*expected[::-1])) + 180) % 360 - 180) < 10


def test_centring_score_bounds():
    assert centring_score(0.0, 1.0) == 100
    assert centring_score(1.0, 0.5) == 0
    assert centring_score(0.05, 1.0) < centring_score(0.0, 1.0)


def test_psf_fwhm_of_gaussian():
    img = gaussian(sigma=3.0)
    r = measure_psf(img, 10.0, 255)
    assert r.fwhm_px == pytest.approx(2.3548 * 3.0, rel=0.08)
    assert r.ellipticity < 0.05
    assert not r.saturated
    assert measure_psf(gaussian(peak=260, bg=0), 0, 255).saturated


def test_focused_star_reports_fwhm_not_rings():
    sky = SkyModel(rng_seed=1, defocus_px=0, collim_x=0, collim_y=0, peak_adu=0.5)
    a = Analyzer(255, 0.5)
    for i in range(5):
        m = a.process(sky.render(), i * 0.1)
    assert not m.defocused
    assert math.isfinite(m.fwhm_arcsec) and 0.5 < m.fwhm_arcsec < 5


def test_histogram_and_stretch():
    img = np.full((100, 100), 20, np.uint8)
    img[50, 50] = 255
    h = histogram(img, 255)
    assert h.median == pytest.approx(20, abs=1.5)
    assert h.maximum == 255
    b, w = auto_levels(h)
    out = stretch(img, b, w)
    assert out.dtype == np.uint8 and out[50, 50] == 255 and out[0, 0] <= 3


def test_half_life_filter():
    f = HalfLifeFilter(2.0)
    f.update(0.0, 0.0)
    v = f.update(10.0, 2.0)
    assert v == pytest.approx(5.0)
    v = f.update(10.0, 4.0)
    assert v == pytest.approx(7.5)


def test_stack_registers_shifted_frames():
    s = LiveStack(64)
    for dx in (-3.2, 0.0, 2.7):
        img = gaussian(cx=32 + dx, cy=30 + dx, bg=0)
        s.add(img, 32 + dx, 30 + dx)
    st = s.image
    yy, xx = np.unravel_index(np.argmax(st), st.shape)
    assert (yy, xx) == (32, 32)
    assert s.count == 3


def test_pipeline_tracks_selected_star_and_smooths():
    sky = SkyModel(rng_seed=5)
    a = Analyzer(255, 0.2, half_life_s=1.0)
    m = a.process(sky.render(), 0.0)
    a.select_star(m.star.x, m.star.y)
    for i in range(1, 30):
        sky.move_star(0.5, 0)
        m = a.process(sky.render(), i * 0.1)
    assert m.defocused
    assert m.star.x == pytest.approx(sky.star_x, abs=3)
    assert m.delta_r == pytest.approx(math.hypot(0.12, 0.06) * sky.defocus_px, abs=1.5)
    assert m.stability_pct is not None


def test_hot_pixel_is_not_a_star():
    import numpy as np

    from opencollimator.analysis.star import estimate_background, find_star, remove_hot_pixels

    rng = np.random.default_rng(3)
    img = rng.normal(20, 2, (200, 200)).astype(np.float32)
    yy, xx = np.mgrid[0:200, 0:200]
    img += 15 * np.exp(-((xx - 150) ** 2 + (yy - 60) ** 2) / (2 * 6 ** 2))  # faint real star
    img[40, 40] = 250  # hot pixel, far brighter than the star's peak
    bg = estimate_background(img)
    s = find_star(img, bg, hint=(100, 100), hint_radius=100, min_radius=3)
    assert s is not None and abs(s.x - 150) < 3 and abs(s.y - 60) < 3
    clean = remove_hot_pixels(img, bg.sigma)
    assert clean[40, 40] < 40 and abs(clean[60, 150] - img[60, 150]) < 1e-3


def test_lost_star_keeps_crop_where_it_was():
    import numpy as np

    from opencollimator.analysis.pipeline import Analyzer

    a = Analyzer(255, 1.0, 1.0)
    a.select_star(100, 80)
    a.track_radius = 20
    m = a.process(np.full((240, 320), 10, np.uint8), 0.0)
    assert m.star is None and m.star_crop is not None
    x0, y0 = m.crop_origin
    assert x0 < 100 < x0 + m.star_crop.shape[1] and y0 < 80 < y0 + m.star_crop.shape[0]


def test_stack_is_true_running_average():
    from opencollimator.analysis.stack import LiveStack

    s = LiveStack(32, window=3)
    for v in (1, 2, 3, 4, 5):
        s.add(np.full((40, 40), v, np.float32), 20, 20)
    assert s.count == 3 and abs(s.image[16, 16] - 4.0) < 1e-5  # mean of 3, 4, 5: old frames gone
    s.set_window(2)
    assert s.count == 2 and abs(s.image[16, 16] - 4.5) < 1e-5
