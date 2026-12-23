"""Common mount interface: pulse guiding, optional GoTo and emergency stop."""
from __future__ import annotations

import abc
import enum
import threading


class MountError(RuntimeError):
    pass


class Direction(enum.IntEnum):
    # same numbering as ASCOM GuideDirections / Alpaca
    NORTH = 0
    SOUTH = 1
    EAST = 2
    WEST = 3


# UI button -> direction. RA+ moves the scope east (towards increasing RA).
AXIS_BUTTONS = {
    "RA+": Direction.EAST,
    "RA-": Direction.WEST,
    "DEC+": Direction.NORTH,
    "DEC-": Direction.SOUTH,
}


class Mount(abc.ABC):
    driver_name = "mount"

    def __init__(self) -> None:
        self._blocked = threading.Event()  # set by emergency stop

    @abc.abstractmethod
    def connect(self) -> str:
        """Connect and return a description."""

    @abc.abstractmethod
    def disconnect(self) -> None: ...

    @abc.abstractmethod
    def _pulse(self, direction: Direction, ms: int) -> None: ...

    def pulse(self, direction: Direction, ms: int) -> None:
        if self._blocked.is_set():
            raise MountError("Pulses blocked by emergency stop")
        ms = int(max(1, min(ms, 10_000)))
        self._pulse(direction, ms)

    def is_pulse_guiding(self) -> bool:
        return False

    def abort(self) -> None:
        """Stop any motion the mount supports stopping (slews, moves)."""

    # --- hand-controller style motion (optional) ------------------------
    def can_move(self) -> bool:
        return False

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        """Start moving in a direction at a multiple of the sidereal rate, until stop_move()."""
        raise MountError("This mount driver cannot move continuously")

    def stop_move(self) -> None:
        """Stop a move() on both axes."""

    # --- GoTo (optional) ------------------------------------------------
    # Coordinates are degrees. ``equinox`` says which ones the mount takes:
    # "jnow" (equinox of the date, most mounts and INDI) or "j2000".
    equinox = "jnow"

    def can_goto(self) -> bool:
        return False

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        """Start a slew and return at once (poll ``is_slewing``)."""
        raise MountError("This mount driver cannot slew to coordinates")

    def is_slewing(self) -> bool:
        return False

    def can_sync(self) -> bool:
        """True when the mount can be told where it really points (after a plate solve)."""
        return False

    def sync_to(self, ra_deg: float, dec_deg: float) -> None:
        """Tell the mount it points at these coordinates (in ``equinox``), correcting later GoTos."""
        raise MountError("This mount driver cannot sync")

    def position(self) -> tuple[float, float] | None:
        """Current RA and Dec in degrees, or None when the mount does not report it."""
        return None

    def site(self) -> tuple[float, float] | None:
        """Latitude and east longitude in degrees, when the mount knows them."""
        return None

    def emergency_stop(self) -> None:
        self._blocked.set()
        for stop in (self.stop_move, self.abort):
            try:
                stop()
            except Exception:  # noqa: BLE001 - must never raise during an emergency
                pass

    def release(self) -> None:
        self._blocked.clear()

    @property
    def blocked(self) -> bool:
        return self._blocked.is_set()
