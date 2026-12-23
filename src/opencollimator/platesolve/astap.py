"""ASTAP solver backend (hnsky.org, MPL-2.0), installed by the user with a star database.

Runs ``astap -f frame.fits -fov H -r R [-ra h -spd d+90]`` and reads the
``frame.ini`` it writes next to the image: PLTSOLVD=T plus a TAN WCS (CRVAL,
CRPIX, CD matrix) on success. For narrow collimation fields the deep D80 or
D50 databases work best.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

from .base import PlateSolver, SolveError, SolveHint, SolveResult, find_program, tan_centre

NAMES = ["astap_cli.exe", "astap.exe"] if sys.platform == "win32" else ["astap_cli", "astap"]
DIRS = {
    "win32": [r"%ProgramFiles%\astap", r"%ProgramFiles(x86)%\astap"],
    "darwin": ["/Applications/ASTAP.app/Contents/MacOS", "/usr/local/bin", "/opt/homebrew/bin"],
}.get(sys.platform, ["/opt/astap", "/usr/local/bin"])


def parse_ini(text: str, shape: tuple[int, int]) -> SolveResult | None:
    kv: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip().upper()] = v.strip()
    if kv.get("PLTSOLVD", "F").upper() != "T":
        if "ERROR" in kv and "stars" not in kv["ERROR"].lower():
            raise SolveError("ASTAP: " + kv["ERROR"])
        return None
    try:
        f = {k: float(kv[k]) for k in ("CRVAL1", "CRVAL2", "CRPIX1", "CRPIX2", "CD1_1", "CD1_2", "CD2_1", "CD2_2")}
    except (KeyError, ValueError):
        return None
    cd = np.array([[f["CD1_1"], f["CD1_2"]], [f["CD2_1"], f["CD2_2"]]])
    h, w = shape
    ra, dec = tan_centre((f["CRVAL1"], f["CRVAL2"]), (f["CRPIX1"], f["CRPIX2"]), cd, (w + 1) / 2, (h + 1) / 2)
    scale = math.sqrt(abs(np.linalg.det(cd))) * 3600.0
    rot = float(kv.get("CROTA2", "0") or 0)
    return SolveResult(ra, dec, scale, rot, "ASTAP", 0.0)


class AstapSolver(PlateSolver):
    name = "ASTAP"

    def executable(self) -> str | None:
        if self.program:
            return self.program if Path(self.program).is_file() else None
        return find_program(NAMES, DIRS)

    def problem(self) -> str:
        if self.executable() is None:
            return "ASTAP is not installed (get it and a star database from hnsky.org/astap.htm)"
        if self.data and not Path(self.data).expanduser().is_dir():
            return f"ASTAP star database folder {self.data} does not exist"
        return ""

    def command(self, fits_path: Path, hint: SolveHint, shape: tuple[int, int]) -> list[str]:
        h, _w = shape
        cmd = [self.executable() or NAMES[0], "-f", str(fits_path),
               "-fov", f"{h * hint.arcsec_per_px / 3600.0:.4f}", "-z", "0"]
        if hint.ra_deg is not None and hint.dec_deg is not None:
            cmd += ["-ra", f"{hint.ra_deg / 15.0:.6f}", "-spd", f"{hint.dec_deg + 90.0:.6f}",
                    "-r", f"{hint.radius_deg:g}"]
        else:
            cmd += ["-r", "180"]
        if self.data:
            cmd += ["-d", str(Path(self.data).expanduser())]
        return cmd

    def _run(self, fits_path: Path, hint: SolveHint, shape: tuple[int, int],
             timeout_s: float) -> SolveResult | None:
        p = self._call(self.command(fits_path, hint, shape), timeout_s)
        ini = fits_path.with_suffix(".ini")
        if not ini.is_file():
            msg = (p.stderr or p.stdout or "").strip().splitlines()
            raise SolveError("ASTAP wrote no result" + (f": {msg[-1]}" if msg else ""))
        return parse_ini(ini.read_text(errors="replace"), shape)
