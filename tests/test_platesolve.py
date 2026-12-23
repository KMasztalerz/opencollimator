import json
import math
import sys
import time

import numpy as np
import pytest

from opencollimator.analysis.pipeline import Analyzer
from opencollimator.control.finder import FinderState, StarFinder
from opencollimator.drivers.mount.lx200 import LX200Mount
from opencollimator.drivers.mount.simulator import SimulatorMount
from opencollimator.platesolve import SolveError, SolveHint, make_solver
from opencollimator.platesolve.astap import AstapSolver, parse_ini
from opencollimator.platesolve.base import tan_centre
from opencollimator.platesolve.simulated import SimulatedSolver
from opencollimator.platesolve.skyshot import SkyshotSolver, parse_output
from opencollimator.simulation import SkyModel


def test_tan_centre_reference_pixel_and_offset():
    cd = np.array([[-1e-4, 0.0], [0.0, 1e-4]])  # 0.36"/px, north up, east left
    assert tan_centre((10.0, 20.0), (50.5, 40.5), cd, 50.5, 40.5) == pytest.approx((10.0, 20.0))
    ra, dec = tan_centre((10.0, 20.0), (1.0, 1.0), cd, 1.0, 101.0)
    assert ra == pytest.approx(10.0) and dec == pytest.approx(20.01, abs=1e-6)
    ra, _ = tan_centre((10.0, 60.0), (1.0, 1.0), cd, 101.0, 1.0)
    assert (10.0 - ra) * math.cos(math.radians(60)) == pytest.approx(0.01, rel=1e-3)


def test_parse_skyshot_output():
    ok = {"schema_version": 1, "n_stars": 40, "timings": {},
          "solution": {"status": "solved", "ra": 279.23, "dec": 38.78, "scale_arcsec": 0.52, "rotation_deg": 12.0}}
    r = parse_output(json.dumps(ok))
    assert (r.ra_deg, r.dec_deg, r.arcsec_per_px, r.rotation_deg) == (279.23, 38.78, 0.52, 12.0)
    assert parse_output(json.dumps({"solution": {"status": "unsolved", "ra": None}})) is None
    with pytest.raises(SolveError):
        parse_output("not json")


def test_parse_astap_ini():
    ini = ("PLTSOLVD=T\nCRPIX1=6.405E+02\nCRPIX2=4.805E+02\nCRVAL1=2.7923E+02\nCRVAL2=3.878E+01\n"
           "CDELT1=-1.4E-04\nCDELT2=1.4E-04\nCROTA1=5.0\nCROTA2=5.0\n"
           "CD1_1=-1.4E-04\nCD1_2=0\nCD2_1=0\nCD2_2=1.4E-04\nCMDLINE=astap -f x\n")
    r = parse_ini(ini, (960, 1280))
    assert r.ra_deg == pytest.approx(279.23) and r.dec_deg == pytest.approx(38.78)
    assert r.arcsec_per_px == pytest.approx(0.504) and r.rotation_deg == 5.0
    assert parse_ini("PLTSOLVD=F\nERROR=Not enough stars.\n", (960, 1280)) is None
    with pytest.raises(SolveError):
        parse_ini("PLTSOLVD=F\nERROR=No star database found.\n", (960, 1280))


def test_astap_command_has_hints(tmp_path):
    s = AstapSolver(str(tmp_path / "astap"), str(tmp_path))
    cmd = s.command(tmp_path / "f.fits", SolveHint(0.5, 279.0, 38.0, 3.0), (960, 1280))
    i = cmd.index
    assert cmd[i("-ra") + 1] == "18.600000" and cmd[i("-spd") + 1] == "128.000000"
    assert cmd[i("-fov") + 1] == "0.1333" and cmd[i("-r") + 1] == "3" and cmd[i("-d") + 1] == str(tmp_path)


def _fake_program(tmp_path, name, body):
    """A small Python script standing in for a solver program."""
    script = tmp_path / f"{name}.py"
    script.write_text(body)
    if sys.platform == "win32":
        exe = tmp_path / f"{name}.bat"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = tmp_path / name
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(0o755)
    return str(exe)


def test_skyshot_end_to_end_with_fake_program(tmp_path):
    index = tmp_path / "index"
    index.mkdir()
    (index / "manifest.json").write_text("{}")
    seen = tmp_path / "seen.json"
    exe = _fake_program(tmp_path, "skyshot", f'''
import json, sys
sys.path.insert(0, {str(__import__("pathlib").Path(__file__).parents[1] / "src")!r})
from opencollimator.fits import read_fits
img, hdr = read_fits(sys.argv[2])
json.dump({{"argv": sys.argv[1:], "hdr": {{k: str(v) for k, v in hdr.items()}}, "shape": list(img.shape)}},
          open({str(seen)!r}, "w"))
print(json.dumps({{"schema_version": 1, "solution": {{"status": "solved", "ra": 10.5, "dec": -5.25,
      "scale_arcsec": 0.6, "rotation_deg": 3.0}}}}))
''')
    solver = make_solver("Skyshot", exe, str(index))
    assert solver.problem() == ""
    frame = (np.random.default_rng(1).random((60, 80)) * 4000).astype(np.uint16)
    r = solver.solve(frame, SolveHint(0.6, 10.4, -5.2), timeout_s=30)
    assert (r.ra_deg, r.dec_deg, r.solver) == (10.5, -5.25, "Skyshot")
    info = json.loads(seen.read_text())
    assert info["argv"][0] == "solve" and "--index" in info["argv"] and info["shape"] == [60, 80]
    assert float(info["hdr"]["RA"]) == pytest.approx(10.4) and float(info["hdr"]["PIXSCALE"]) == pytest.approx(0.6)


def test_missing_solver_explains(tmp_path):
    s = SkyshotSolver(str(tmp_path / "nope"), str(tmp_path))
    assert "not installed" in s.problem()
    with pytest.raises(SolveError):
        s.solve(np.zeros((10, 10), np.uint8), SolveHint(1.0))
    assert make_solver("Off") is None


def test_simulator_sync_removes_goto_error():
    sky = SkyModel(rng_seed=3)
    mount = SimulatorMount(sky, realtime=False, goto_error_fov=1.3)
    mount.slew_to(100.0, 30.0)
    true = mount.true_pointing()
    assert abs(true[0] - 100.0) + abs(true[1] - 30.0) > 1e-4  # it missed
    mount.sync_to(*true)
    assert mount.position() == pytest.approx(true)
    mount.slew_to(100.0, 30.0)
    assert mount.true_pointing() == pytest.approx((100.0, 30.0), abs=1e-6)
    assert sky.star_x == pytest.approx(sky.width / 2, abs=0.5)


def test_lx200_sync_commands():
    sent = []
    m = LX200Mount("x:1")
    m._query_char = lambda cmd: sent.append(cmd) or "1"
    m._query = lambda cmd: sent.append(cmd) or "M31 EX GAL#"
    m.sync_to(279.4629, -38.8101)
    assert sent == [":Sr18:37:51#", ":Sd-38*48:36#", ":CM#"]


def _run_finder(finder, sky, a, steps=400):
    t = 0.0
    for _ in range(steps):
        m = a.process(sky.render(), t)
        finder.update(m.star is not None, t, frame=sky.render())
        t += 0.1
        if finder.state == FinderState.SOLVING:
            time.sleep(0.005)
        if not finder.active:
            break


@pytest.mark.parametrize("sync", [True, False])
def test_finder_solves_and_lands_without_spiral(sync):
    sky = SkyModel(rng_seed=4, jitter_px=0.3, drift_x_px_s=0, drift_y_px_s=0, defocus_px=30)
    mount = SimulatorMount(sky, realtime=False, goto_error_fov=1.3)
    if not sync:
        mount.can_sync = lambda: False
    logs = []
    finder = StarFinder(mount, log=logs.append)
    finder.settle_s = 0.0
    finder.solver = SimulatedSolver(mount)
    finder.arcsec_per_px = sky.arcsec_per_px
    a = Analyzer(255, sky.arcsec_per_px)
    finder.on_step = a.clear_selection
    fov = min(sky.width, sky.height) * sky.arcsec_per_px / 3600
    ra, dec = mount.position()
    finder.start(ra + 2.0, min(dec, 80.0), fov, 0.0)
    _run_finder(finder, sky, a)
    assert finder.state == FinderState.FOUND, logs
    assert finder._i == 0  # no spiral search needed
    assert finder.last_solve is not None
    assert any(("synced" if sync else "correcting the GoTo target") in s for s in logs)


def test_finder_falls_back_to_spiral_when_solve_fails():
    sky = SkyModel(rng_seed=4, jitter_px=0.3, drift_x_px_s=0, drift_y_px_s=0, defocus_px=30)
    mount = SimulatorMount(sky, realtime=False, goto_error_fov=1.3)
    logs = []
    finder = StarFinder(mount, log=logs.append)
    finder.settle_s = 0.0
    finder.solver = SkyshotSolver("/nonexistent/skyshot", "/nonexistent")
    a = Analyzer(255, sky.arcsec_per_px)
    finder.on_step = a.clear_selection
    fov = min(sky.width, sky.height) * sky.arcsec_per_px / 3600
    ra, dec = mount.position()
    finder.start(ra + 2.0, min(dec, 80.0), fov, 0.0)
    _run_finder(finder, sky, a)
    assert finder.state == FinderState.FOUND
    assert finder._i > 0
    assert any("plate solve failed" in s for s in logs)


def test_solver_ui(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841

    from opencollimator.config import Settings
    from opencollimator.ui.dialogs import SolverDialog
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    s = Settings()
    s.site_lat, s.site_lon = 52.0, 21.0
    w = MainWindow(s)
    w.show_find_star()
    d = w.find_dialog
    assert not d.btn_solver.isEnabled()
    d.solver.setCurrentText("ASTAP")
    assert s.plate_solver == "ASTAP" and d.btn_solver.isEnabled()
    dlg = SolverDialog(w, d)
    dlg.program.setText(str(tmp_path / "missing"))
    assert "not installed" in dlg.status.text()
    dlg.accept()
    assert s.solver_program == str(tmp_path / "missing")
    w.mount = SimulatorMount(SkyModel(rng_seed=1), realtime=False)
    assert isinstance(w.make_solver(), SimulatedSolver)
    assert w.solver_status() == "Simulator ready"
    d.close()
    w.close()


def _fake_skyshot_bundle(root):
    """Same layout as the release build: program, tools/ and release.json."""
    tools = root / "tools"
    tools.mkdir(parents=True)
    (root / "release.json").write_text("{}")
    (tools / "install_data.py").write_text("")
    (tools / "fetch_data.py").write_text('''
from pathlib import Path

def fetch_and_install(release_path, cache, destination, preset, engine_version, *, progress=None):
    assert Path(release_path).name == "release.json" and engine_version == "0.1.0"
    progress("skyshot-full.tar", 50, 100)
    (destination / "index").mkdir(parents=True)
    (destination / "index" / "manifest.json").write_text(preset)
    return []
''')
    exe = root / ("skyshot.exe" if sys.platform == "win32" else "skyshot")
    exe.write_text("")
    return exe


def test_bundled_skyshot_and_data_download(tmp_path, monkeypatch):
    from opencollimator.platesolve import skyshot
    bundle = tmp_path / "bundle"
    exe = _fake_skyshot_bundle(bundle)
    monkeypatch.setenv("OPENCOLLIMATOR_SKYSHOT_DIR", str(bundle))
    monkeypatch.setattr(skyshot, "default_index_dir", lambda: tmp_path / "data")
    solver = SkyshotSolver()
    assert solver.executable() == str(exe)
    assert "No Skyshot star index" in solver.problem()
    tools = skyshot.tools_dir()
    assert tools == bundle / "tools"
    dl = skyshot.DataDownload(tools, "full-deep", tmp_path / "data")
    dl.start()
    for _ in range(200):
        if dl.done:
            break
        time.sleep(0.01)
    assert dl.done and not dl.error, dl.error
    assert solver.index_dir() == dl.dest / "index"  # found in the default folder by itself
    assert solver.problem() == ""
    assert SkyshotSolver("", str(dl.dest)).index_dir() == dl.dest / "index"
    again = skyshot.DataDownload(tools, "full-deep", tmp_path / "data")
    again._run()
    assert "already exists" in again.error  # installs are never overwritten


def test_link_colour_follows_theme():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from PySide6.QtGui import QColor, QPalette

    from opencollimator.ui import theme
    theme.apply("Navy", "#ff8800")
    assert app.palette().color(QPalette.Link) == QColor("#ff8800")
    theme.apply("Navy")
