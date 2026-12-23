"""Motorised collimation actuators.

A *collimator* is any device that can turn the collimation screws (or push-pull
actuators, or a tip-tilt cell) by a relative number of steps. The interface is
deliberately minimal so new hardware only needs a few methods:

* ``connect()`` returns a description and fills ``axes`` (one name per motor)
* ``move(axis, steps)`` starts a relative move and returns immediately
* ``is_moving()`` tells when every motor has stopped
* ``abort()`` stops all motors now

Step sign convention: positive steps turn a screw clockwise seen from behind the
mirror. The closed-loop controller learns what each motor does to the image,
so the absolute direction and size of a step do not need to be known.
"""
from __future__ import annotations

import abc
import datetime as _dt
import threading
from dataclasses import dataclass


class CollimatorError(RuntimeError):
    pass


@dataclass
class MoveRecord:
    time: str
    axis: int
    steps: int
    executed: bool  # False in dry-run mode or when refused
    reason: str  # the measurement that triggered the move


class Collimator(abc.ABC):
    """Base class with the safety layer every driver gets for free.

    * ``max_step``: largest single move
    * ``max_session_travel``: total steps (absolute sum) one motor may move per session
    * ``travel_limit``: furthest a motor may be from where the session started
    * ``dry_run``: log the planned moves, move nothing
    * ``return_to_start()``: undo every move of the session
    * ``journal``: every move with the measurement that caused it
    """

    driver_name = "collimator"

    def __init__(self) -> None:
        self.axes: list[str] = []
        self.max_step = 2000
        self.max_session_travel = 20_000
        self.travel_limit = 5_000
        self.dry_run = False
        self.journal: list[MoveRecord] = []
        self._session_pos: list[int] = []
        self._session_travel: list[int] = []
        self._blocked = threading.Event()

    def reset_session(self) -> None:
        """Make the current motor positions the new session start."""
        self._session_pos = [0] * len(self.axes)
        self._session_travel = [0] * len(self.axes)

    @property
    def session_position(self) -> list[int]:
        return list(self._session_pos)

    @abc.abstractmethod
    def connect(self) -> str: ...

    @abc.abstractmethod
    def disconnect(self) -> None: ...

    @abc.abstractmethod
    def _move(self, axis: int, steps: int) -> None: ...

    @abc.abstractmethod
    def is_moving(self) -> bool: ...

    @abc.abstractmethod
    def abort(self) -> None: ...

    def move(self, axis: int, steps: int, reason: str = "manual") -> None:
        if len(self._session_pos) != len(self.axes):
            self.reset_session()
        stamp = _dt.datetime.now().isoformat(timespec="milliseconds")
        steps = int(steps)

        def refuse(msg: str):
            self.journal.append(MoveRecord(stamp, axis, steps, False, f"{reason} [refused: {msg}]"))
            raise CollimatorError(msg)

        if self._blocked.is_set():
            refuse("Motors blocked by emergency stop")
        if not 0 <= axis < len(self.axes):
            refuse(f"No motor {axis}")
        if abs(steps) > self.max_step:
            refuse(f"Move of {steps} steps exceeds the per-move limit of {self.max_step}")
        if abs(self._session_pos[axis] + steps) > self.travel_limit:
            refuse(f"{self.axes[axis]} would end {self._session_pos[axis] + steps:+d} steps from the start "
                   f"(limit ±{self.travel_limit})")
        if self._session_travel[axis] + abs(steps) > self.max_session_travel:
            refuse(f"{self.axes[axis]} reached its session travel limit of {self.max_session_travel} steps")
        if not steps:
            return
        if not self.dry_run:
            self._move(axis, steps)
        self._session_pos[axis] += steps
        self._session_travel[axis] += abs(steps)
        self.journal.append(MoveRecord(stamp, axis, steps, not self.dry_run, reason))

    def return_to_start(self) -> None:
        """Undo every move of this session (dry-run moves are only undone on paper)."""
        for axis, pos in enumerate(list(self._session_pos)):
            remaining = -pos
            while remaining:
                chunk = max(-self.max_step, min(self.max_step, remaining))
                if not self.dry_run:
                    self._move(axis, chunk)
                self._session_pos[axis] += chunk
                self.journal.append(MoveRecord(_dt.datetime.now().isoformat(timespec="milliseconds"),
                                               axis, chunk, not self.dry_run, "return to start"))
                remaining -= chunk

    def save_journal(self, path) -> None:
        import csv
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time", "motor", "steps", "executed", "reason"])
            for r in self.journal:
                w.writerow([r.time, self.axes[r.axis] if 0 <= r.axis < len(self.axes) else r.axis,
                            r.steps, int(r.executed), r.reason])

    def emergency_stop(self) -> None:
        self._blocked.set()
        try:
            self.abort()
        except Exception:  # noqa: BLE001
            pass

    def release(self) -> None:
        self._blocked.clear()

    @property
    def blocked(self) -> bool:
        return self._blocked.is_set()
