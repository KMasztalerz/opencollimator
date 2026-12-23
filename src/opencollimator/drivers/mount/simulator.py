"""Simulated mount that moves the simulated star.

GoTo is simulated too: a long slew points the telescope at a new star with a
pointing error of about one field of view (like a mount that was not aligned
well), so the spiral search can be practised. Short slews (search steps) move
the field around that star.
"""
from __future__ import annotations

import math
import threading
import time

from ...simulation import SkyModel
from ..camera.simulator import shared_sky
from .base import Direction, Mount, MountError


class SimulatorMount(Mount):
    driver_name = "Simulator"
    equinox = "j2000"  # the simulated sky has no precession: catalogue coordinates as they are

    def __init__(self, sky: SkyModel | None = None, px_per_ms: float = 0.08,
                 camera_angle_deg: float = 25.0, realtime: bool = True,
                 goto_error_fov: float = 1.2, slew_deg_s: float = 4.0, site: tuple[float, float] = (52.0, 21.0)):
        super().__init__()
        self.sky = sky or shared_sky()
        self.px_per_ms = px_per_ms
        self.angle = math.radians(camera_angle_deg)
        self.realtime = realtime
        self._busy_until = 0.0
        self._lock = threading.Lock()
        self.goto_error_fov = goto_error_fov
        self.slew_deg_s = slew_deg_s
        self._site = site
        self._pos = (0.0, 0.0)
        self._pos_set = False
        self._star = None  # (ra, dec) of the simulated star after a GoTo, in mount coordinates
        self._target = None  # where that star really is (the GoTo target)
        self._slew_until = 0.0

    def connect(self) -> str:
        return "Simulated mount (pulse guiding)"

    def disconnect(self) -> None:
        pass

    def _vector(self, d: Direction) -> tuple[float, float]:
        ex, ey = math.cos(self.angle), math.sin(self.angle)  # RA axis on the sensor
        nx, ny = -ey, ex  # Dec axis
        return {Direction.EAST: (ex, ey), Direction.WEST: (-ex, -ey),
                Direction.NORTH: (nx, ny), Direction.SOUTH: (-nx, -ny)}[d]

    def _pulse(self, direction: Direction, ms: int) -> None:
        vx, vy = self._vector(direction)
        dist = self.px_per_ms * ms
        with self._lock:
            self._busy_until = time.monotonic() + ms / 1000.0
        if not self.realtime:
            self.sky.move_star(vx * dist, vy * dist)
            return

        def run():
            steps = max(1, ms // 20)
            for _ in range(steps):
                if self.blocked:
                    return
                self.sky.move_star(vx * dist / steps, vy * dist / steps)
                time.sleep(ms / 1000.0 / steps)
        threading.Thread(target=run, daemon=True).start()

    def is_pulse_guiding(self) -> bool:
        return time.monotonic() < self._busy_until

    def abort(self) -> None:
        with self._lock:
            self._busy_until = 0.0
            self._slew_until = 0.0
        self.stop_move()

    # --- hand-controller motion -------------------------------------------
    _move = None

    def can_move(self) -> bool:
        return True

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        if self.blocked:
            raise MountError("Moves blocked by emergency stop")
        self.stop_move()
        vx, vy = self._vector(direction)
        px_s = rate_sidereal * 15.041 / max(self.sky.arcsec_per_px, 1e-3)
        stop = threading.Event()
        self._move = stop

        def run():
            last = time.monotonic()
            speed = 0.0
            while not stop.is_set() and not self.blocked:
                time.sleep(0.02)
                now = time.monotonic()
                dt, last = now - last, now
                speed = min(px_s, speed + px_s * dt / 0.4)  # motors ramp up over about 0.4 s
                self.sky.move_star(vx * speed * dt, vy * speed * dt)
        threading.Thread(target=run, daemon=True).start()

    def stop_move(self) -> None:
        if self._move is not None:
            self._move.set()
            self._move = None

    # --- GoTo -------------------------------------------------------------
    def can_goto(self) -> bool:
        return True

    def site(self) -> tuple[float, float] | None:
        return self._site

    def position(self) -> tuple[float, float] | None:
        if not self._pos_set:
            from ...astro import julian_date, lst_deg
            from datetime import datetime, timezone
            # start pointing at the zenith
            self._pos = (lst_deg(julian_date(datetime.now(timezone.utc)), self._site[1]), self._site[0])
            self._pos_set = True
        return self._pos

    def is_slewing(self) -> bool:
        return time.monotonic() < self._slew_until

    def can_sync(self) -> bool:
        return True

    def _error_deg(self) -> tuple[float, float]:
        """GoTo error as (east, north) degrees: where the star shows in mount coordinates minus where it is."""
        if self._star is None or self._target is None:
            return 0.0, 0.0
        (sra, sdec), (tra, tdec) = self._star, self._target
        return ((sra - tra + 180) % 360 - 180) * math.cos(math.radians(tdec)), sdec - tdec

    def true_pointing(self) -> tuple[float, float]:
        """Where the simulated telescope really points (what a plate solve would report)."""
        from ...astro import offset_position
        e, n = self._error_deg()
        ra, dec = self.position()
        return offset_position(ra, dec, -e, -n)

    def sync_to(self, ra_deg: float, dec_deg: float) -> None:
        """After a sync, mount coordinates read (ra, dec) at the true pointing: the GoTo error is gone
        when the solve was right, and whatever the sync got wrong becomes the new error."""
        from ...astro import offset_position
        tra, tdec = self.true_pointing()
        if self._target is not None:
            e = ((ra_deg - tra + 180) % 360 - 180) * math.cos(math.radians(tdec))
            self._star = offset_position(self._target[0], self._target[1], e, dec_deg - tdec)
        self._pos = (ra_deg % 360.0, dec_deg)
        self._pos_set = True
        if self._star is not None:
            self._place_star()

    def _place_star(self) -> None:
        """Put the simulated star where it falls on the sensor for the current pointing."""
        from ...astro import separation_deg
        ra, dec = self._pos
        sra, sdec = self._star
        east = ((sra - ra + 180) % 360 - 180) * math.cos(math.radians(dec)) * 3600
        north = (sdec - dec) * 3600
        scale = max(self.sky.arcsec_per_px, 1e-3)
        ex, ey = self._vector(Direction.EAST)
        nx, ny = self._vector(Direction.NORTH)
        x = self.sky.width / 2 + (east * ex + north * nx) / scale
        y = self.sky.height / 2 + (east * ey + north * ny) / scale
        if separation_deg(ra, dec, sra, sdec) > 5:
            x, y = -10_000.0, -10_000.0
        with self.sky.lock:
            self.sky.star_x, self.sky.star_y = x, y

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        from ...astro import offset_position, separation_deg
        if self.blocked:
            raise MountError("Slews blocked by emergency stop")
        start = self.position()
        dist = separation_deg(*start, ra_deg, dec_deg)
        fov = max(self.sky.width, self.sky.height) * self.sky.arcsec_per_px / 3600.0
        if self._star is None or separation_deg(ra_deg, dec_deg, *self._star) > 3 * fov * (1 + self.goto_error_fov):
            # a new target: the mount lands near it, not on it
            a = float(self.sky.rng.uniform(0, 2 * math.pi))
            r = float(self.sky.rng.uniform(0.6, 1.0)) * self.goto_error_fov * fov
            self._star = offset_position(ra_deg, dec_deg, r * math.cos(a), r * math.sin(a))
            self._target = (ra_deg % 360.0, dec_deg)
        self._pos = (ra_deg % 360.0, dec_deg)
        self._pos_set = True
        try:
            self.sky.point_at(ra_deg % 360.0, dec_deg)  # real background stars around the new target
        except Exception:  # noqa: BLE001 - background stars are a nicety
            pass
        self._slew_until = time.monotonic() + (min(20.0, 0.5 + dist / self.slew_deg_s) if self.realtime else 0.0)
        if self.realtime:
            with self.sky.lock:
                self.sky.star_x, self.sky.star_y = -10_000.0, -10_000.0  # sky streaks past during the slew

            def land():
                time.sleep(max(0.0, self._slew_until - time.monotonic()))
                if not self.blocked:
                    self._place_star()
            threading.Thread(target=land, daemon=True).start()
        else:
            self._place_star()
