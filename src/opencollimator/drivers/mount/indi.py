"""INDI telescope mount: timed guide pulses and abort."""
from __future__ import annotations

import math
import time

from ..indi import IndiClient
from .base import Direction, Mount, MountError


class IndiMount(Mount):
    driver_name = "INDI"

    def __init__(self, address: str, device: str = ""):
        super().__init__()
        self.client = IndiClient(address or "localhost:7624")
        self.device = device
        self._busy_until = 0.0

    def connect(self) -> str:
        self.client.connect()
        if not self.device:
            end = time.monotonic() + self.client.timeout
            while time.monotonic() < end and not self.device:
                for (dev, name) in list(self.client.props):
                    if name == "TELESCOPE_TIMED_GUIDE_NS":
                        self.device = dev
                        break
                time.sleep(0.1)
            if not self.device:
                raise MountError("No INDI telescope with guiding found")
        self.client.connect_device(self.device)
        self.client.wait_prop(self.device, "TELESCOPE_TIMED_GUIDE_NS")
        return f"INDI {self.device}"

    def disconnect(self) -> None:
        self.client.close()

    def _pulse(self, direction: Direction, ms: int) -> None:
        if direction in (Direction.NORTH, Direction.SOUTH):
            key = "TIMED_GUIDE_N" if direction == Direction.NORTH else "TIMED_GUIDE_S"
            other = "TIMED_GUIDE_S" if direction == Direction.NORTH else "TIMED_GUIDE_N"
            self.client.set_number(self.device, "TELESCOPE_TIMED_GUIDE_NS", {key: ms, other: 0})
        else:
            key = "TIMED_GUIDE_E" if direction == Direction.EAST else "TIMED_GUIDE_W"
            other = "TIMED_GUIDE_W" if direction == Direction.EAST else "TIMED_GUIDE_E"
            self.client.set_number(self.device, "TELESCOPE_TIMED_GUIDE_WE", {key: ms, other: 0})
        self._busy_until = time.monotonic() + ms / 1000.0

    def is_pulse_guiding(self) -> bool:
        if time.monotonic() < self._busy_until:
            return True
        return any(self.client.state(self.device, p) == "Busy"
                   for p in ("TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"))

    def abort(self) -> None:
        self.client.set_switch(self.device, "TELESCOPE_ABORT_MOTION", ["ABORT"])

    # hand-controller motion: TELESCOPE_MOTION_NS/WE at the driver's selected slew rate
    def can_move(self) -> bool:
        return (self.device, "TELESCOPE_MOTION_NS") in self.client.props

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        if self.blocked:
            raise MountError("Moves blocked by emergency stop")
        rates = self.client.props.get((self.device, "TELESCOPE_SLEW_RATE"))
        if rates and rates["values"]:
            # pick the switch whose name or label number is closest to the requested rate
            def value(name: str) -> float:
                digits = "".join(ch for ch in name if ch.isdigit() or ch == ".")
                try:
                    return float(digits)
                except ValueError:
                    return 1.0
            names = list(rates["values"])
            best = min(names, key=lambda n: abs(math.log(max(value(n), 0.1) / max(rate_sidereal, 0.1))))
            self.client.set_switch(self.device, "TELESCOPE_SLEW_RATE", [best], [n for n in names if n != best])
        if direction in (Direction.NORTH, Direction.SOUTH):
            on = "MOTION_NORTH" if direction == Direction.NORTH else "MOTION_SOUTH"
            off = "MOTION_SOUTH" if direction == Direction.NORTH else "MOTION_NORTH"
            self.client.set_switch(self.device, "TELESCOPE_MOTION_NS", [on], [off])
        else:
            on = "MOTION_EAST" if direction == Direction.EAST else "MOTION_WEST"
            off = "MOTION_WEST" if direction == Direction.EAST else "MOTION_EAST"
            self.client.set_switch(self.device, "TELESCOPE_MOTION_WE", [on], [off])

    def stop_move(self) -> None:
        self.client.set_switch(self.device, "TELESCOPE_MOTION_NS", [], ["MOTION_NORTH", "MOTION_SOUTH"])
        self.client.set_switch(self.device, "TELESCOPE_MOTION_WE", [], ["MOTION_EAST", "MOTION_WEST"])

    # GoTo: EQUATORIAL_EOD_COORD is RA (hours) and Dec of the date (JNow)
    def _number(self, prop: str) -> dict | None:
        p = self.client.props.get((self.device, prop))
        return dict(p["values"]) if p else None

    def can_goto(self) -> bool:
        return (self.device, "EQUATORIAL_EOD_COORD") in self.client.props

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        if not self.can_goto():
            raise MountError("This INDI mount has no EQUATORIAL_EOD_COORD property")
        park = self.client.props.get((self.device, "TELESCOPE_PARK"))
        if park and park["values"].get("PARK") == "On":
            raise MountError("The mount is parked: unpark it first")
        if (self.device, "ON_COORD_SET") in self.client.props:
            self.client.set_switch(self.device, "ON_COORD_SET", ["TRACK"], ["SLEW", "SYNC"])
        self.client.set_number(self.device, "EQUATORIAL_EOD_COORD",
                               {"RA": (ra_deg % 360.0) / 15.0, "DEC": dec_deg})
        self._slew_sent = time.monotonic()

    _slew_sent = 0.0

    def can_sync(self) -> bool:
        p = self.client.props.get((self.device, "ON_COORD_SET"))
        return bool(p and "SYNC" in p["values"]) and self.can_goto()

    def sync_to(self, ra_deg: float, dec_deg: float) -> None:
        if not self.can_sync():
            raise MountError("This INDI mount cannot sync")
        self.client.set_switch(self.device, "ON_COORD_SET", ["SYNC"], ["SLEW", "TRACK"])
        self.client.set_number(self.device, "EQUATORIAL_EOD_COORD",
                               {"RA": (ra_deg % 360.0) / 15.0, "DEC": dec_deg})
        self.client.set_switch(self.device, "ON_COORD_SET", ["TRACK"], ["SLEW", "SYNC"])

    def is_slewing(self) -> bool:
        # the driver needs a moment to report Busy after the request
        if time.monotonic() - self._slew_sent < 1.0:
            return True
        return self.client.state(self.device, "EQUATORIAL_EOD_COORD") == "Busy"

    def position(self) -> tuple[float, float] | None:
        v = self._number("EQUATORIAL_EOD_COORD")
        try:
            return float(v["RA"]) * 15.0, float(v["DEC"])
        except (TypeError, KeyError, ValueError):
            return None

    def site(self) -> tuple[float, float] | None:
        v = self._number("GEOGRAPHIC_COORD")
        try:
            lon = float(v["LONG"])
            return float(v["LAT"]), (lon + 180.0) % 360.0 - 180.0
        except (TypeError, KeyError, ValueError):
            return None
