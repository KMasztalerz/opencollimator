"""ASCOM Alpaca telescope (any platform)."""
from __future__ import annotations

from ..alpaca import AlpacaDevice
from .base import Direction, Mount, MountError


class AlpacaMount(Mount):
    driver_name = "ASCOM Alpaca"

    def __init__(self, address: str, number: int = 0):
        super().__init__()
        self.dev = AlpacaDevice(address, "telescope", number)

    def connect(self) -> str:
        self.dev.put("connected", Connected=True)
        if not self.dev.get("canpulseguide"):
            raise MountError("This mount cannot pulse guide")
        try:
            self._goto = bool(self.dev.get("canslewasync"))
            self.equinox = "j2000" if int(self.dev.get("equatorialsystem")) == 2 else "jnow"
        except Exception:  # noqa: BLE001 - GoTo is optional
            self._goto = False
        return str(self.dev.get("name"))

    def disconnect(self) -> None:
        try:
            self.dev.put("connected", Connected=False)
        except Exception:  # noqa: BLE001
            pass

    def _pulse(self, direction: Direction, ms: int) -> None:
        self.dev.put("pulseguide", Direction=int(direction), Duration=int(ms))

    def is_pulse_guiding(self) -> bool:
        try:
            return bool(self.dev.get("ispulseguiding"))
        except Exception:  # noqa: BLE001
            return False

    def abort(self) -> None:
        self.dev.put("abortslew")

    _goto = False

    def can_move(self) -> bool:
        try:
            return bool(self.dev.get("canmoveaxis", Axis=0) and self.dev.get("canmoveaxis", Axis=1))
        except Exception:  # noqa: BLE001
            return False

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        if self.blocked:
            raise MountError("Moves blocked by emergency stop")
        deg_s = rate_sidereal * 15.041 / 3600.0
        axis = 0 if direction in (Direction.EAST, Direction.WEST) else 1
        sign = 1 if direction in (Direction.EAST, Direction.NORTH) else -1
        self.dev.put("moveaxis", Axis=axis, Rate=sign * deg_s)

    def stop_move(self) -> None:
        for axis in (0, 1):
            try:
                self.dev.put("moveaxis", Axis=axis, Rate=0.0)
            except Exception:  # noqa: BLE001
                pass

    def can_goto(self) -> bool:
        return self._goto

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        if self.dev.get("atpark"):
            raise MountError("The mount is parked: unpark it first")
        if not self.dev.get("tracking"):
            self.dev.put("tracking", Tracking=True)
        self.dev.put("slewtocoordinatesasync", RightAscension=(ra_deg % 360.0) / 15.0, Declination=dec_deg)

    def can_sync(self) -> bool:
        try:
            return bool(self.dev.get("cansync"))
        except Exception:  # noqa: BLE001
            return False

    def sync_to(self, ra_deg: float, dec_deg: float) -> None:
        self.dev.put("synctocoordinates", RightAscension=(ra_deg % 360.0) / 15.0, Declination=dec_deg)

    def is_slewing(self) -> bool:
        return bool(self.dev.get("slewing"))

    def position(self) -> tuple[float, float] | None:
        try:
            return float(self.dev.get("rightascension")) * 15.0, float(self.dev.get("declination"))
        except Exception:  # noqa: BLE001
            return None

    def site(self) -> tuple[float, float] | None:
        try:
            return float(self.dev.get("sitelatitude")), float(self.dev.get("sitelongitude"))
        except Exception:  # noqa: BLE001
            return None
