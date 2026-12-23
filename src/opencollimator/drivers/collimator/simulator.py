"""Motors on the simulated telescope's collimation screws."""
from __future__ import annotations

import threading
import time

from ...simulation import SkyModel
from ..camera.simulator import shared_sky
from .base import Collimator


class SimulatorCollimator(Collimator):
    driver_name = "Simulator"

    def __init__(self, sky: SkyModel | None = None, turns_per_step: float = 0.002,
                 steps_per_s: float = 400, realtime: bool = True):
        super().__init__()
        self.sky = sky or shared_sky()
        self.turns_per_step = turns_per_step
        self.steps_per_s = steps_per_s
        self.realtime = realtime
        self._busy_until = 0.0
        self._abort = threading.Event()

    def connect(self) -> str:
        self.axes = [f"Screw {i + 1}" for i in range(3)]
        return "Simulated motorised screws (3)"

    def disconnect(self) -> None:
        self.abort()

    def _move(self, axis: int, steps: int) -> None:
        if not self.realtime:
            self.sky.turn_screw(axis, steps * self.turns_per_step)
            return
        dur = abs(steps) / self.steps_per_s
        self._busy_until = max(self._busy_until, time.monotonic()) + dur
        self._abort.clear()

        def run():
            n = max(1, int(dur / 0.02))
            for _ in range(n):
                if self._abort.is_set():
                    return
                self.sky.turn_screw(axis, steps * self.turns_per_step / n)
                time.sleep(dur / n)
        threading.Thread(target=run, daemon=True).start()

    def is_moving(self) -> bool:
        return time.monotonic() < self._busy_until

    def abort(self) -> None:
        self._abort.set()
        self._busy_until = 0.0
