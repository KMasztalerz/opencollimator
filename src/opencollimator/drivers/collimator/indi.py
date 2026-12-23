"""INDI focusers as collimation motors (Linux, Raspberry Pi, KStars/Ekos setups)."""
from __future__ import annotations

import time

from ..indi import IndiClient
from .base import Collimator, CollimatorError


class IndiFocuserCollimator(Collimator):
    driver_name = "INDI focusers"

    def __init__(self, address: str, devices: list[str]):
        super().__init__()
        self.client = IndiClient(address or "localhost:7624")
        self.devices = devices

    def connect(self) -> str:
        if not self.devices:
            raise CollimatorError("List the INDI focuser device names, one per screw")
        self.client.connect()
        for d in self.devices:
            self.client.connect_device(d)
            self.client.wait_prop(d, "REL_FOCUS_POSITION")
        self.axes = [f"Screw {i + 1} ({d})" for i, d in enumerate(self.devices)]
        return f"{len(self.devices)} INDI focuser(s) as collimation motors"

    def disconnect(self) -> None:
        self.client.close()

    def _move(self, axis: int, steps: int) -> None:
        d = self.devices[axis]
        # INDI moves relative focusers by a positive amount in a chosen direction
        self.client.set_switch(d, "FOCUS_MOTION", ["FOCUS_OUTWARD" if steps > 0 else "FOCUS_INWARD"],
                               ["FOCUS_INWARD" if steps > 0 else "FOCUS_OUTWARD"])
        self.client.set_number(d, "REL_FOCUS_POSITION", {"FOCUS_RELATIVE_POSITION": abs(steps)})
        # mark busy until the server reports otherwise
        with self.client._cond:
            self.client.props[(d, "REL_FOCUS_POSITION")]["state"] = "Busy"
        self._moved_at = time.monotonic()

    def is_moving(self) -> bool:
        return any(self.client.state(d, "REL_FOCUS_POSITION") == "Busy" for d in self.devices)

    def abort(self) -> None:
        for d in self.devices:
            try:
                self.client.set_switch(d, "FOCUS_ABORT_MOTION", ["ABORT"])
            except Exception:  # noqa: BLE001
                pass
