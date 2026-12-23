"""Plate solving: find where the telescope points from the stars in a frame.

Used by Find a star: after a GoTo, one solved frame tells how far the mount
missed, the mount is synced to the true position and the GoTo is repeated, so
the target lands in the small collimation field without a spiral search.

The solvers are separate programs that the user installs (or lets the app set
up): we run them as subprocesses and never ship star catalogues ourselves.
"""
from __future__ import annotations

from .astap import AstapSolver
from .base import PlateSolver, SolveError, SolveHint, SolveResult
from .skyshot import SkyshotSolver

BACKENDS = {"Skyshot": SkyshotSolver, "ASTAP": AstapSolver}


def make_solver(name: str, program: str = "", data: str = "") -> PlateSolver | None:
    """The configured solver, or None when plate solving is off."""
    cls = BACKENDS.get(name)
    return cls(program, data) if cls is not None else None


__all__ = ["AstapSolver", "BACKENDS", "PlateSolver", "SkyshotSolver", "SolveError", "SolveHint",
           "SolveResult", "make_solver"]
