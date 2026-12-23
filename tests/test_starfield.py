"""Background stars in the simulator."""
import math

import numpy as np

from opencollimator import sim_starfield as sf
from opencollimator.simulation import SkyModel

TSV = """#
#   VizieR Astronomical Server
#Title: Gaia DR3 Part 1. Main source (Gaia Collaboration, 2022)
RA_ICRS\tDE_ICRS\tGmag
deg\tdeg\tmag
---------------\t---------------\t-------
279.23473479\t+38.78368896\t0.0300
279.25000000\t+38.79000000\t11.25
279.20000000\t+38.76000000\t14.80
"""


def test_parse_vizier_tsv_skips_target_and_headers():
    stars = sf.parse_asu_tsv(TSV, 279.2347, 38.7837)
    assert [round(s.mag, 2) for s in stars] == [11.25, 14.8]
    s = stars[0]
    assert math.isclose(s.east, (279.25 - 279.2347) * math.cos(math.radians(38.7837)) * 3600, rel_tol=1e-6)
    assert math.isclose(s.north, (38.79 - 38.7837) * 3600, rel_tol=1e-6)


def test_synthetic_field_counts_are_plausible():
    stars = sf.synthetic_field(0.1, seed=3)
    # about 61 * 10**(0.34 * 5.5) per square degree to mag 17 -> ~140 in a 0.1 deg circle
    assert 70 < len(stars) < 260
    assert all(6 < s.mag <= sf.MAG_LIMIT for s in stars)
    assert sum(s.mag < 13 for s in stars) < sum(s.mag > 15 for s in stars)  # many more faint than bright


def test_starfield_downloads_once_then_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "cache_dir", lambda: tmp_path)
    calls = []

    def fake_fetch(ra, dec, radius):
        calls.append((ra, dec, radius))
        return sf.parse_asu_tsv(TSV, ra, dec)

    monkeypatch.delenv("OPENCOLLIMATOR_OFFLINE", raising=False)
    sky = SkyModel(rng_seed=1)
    f = sf.StarField(sky, online=True, fetch=fake_fetch)
    f.set_target(279.2347, 38.7837, 0.03, wait=True)
    assert f.source == "Gaia DR3" and len(sky.field_stars) == 2 and len(calls) == 1
    f2 = sf.StarField(sky, online=True, fetch=fake_fetch)
    f2.set_target(279.2347, 38.7837, 0.03, wait=True)
    assert f2.source == "cached Gaia DR3" and len(calls) == 1


def test_offline_or_failed_download_keeps_random_field(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "cache_dir", lambda: tmp_path)

    def broken(*a):
        raise OSError("no network")

    monkeypatch.delenv("OPENCOLLIMATOR_OFFLINE", raising=False)
    sky = SkyModel(rng_seed=1)
    f = sf.StarField(sky, online=True, fetch=broken)
    f.set_target(10.0, 20.0, wait=True)
    assert f.source.startswith("random") and sky.field_stars


def test_field_stars_show_in_long_exposures_only(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "cache_dir", lambda: tmp_path)
    sky = SkyModel(rng_seed=2, defocus_px=0, jitter_px=0, read_noise=0.0, sky=0.0, hot_pixels=0,
                   drift_x_px_s=0, drift_y_px_s=0)
    sky.field_stars = [sf.FieldStar(-60.0, 0.0, 11.0)]  # 200 px from the main star at 0.3"/px
    sky.starfield = sf.StarField(sky, online=False)
    pos = (sky.star_x - 200 * math.cos(math.radians(25)), sky.star_y - 200 * math.sin(math.radians(25)))
    x, y = int(round(pos[0])), int(round(pos[1]))
    short = sky.render(exposure_ms=5, gain=100).astype(float)
    long = sky.render(exposure_ms=2000, gain=100).astype(float)
    base = 0.03 * 255
    assert short[y - 3:y + 4, x - 3:x + 4].max() - base < 3
    assert long[y - 3:y + 4, x - 3:x + 4].max() - base > 20
    sky.field_enabled = False
    off = sky.render(exposure_ms=2000, gain=100).astype(float)
    assert off[y - 3:y + 4, x - 3:x + 4].max() - base < 3


def test_point_at_uses_catalogue_position_of_bright_star():
    ra, dec, mag = sf.identify(279.5, 38.8)  # near Vega, as a GoTo in today's coordinates
    assert abs(ra - 279.2347) < 0.01 and abs(dec - 38.7837) < 0.01 and mag < 0.5
    assert sf.identify(12.0, -5.0)[2] == 2.0  # nowhere special: as given


def test_disc_stamp_has_unit_sum_and_a_hole():
    img, half = sf.disc_stamp(20, 0.33, 1.0)
    assert abs(img.sum() - 1) < 1e-4 and img[half, half] < img[half, half + 15] / 5
    img, half = sf.disc_stamp(0, 0.33, 1.5)
    assert np.unravel_index(img.argmax(), img.shape) == (half, half)
