"""Plate solver for the simulator: reports where the simulated telescope really points."""
from __future__ import annotations

from pathlib import Path

from .base import PlateSolver, SolveHint, SolveResult


class SimulatedSolver(PlateSolver):
    name = "Simulator"

    def __init__(self, mount):
        super().__init__()
        self.mount = mount

    def problem(self) -> str:
        return "" if hasattr(self.mount, "true_pointing") else "The simulated solver needs the simulator mount"

    def solve(self, frame, hint: SolveHint, timeout_s: float = 60.0) -> SolveResult | None:
        ra, dec = self.mount.true_pointing()
        return SolveResult(ra, dec, hint.arcsec_per_px, 0.0, self.name, 0.0)

    def _run(self, fits_path: Path, hint: SolveHint, shape, timeout_s: float) -> SolveResult | None:
        raise NotImplementedError
