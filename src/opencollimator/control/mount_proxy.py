"""Runs every call to a mount driver on one dedicated thread.

ASCOM COM objects must be used from the thread that created them, and some
drivers block in PulseGuide until the pulse ends. Running the driver on its
own thread keeps the interface responsive. Emergency stop flags the proxy
immediately, so no queued or new pulse is sent, then asks the driver to abort.
"""
from __future__ import annotations

import concurrent.futures as cf
import threading
import time
from collections.abc import Callable

from ..drivers.mount.base import Direction, Mount, MountError


class MountProxy(Mount):
    def __init__(self, factory: Callable[[], Mount], log=print):
        super().__init__()
        self.driver_name = "proxy"
        self._factory = factory
        self._pool = cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="mount")
        self._mount: Mount | None = None
        self._busy_until = 0.0
        self._pending = 0
        self._plock = threading.Lock()
        self.log = log

    def _call(self, fn, *a):
        return self._pool.submit(fn, *a)

    def connect(self) -> str:
        def do():
            self._mount = self._factory()
            return self._mount.connect()
        return self._call(do).result(timeout=30)

    def disconnect(self) -> None:
        if self._mount is not None:
            m = self._mount
            self._call(m.disconnect)
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._mount = None

    def _pulse(self, direction: Direction, ms: int) -> None:
        if self._mount is None:
            raise MountError("Mount not connected")
        with self._plock:
            self._pending += 1
            self._busy_until = max(self._busy_until, time.monotonic()) + ms / 1000.0

        def do():
            try:
                if not self.blocked:
                    self._mount.pulse(direction, ms)
            except Exception as e:  # noqa: BLE001
                self.log(f"Mount: {e}")
            finally:
                with self._plock:
                    self._pending -= 1
        self._call(do)

    def is_pulse_guiding(self) -> bool:
        with self._plock:
            if self._pending > 0 or time.monotonic() < self._busy_until:
                return True
        return False

    def abort(self) -> None:
        if self._mount is not None:
            self._call(self._mount.abort)

    # --- hand-controller motion -------------------------------------------
    def can_move(self) -> bool:
        m = self._mount
        return bool(m is not None and self._call(m.can_move).result(timeout=10))

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        if self._mount is None:
            raise MountError("Mount not connected")
        if self.blocked:
            raise MountError("Moves blocked by emergency stop")
        f = self._call(self._mount.move, direction, rate_sidereal)
        f.add_done_callback(lambda fut: fut.exception() and self.log(f"Mount: {fut.exception()}"))

    def stop_move(self) -> None:
        m = self._mount
        if m is not None:
            # also stop directly: a move must never outlive the button, even if the queue is busy
            self._call(m.stop_move)

    # --- GoTo -------------------------------------------------------------
    _slewing = False
    _slew_poll = None
    _slew_started = 0.0

    def can_goto(self) -> bool:
        m = self._mount
        return bool(m is not None and self._call(m.can_goto).result(timeout=10))

    @property
    def equinox(self) -> str:  # type: ignore[override]
        return getattr(self._mount, "equinox", "jnow")

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        if self._mount is None:
            raise MountError("Mount not connected")
        if self.blocked:
            raise MountError("Slews blocked by emergency stop")
        self._call(self._mount.slew_to, ra_deg, dec_deg).result(timeout=30)
        self._slew_poll = None  # a poll queued before the slew would report the old state
        self._slewing = True
        self._slew_started = time.monotonic()

    def is_slewing(self) -> bool:
        """Never blocks: returns the last polled state and starts a new poll."""
        m = self._mount
        if m is None:
            return False
        f = self._slew_poll
        if f is not None and f.done():
            try:
                self._slewing = bool(f.result())
            except Exception as e:  # noqa: BLE001
                self.log(f"Mount: {e}")
                self._slewing = False
            self._slew_poll = None
        if self._slew_poll is None:
            self._slew_poll = self._call(m.is_slewing)
        # give the driver a moment to report the slew it was just asked for
        return self._slewing or time.monotonic() - self._slew_started < 1.0

    def position(self) -> tuple[float, float] | None:
        m = self._mount
        return None if m is None else self._call(m.position).result(timeout=10)

    def site(self) -> tuple[float, float] | None:
        m = self._mount
        return None if m is None else self._call(m.site).result(timeout=10)

    def emergency_stop(self) -> None:
        self._blocked.set()
        if self._mount is not None:
            self._mount._blocked.set()
            self._call(self._mount.stop_move)
            # abort from the worker thread; this runs after any pulse already in progress
            self._call(self._mount.emergency_stop)

    def release(self) -> None:
        super().release()
        if self._mount is not None:
            self._mount.release()
