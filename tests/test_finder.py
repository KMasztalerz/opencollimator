import math
import os
from datetime import datetime, timezone

import pytest

from opencollimator import astro
from opencollimator.analysis.pipeline import Analyzer
from opencollimator.control.finder import FinderState, StarFinder
from opencollimator.drivers.mount.lx200 import LX200Mount
from opencollimator.drivers.mount.simulator import SimulatorMount
from opencollimator.simulation import SkyModel

WHEN = datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc)


def _star(name):
    return next(s for s in astro.bright_stars() if s.name == name)


def test_catalogue_loads():
    stars = astro.bright_stars()
    assert len(stars) > 800
    assert _star("Mizar").double and not _star("Vega").double


def test_apparent_place_matches_reference():
    # reference: astropy FK5 equinox of date with proper motion, 2026-12-20 22:00 UTC
    ra, dec = _star("Vega").apparent(astro.julian_date(WHEN))
    assert abs((ra - 279.462972) * math.cos(math.radians(dec))) * 3600 < 1.0
    assert abs(dec - 38.810151) * 3600 < 1.0
    assert abs(astro.lst_deg(astro.julian_date(WHEN), 21.0) - 80.4974) < 0.01


def test_suggest_lists_high_single_stars():
    out = astro.suggest(52.0, 21.0, WHEN, min_alt=45)
    assert out
    assert all(c.alt >= 45 and not c.star.double for c in out)
    assert out == sorted(out, key=lambda c: -c.alt)
    near = astro.suggest(52.0, 21.0, WHEN, near=(out[-1].ra_deg, out[-1].dec_deg))
    assert near[0].distance_deg < 1e-6 or near[0].distance_deg <= near[-1].distance_deg


def test_spiral_offsets():
    assert len(astro.spiral_offsets(3)) == 49
    assert len(set(astro.spiral_offsets(3))) == 49
    assert astro.spiral_offsets(0) == [(0, 0)]


def test_finder_spiral_search_finds_star():
    sky = SkyModel(rng_seed=4, jitter_px=0.3, drift_x_px_s=0, drift_y_px_s=0, defocus_px=30)
    mount = SimulatorMount(sky, realtime=False, goto_error_fov=1.3)
    finder = StarFinder(mount, log=lambda *_: None)
    finder.settle_s = 0.0
    a = Analyzer(255, sky.arcsec_per_px)
    finder.on_step = a.clear_selection
    fov = min(sky.width, sky.height) * sky.arcsec_per_px / 3600
    ra, dec = mount.position()
    finder.start(ra + 2.0, min(dec, 80.0), fov, 0.0)
    t = 0.0
    for _ in range(400):
        m = a.process(sky.render(), t)
        finder.update(m.star is not None, t)
        t += 0.1
        if not finder.active:
            break
    assert finder.state == FinderState.FOUND
    assert finder._i > 0  # it had to search: the GoTo landed off target
    assert 0 <= sky.star_x < sky.width and 0 <= sky.star_y < sky.height


def test_finder_stops_on_emergency():
    sky = SkyModel(rng_seed=1)
    mount = SimulatorMount(sky, realtime=False)
    finder = StarFinder(mount, log=lambda *_: None)
    finder.start(10.0, 20.0, 0.1, 0.0)
    mount.emergency_stop()
    finder.update(False, 1.0)
    assert finder.state == FinderState.STOPPED


def test_lx200_goto_commands():
    sent = []
    m = LX200Mount("x:1")

    def fake(cmd):
        sent.append(cmd)
        return "0" if cmd == ":MS#" else "1"
    m._query_char = fake
    m.slew_to(279.4629, -38.8101)
    assert sent == [":Sr18:37:51#", ":Sd-38*48:36#", ":MS#"]
    assert LX200Mount._parse_sexa("-38*48:36") == pytest.approx(-38.81)
    assert LX200Mount._parse_sexa("18:37.8") == pytest.approx(18.63)


def test_find_star_dialog(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841

    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    s = Settings()
    s.site_lat, s.site_lon = 52.0, 21.0
    w = MainWindow(s)
    w.show_find_star()
    d = w.find_dialog
    assert d.table.rowCount() > 0
    assert d.selected() is not None
    d.go(search=True)  # no mount: explains instead of failing
    assert "mount" in d.status.text().lower()
    d.close()
    w.close()
