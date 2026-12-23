"""Use ASCOM / Alpaca *focuser* devices as collimation motors.

Many inexpensive stepper focusers (and DIY ones such as myFocuserPro) are
already ASCOM or Alpaca devices. Mounting one stepper per collimation screw,
coupled with a flexible shaft or belt, gives a motorised collimator with no
new driver. Select one focuser per screw.
"""
from __future__ import annotations

import sys

from ..alpaca import AlpacaDevice
from .base import Collimator, CollimatorError


class _FocuserAxis:
    def move_relative(self, steps: int) -> None: ...
    def is_moving(self) -> bool: ...
    def halt(self) -> None: ...
    def close(self) -> None: ...


class _AscomFocuser(_FocuserAxis):
    def __init__(self, prog_id: str):
        if sys.platform != "win32":
            raise CollimatorError("ASCOM COM drivers need Windows; use Alpaca focusers elsewhere")
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
        pythoncom.CoInitialize()
        self.f = win32com.client.Dispatch(prog_id)
        self.f.Connected = True
        self.name = str(self.f.Name)

    def move_relative(self, steps):
        if self.f.Absolute:
            target = int(self.f.Position) + steps
            target = max(0, min(int(self.f.MaxStep), target))
            self.f.Move(target)
        else:
            self.f.Move(steps)

    def is_moving(self):
        return bool(self.f.IsMoving)

    def halt(self):
        self.f.Halt()

    def close(self):
        self.f.Connected = False


class _AlpacaFocuser(_FocuserAxis):
    def __init__(self, address: str, number: int):
        self.d = AlpacaDevice(address, "focuser", number)
        self.d.put("connected", Connected=True)
        self.name = str(self.d.get("name"))
        self.absolute = bool(self.d.get("absolute"))
        self.max_step = int(self.d.get("maxstep"))

    def move_relative(self, steps):
        if self.absolute:
            target = max(0, min(self.max_step, int(self.d.get("position")) + steps))
            self.d.put("move", Position=target)
        else:
            self.d.put("move", Position=steps)

    def is_moving(self):
        return bool(self.d.get("ismoving"))

    def halt(self):
        self.d.put("halt")

    def close(self):
        self.d.put("connected", Connected=False)


class FocuserCollimator(Collimator):
    """kind: 'ascom' with ids = ProgIDs, or 'alpaca' with ids = device numbers on ``address``."""

    driver_name = "Focusers as screw motors"

    def __init__(self, kind: str, ids: list, address: str = ""):
        super().__init__()
        self.kind, self.ids, self.address = kind, ids, address
        self._axes: list[_FocuserAxis] = []

    def connect(self) -> str:
        if not self.ids:
            raise CollimatorError("Choose at least one focuser")
        for i in self.ids:
            self._axes.append(_AscomFocuser(i) if self.kind == "ascom" else _AlpacaFocuser(self.address, int(i)))
        self.axes = [f"Screw {n + 1} ({a.name})" for n, a in enumerate(self._axes)]
        return f"{len(self._axes)} focuser(s) as collimation motors"

    def disconnect(self) -> None:
        for a in self._axes:
            try:
                a.close()
            except Exception:  # noqa: BLE001
                pass
        self._axes = []

    def _move(self, axis: int, steps: int) -> None:
        self._axes[axis].move_relative(steps)

    def is_moving(self) -> bool:
        return any(a.is_moving() for a in self._axes)

    def abort(self) -> None:
        for a in self._axes:
            try:
                a.halt()
            except Exception:  # noqa: BLE001
                pass
