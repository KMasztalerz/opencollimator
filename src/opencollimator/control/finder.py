"""Find a collimation star: GoTo a bright star, then spiral search until it is in the frame.

Collimation cameras see a tiny field (often 0.1° or less), so a GoTo from an
roughly aligned mount usually lands next to the star, not on it. The finder
slews to the star, waits for the mount to settle, looks at a few frames and,
if no star shows up, steps around it in a square spiral of overlapping fields.

With a plate solver set up, the first frame after the GoTo is solved (in a
worker thread). If the mount missed, it is synced to the solved position (or,
when it cannot sync, the GoTo target is shifted by the error) and the GoTo is
repeated, so the star usually lands in the field without a spiral search.

Driven by ``update(star_found, now, frame)`` once per analysed frame, like the
recentring controller, so it is easy to test.
"""
from __future__ import annotations

import enum
import math
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone

from ..astro import julian_date, offset_position, precess, separation_deg, spiral_offsets
from ..drivers.mount.base import Mount, MountError
from ..platesolve.base import PlateSolver, SolveHint, SolveResult


class FinderState(enum.Enum):
    IDLE = "idle"
    SLEWING = "slewing"
    SETTLING = "settling"
    SOLVING = "plate solving"
    LOOKING = "looking"
    FOUND = "star found"
    FAILED = "not found"
    STOPPED = "stopped"


class StarFinder:
    def __init__(self, mount: Mount | None = None, log: Callable[[str], None] = print):
        self.mount = mount
        self.log = log
        self.state = FinderState.IDLE
        self.settle_s = 1.5  # wait after a slew before judging frames (vibration, exposure in flight)
        self.look_frames = 3  # frames without a star before moving on
        self.found_frames = 2  # frames with a star needed to stop
        self.step_fov = 0.7  # search step as a share of the field (fields overlap by 30 %)
        self.rings = 3  # 3 rings = 7 × 7 fields
        self.target: tuple[float, float] | None = None  # in the mount's coordinates
        self.fov_deg = 0.1
        self.on_step: Callable[[], None] | None = None  # called before each new field (e.g. release a star lock)
        self._offsets: list[tuple[int, int]] = []
        self._i = 0
        self._t = 0.0
        self._seen = 0
        self._missed = 0
        self.last_error = ""
        # plate solving (optional)
        self.solver: PlateSolver | None = None
        self.arcsec_per_px = 1.0
        self.max_solves = 2  # solve-and-correct rounds per search
        self.solve_timeout_s = 60.0
        self.on_target_fov = 0.25  # solved centre this close to the target (share of the field) = on target
        self._solves = 0
        self._future: Future | None = None
        self._pool: ThreadPoolExecutor | None = None
        self.last_solve: SolveResult | None = None

    # --- control ------------------------------------------------------
    @property
    def active(self) -> bool:
        return self.state in (FinderState.SLEWING, FinderState.SETTLING, FinderState.SOLVING,
                              FinderState.LOOKING)

    @property
    def progress(self) -> str:
        n = len(self._offsets)
        if self.state in (FinderState.IDLE, FinderState.STOPPED):
            return ""
        if self.state == FinderState.FOUND:
            return "Star in the frame" + (f" (search field {self._i + 1})" if self._i else "")
        if self.state == FinderState.FAILED:
            return self.last_error or f"No star in {n} fields"
        where = "on target" if self._i == 0 else f"search field {self._i + 1} of {n}"
        return f"{self.state.value.capitalize()} · {where}"

    def start(self, ra_deg: float, dec_deg: float, fov_deg: float, now: float, search: bool = True) -> None:
        if self.mount is None:
            raise MountError("Connect a mount first")
        self.target = (ra_deg, dec_deg)
        self.fov_deg = max(fov_deg, 0.005)
        self._offsets = spiral_offsets(self.rings if search else 0)
        self._i = 0
        self._solves = 0
        self.last_solve = None
        self.last_error = ""
        self._goto(now)

    def stop(self) -> None:
        if self.active and self.mount is not None:
            try:
                self.mount.abort()
            except Exception as e:  # noqa: BLE001
                self.log(f"Mount: {e}")
        self._future = None  # a solve still running is ignored
        if self.state != FinderState.IDLE:
            self.state = FinderState.STOPPED

    def field_centre(self) -> tuple[float, float]:
        """Mount coordinates of the field being looked at now."""
        dx, dy = self._offsets[self._i]
        step = self.step_fov * self.fov_deg
        return offset_position(self.target[0], self.target[1], dx * step, dy * step)

    def _goto(self, now: float) -> None:
        ra, dec = self.field_centre()
        if self.on_step is not None:
            self.on_step()
        try:
            self.mount.slew_to(ra, dec)
        except Exception as e:  # noqa: BLE001
            self.last_error = f"Slew failed: {e}"
            self.log(self.last_error)
            self.state = FinderState.FAILED
            return
        if self._i:
            self.log(f"Find a star: search field {self._i + 1} of {len(self._offsets)}")
        self.state = FinderState.SLEWING
        self._t = now

    # --- plate solving -----------------------------------------------
    def _jd(self) -> float:
        return julian_date(datetime.now(timezone.utc))

    def _to_j2000(self, ra: float, dec: float) -> tuple[float, float]:
        if self.mount is None or self.mount.equinox == "j2000":
            return ra, dec
        pra, pdec = precess(ra, dec, self._jd())  # undo one step of precession: good to arcseconds
        return (2 * ra - pra) % 360.0, 2 * dec - pdec

    def _to_mount(self, ra: float, dec: float) -> tuple[float, float]:
        if self.mount is None or self.mount.equinox == "j2000":
            return ra, dec
        return precess(ra, dec, self._jd())

    def _start_solve(self, frame) -> None:
        ra, dec = self._to_j2000(*self.field_centre())
        hint = SolveHint(self.arcsec_per_px, ra, dec, radius_deg=5.0)
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="platesolve")
        self._future = self._pool.submit(self.solver.solve, frame, hint, self.solve_timeout_s)
        self._solves += 1
        self.state = FinderState.SOLVING
        self.log("Find a star: plate solving the field")

    def _solve_done(self, now: float) -> None:
        fut, self._future = self._future, None
        self.state = FinderState.LOOKING
        self._seen = self._missed = 0
        try:
            res = fut.result()
        except Exception as e:  # noqa: BLE001 - a failed solve falls back to the spiral search
            self._solves = self.max_solves
            self.log(f"Find a star: plate solve failed ({e}). Searching without it.")
            return
        if res is None:
            self._solves = self.max_solves
            self.log("Find a star: the field did not solve (too few stars?). Searching without it.")
            return
        self.last_solve = res
        sra, sdec = self._to_mount(res.ra_deg, res.dec_deg)
        cra, cdec = self.field_centre()
        miss = separation_deg(sra, sdec, cra, cdec)
        self.log(f"Find a star: solved {res.summary()}; the mount is {miss * 60:.1f}′ off")
        if miss <= self.on_target_fov * self.fov_deg:
            return
        try:
            if self.mount.can_sync():
                self.mount.sync_to(sra, sdec)
                self.log("Find a star: mount synced, going to the star again")
            else:
                # no sync: aim off by the error instead
                e = ((cra - sra + 180) % 360 - 180) * math.cos(math.radians(cdec))
                self.target = offset_position(self.target[0], self.target[1], e, cdec - sdec)
                self.log("Find a star: this mount cannot sync, correcting the GoTo target instead")
        except Exception as ex:  # noqa: BLE001
            self.log(f"Find a star: sync failed ({ex})")
            return
        self._goto(now)

    # --- per frame ----------------------------------------------------
    def update(self, star_found: bool, now: float, frame=None) -> None:
        if not self.active or self.mount is None:
            return
        if self.mount.blocked:
            self.state = FinderState.STOPPED
            return
        if self.state == FinderState.SOLVING:
            if self._future is not None and self._future.done():
                self._solve_done(now)
            return
        if self.state == FinderState.SLEWING:
            if not self.mount.is_slewing():
                self.state = FinderState.SETTLING
                self._t = now
            return
        if self.state == FinderState.SETTLING:
            if now - self._t >= self.settle_s:
                self.state = FinderState.LOOKING
                self._seen = self._missed = 0
            return
        # LOOKING
        if (not star_found and frame is not None and self.solver is not None
                and self._i == 0 and self._solves < self.max_solves and self._seen == 0 and self._missed == 0):
            self._start_solve(frame)
            return
        if star_found:
            self._seen += 1
            if self._seen >= self.found_frames:
                self.state = FinderState.FOUND
                self.log("Find a star: star is in the frame")
            return
        self._missed += 1
        if self._missed >= self.look_frames:
            self._i += 1
            if self._i >= len(self._offsets):
                self.state = FinderState.FAILED
                self.last_error = (f"No star in {len(self._offsets)} fields. Check the mount alignment, "
                                   "the focus (a very defocused star is faint) and the exposure.")
                self.log("Find a star: " + self.last_error)
                return
            self._goto(now)
