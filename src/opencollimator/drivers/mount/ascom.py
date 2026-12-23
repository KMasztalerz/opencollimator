"""ASCOM telescope through COM (Windows)."""
from __future__ import annotations

import sys

from .base import Direction, Mount, MountError


class AscomMount(Mount):
    driver_name = "ASCOM"

    def __init__(self, prog_id: str):
        super().__init__()
        self.prog_id = prog_id
        self.tel = None

    def connect(self) -> str:
        if sys.platform != "win32":
            raise MountError("ASCOM COM drivers need Windows. Use ASCOM Alpaca or LX200 on other systems.")
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        pythoncom.CoInitialize()
        self.tel = win32com.client.Dispatch(self.prog_id)
        self.tel.Connected = True
        if not self.tel.CanPulseGuide:
            raise MountError("This mount driver cannot pulse guide")
        try:
            self._goto = bool(self.tel.CanSlewAsync)
            self.equinox = "j2000" if int(self.tel.EquatorialSystem) == 2 else "jnow"
        except Exception:  # noqa: BLE001 - GoTo is optional
            self._goto = False
        return str(self.tel.Name)

    def disconnect(self) -> None:
        if self.tel is not None:
            try:
                self.tel.Connected = False
            except Exception:  # noqa: BLE001
                pass
            self.tel = None

    def _pulse(self, direction: Direction, ms: int) -> None:
        if self.tel is None:
            raise MountError("Mount not connected")
        self.tel.PulseGuide(int(direction), int(ms))

    def is_pulse_guiding(self) -> bool:
        try:
            return bool(self.tel.IsPulseGuiding)
        except Exception:  # noqa: BLE001
            return False

    def abort(self) -> None:
        if self.tel is not None:
            self.tel.AbortSlew()

    _goto = False

    def can_move(self) -> bool:
        try:
            return bool(self.tel.CanMoveAxis(0) and self.tel.CanMoveAxis(1))
        except Exception:  # noqa: BLE001
            return False

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        if self.blocked:
            raise MountError("Moves blocked by emergency stop")
        deg_s = rate_sidereal * 15.041 / 3600.0
        axis = 0 if direction in (Direction.EAST, Direction.WEST) else 1
        sign = 1 if direction in (Direction.EAST, Direction.NORTH) else -1
        self.tel.MoveAxis(axis, sign * deg_s)

    def stop_move(self) -> None:
        if self.tel is not None:
            for axis in (0, 1):
                try:
                    self.tel.MoveAxis(axis, 0.0)
                except Exception:  # noqa: BLE001
                    pass

    def can_goto(self) -> bool:
        return self._goto

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        if self.tel is None:
            raise MountError("Mount not connected")
        if self.tel.AtPark:
            raise MountError("The mount is parked: unpark it first")
        if not self.tel.Tracking:
            self.tel.Tracking = True
        self.tel.SlewToCoordinatesAsync((ra_deg % 360.0) / 15.0, dec_deg)

    def can_sync(self) -> bool:
        try:
            return bool(self.tel is not None and self.tel.CanSync)
        except Exception:  # noqa: BLE001
            return False

    def sync_to(self, ra_deg: float, dec_deg: float) -> None:
        if self.tel is None:
            raise MountError("Mount not connected")
        if not self.tel.Tracking:
            self.tel.Tracking = True  # ASCOM refuses a sync while not tracking
        self.tel.SyncToCoordinates((ra_deg % 360.0) / 15.0, dec_deg)

    def is_slewing(self) -> bool:
        return bool(self.tel is not None and self.tel.Slewing)

    def position(self) -> tuple[float, float] | None:
        try:
            return float(self.tel.RightAscension) * 15.0, float(self.tel.Declination)
        except Exception:  # noqa: BLE001
            return None

    def site(self) -> tuple[float, float] | None:
        try:
            return float(self.tel.SiteLatitude), float(self.tel.SiteLongitude)
        except Exception:  # noqa: BLE001
            return None
