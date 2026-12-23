"""Common plate solver interface."""
from __future__ import annotations

import abc
import math
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..fits import write_fits


class SolveError(RuntimeError):
    """The solver could not run (missing program or data, bad file). Not raised for 'no solution'."""


@dataclass
class SolveHint:
    """What we already know. Coordinates are J2000 degrees; None means unknown."""

    arcsec_per_px: float
    ra_deg: float | None = None
    dec_deg: float | None = None
    radius_deg: float = 10.0  # how far from the hint to search


@dataclass
class SolveResult:
    """Centre of the frame in J2000 degrees."""

    ra_deg: float
    dec_deg: float
    arcsec_per_px: float
    rotation_deg: float
    solver: str
    seconds: float

    def summary(self) -> str:
        from ..astro import format_dec, format_ra
        return (f"{format_ra(self.ra_deg)} {format_dec(self.dec_deg)} · {self.arcsec_per_px:.3f}″/px · "
                f"rotation {self.rotation_deg:.1f}° ({self.solver}, {self.seconds:.1f} s)")


def to_solver_image(frame: np.ndarray) -> np.ndarray:
    """Mono uint8/uint16 image, as solvers expect."""
    a = np.asarray(frame)
    if a.ndim == 3:
        a = a.mean(axis=2)
    if a.dtype in (np.uint8, np.uint16):
        return a
    a = np.nan_to_num(a.astype(np.float32))
    lo, hi = float(a.min()), float(a.max())
    scale = 65535.0 / (hi - lo) if hi > lo else 0.0
    return ((a - lo) * scale).astype(np.uint16)


def fits_hint_header(hint: SolveHint) -> dict:
    h: dict = {"PIXSCALE": float(hint.arcsec_per_px)}
    if hint.ra_deg is not None and hint.dec_deg is not None:
        h["RA"] = float(hint.ra_deg)
        h["DEC"] = float(hint.dec_deg)
    return h


def tan_centre(crval: tuple[float, float], crpix: tuple[float, float], cd: np.ndarray,
               x: float, y: float) -> tuple[float, float]:
    """Sky position of pixel (x, y), 1-based FITS pixels, for a TAN (gnomonic) WCS."""
    xi, eta = np.radians(cd @ np.array([x - crpix[0], y - crpix[1]]))
    ra0, dec0 = math.radians(crval[0]), math.radians(crval[1])
    den = math.cos(dec0) - eta * math.sin(dec0)
    ra = ra0 + math.atan2(xi, den)
    dec = math.atan2(math.sin(dec0) + eta * math.cos(dec0), math.hypot(xi, den))
    return math.degrees(ra) % 360.0, math.degrees(dec)


def find_program(names: list[str], extra_dirs: list[str] = ()) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for d in extra_dirs:
        for n in names:
            p = Path(os.path.expandvars(os.path.expanduser(d))) / n
            if p.is_file():
                return str(p)
    return None


class PlateSolver(abc.ABC):
    name = "solver"

    def __init__(self, program: str = "", data: str = ""):
        self.program = program  # empty = look in the usual places
        self.data = data  # star index / database folder; empty = the solver's default

    @abc.abstractmethod
    def problem(self) -> str:
        """Empty when ready, else a sentence that says what is missing."""

    @abc.abstractmethod
    def _run(self, fits_path: Path, hint: SolveHint, shape: tuple[int, int],
             timeout_s: float) -> SolveResult | None: ...

    def solve(self, frame: np.ndarray, hint: SolveHint, timeout_s: float = 60.0) -> SolveResult | None:
        """Solve one frame. None when no solution was found; SolveError when the solver failed to run."""
        why = self.problem()
        if why:
            raise SolveError(why)
        img = to_solver_image(frame)
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="oc-solve-") as tmp:
            path = Path(tmp) / "frame.fits"
            write_fits(path, img, fits_hint_header(hint))
            res = self._run(path, hint, img.shape[:2], timeout_s)
        if res is not None:
            res.seconds = time.monotonic() - t0
        return res

    @staticmethod
    def _call(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s,
                                  creationflags=flags)
        except FileNotFoundError as e:
            raise SolveError(f"Cannot start {cmd[0]}") from e
        except subprocess.TimeoutExpired as e:
            raise SolveError(f"The solver took longer than {timeout_s:.0f} s") from e
