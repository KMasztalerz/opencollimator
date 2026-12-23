"""Mount calibration and automatic star recentring.

Turning a collimation screw tilts a mirror, which also moves the star across
the sensor. In AUTOMATIC mode the mount is pulsed to bring the star back to
its reference position, so the user can keep adjusting without chasing the
star by hand.

The controller is a small state machine fed with star positions; it is pure
Python so it can be tested without hardware.
"""
from __future__ import annotations

import enum
import math
from dataclasses import dataclass

import numpy as np

from ..drivers.mount.base import Direction, Mount


class State(enum.Enum):
    IDLE = "idle"
    CAL_RA_OUT = "calibrating RA"
    CAL_RA_BACK = "returning RA"
    CAL_DEC_OUT = "calibrating Dec"
    CAL_DEC_BACK = "returning Dec"
    GUIDING = "guiding"
    STOPPED = "stopped"


@dataclass
class Calibration:
    ra_px_per_ms: tuple[float, float]  # star motion on the sensor for an EAST pulse
    dec_px_per_ms: tuple[float, float]  # star motion for a NORTH pulse

    @property
    def matrix(self) -> np.ndarray:
        return np.array([[self.ra_px_per_ms[0], self.dec_px_per_ms[0]],
                         [self.ra_px_per_ms[1], self.dec_px_per_ms[1]]], dtype=float)

    @property
    def orthogonality_error_deg(self) -> float:
        a = math.degrees(math.atan2(self.ra_px_per_ms[1], self.ra_px_per_ms[0]))
        b = math.degrees(math.atan2(self.dec_px_per_ms[1], self.dec_px_per_ms[0]))
        d = (b - a) % 360
        return abs(min(abs(d - 90), abs(d - 270)))

    def to_dict(self) -> dict:
        return {"ra": list(self.ra_px_per_ms), "dec": list(self.dec_px_per_ms)}

    @classmethod
    def from_dict(cls, d: dict | None) -> Calibration | None:
        if not d:
            return None
        return cls(tuple(d["ra"]), tuple(d["dec"]))

    def pulses_for(self, dx: float, dy: float) -> tuple[float, float]:
        """Pulse lengths (ms, signed: +East/+North) that move the star by (dx, dy) px."""
        try:
            ra, dec = np.linalg.solve(self.matrix, np.array([dx, dy], dtype=float))
        except np.linalg.LinAlgError:
            return 0.0, 0.0
        return float(ra), float(dec)


class RecenterController:
    def __init__(self, mount: Mount | None = None, log=print):
        self.mount = mount
        self.log = log
        self.state = State.IDLE
        self.calibration: Calibration | None = None
        self.target: tuple[float, float] | None = None
        self.tolerance_px = 8.0
        self.max_pulse_ms = 2000
        self.aggressiveness = 0.7
        self.settle_s = 0.8
        self.average_s = 0.6
        self.cal_pulse_ms = 1000
        self.cal_target_px = 25.0
        self._wait_until = 0.0
        self._samples: list[tuple[float, float]] = []
        self._origin: tuple[float, float] | None = None
        self._ra_vec: tuple[float, float] | None = None
        self._cal_attempt = 0
        self.last_correction: tuple[float, float] | None = None
        # an error larger than this (px) is not trusted: guiding pauses instead of sending a long pulse
        self.max_error_px: float | None = None
        self.paused = False  # set when guiding stopped itself; the UI switches back to Manual
        self.lost_timeout_s = 20.0  # calibration gives up after this long without a star
        self._last_seen = 0.0

    # --- control ---------------------------------------------------------
    def start_calibration(self, now: float) -> None:
        if self.mount is None:
            raise RuntimeError("Connect a mount first")
        self.state = State.CAL_RA_OUT
        self._origin = None
        self._samples = []
        self._cal_attempt = 0
        self._wait_until = now
        self._last_seen = now
        self.paused = False
        self.log(f"Calibration started ({self.cal_pulse_ms} ms pulses)")

    def start_guiding(self, target: tuple[float, float] | None, now: float) -> None:
        if self.calibration is None:
            raise RuntimeError("Calibrate the mount first")
        self.target = target
        self.state = State.GUIDING
        self.paused = False
        self._samples = []
        self._wait_until = now
        self.log("Recentring ON")

    def stop(self) -> None:
        if self.state != State.IDLE:
            self.log("Guiding OFF")
        self.state = State.IDLE
        self._samples = []

    def frame_changed(self, fx: float, fy: float, now: float) -> None:
        """The frame geometry changed (binning or ROI). Scale the reference and calibration with a
        pure binning change; otherwise forget the reference so it is locked again on the next frames."""
        self._samples = []
        self._wait_until = now + self.settle_s
        self.last_correction = None
        if abs(fx - fy) < 0.02 * max(fx, fy) and fx > 0:
            if self.target is not None:
                self.target = (self.target[0] * fx, self.target[1] * fy)
            if self.calibration is not None:
                c = self.calibration
                self.calibration = Calibration((c.ra_px_per_ms[0] * fx, c.ra_px_per_ms[1] * fy),
                                               (c.dec_px_per_ms[0] * fx, c.dec_px_per_ms[1] * fy))
            self.log(f"Frame size changed by {fx:g}×: reference and calibration rescaled")
        elif self.target is not None:
            self.target = None
            self.log("Frame size changed: the recentring reference will be locked again")
        if self.state not in (State.IDLE, State.STOPPED, State.GUIDING):
            self.state = State.IDLE
            self.paused = True
            self.log("Calibration interrupted by the frame size change: start it again")

    # --- feed ------------------------------------------------------------
    def _collect(self, x: float, y: float, now: float) -> tuple[float, float] | None:
        """Gather positions for average_s after the settle time; return the mean when done."""
        if now < self._wait_until:
            return None
        if self.mount is not None and self.mount.is_pulse_guiding():
            self._wait_until = now + self.settle_s
            self._samples = []
            return None
        self._samples.append((x, y, now))
        if now - self._samples[0][2] < self.average_s:
            return None
        xs = [s[0] for s in self._samples]
        ys = [s[1] for s in self._samples]
        self._samples = []
        return float(np.median(xs)), float(np.median(ys))

    def _pulse(self, d: Direction, ms: float, now: float) -> None:
        ms = int(min(self.max_pulse_ms if self.state == State.GUIDING else 10_000, abs(ms)))
        if ms <= 0:
            return
        self.mount.pulse(d, ms)
        self._wait_until = now + ms / 1000.0 + self.settle_s

    def update(self, star: tuple[float, float] | None, now: float) -> None:
        if self.state in (State.IDLE, State.STOPPED) or self.mount is None:
            return
        if star is None:
            calibrating = self.state not in (State.GUIDING,)
            if calibrating and now - self._last_seen > self.lost_timeout_s + self.cal_pulse_ms / 1000.0:
                self.log(f"Calibration stopped: no star for {self.lost_timeout_s:.0f} s")
                self.state = State.IDLE
                self.paused = True
                self._samples = []
            return
        self._last_seen = now
        pos = self._collect(star[0], star[1], now)
        if pos is None:
            return
        s = self.state
        if s == State.CAL_RA_OUT:
            if self._origin is None:
                self._origin = pos
                self._pulse(Direction.EAST, self.cal_pulse_ms, now)
                return
            v = (pos[0] - self._origin[0], pos[1] - self._origin[1])
            moved = math.hypot(*v)
            if moved < self.cal_target_px * 0.4 and self._cal_attempt < 3:
                # too little motion: lengthen the pulse and try again
                self._cal_attempt += 1
                self.cal_pulse_ms = int(self.cal_pulse_ms * 2.5)
                self.log(f"Star moved {moved:.1f} px, retrying with {self.cal_pulse_ms} ms")
                self._origin = pos
                self._pulse(Direction.EAST, self.cal_pulse_ms, now)
                return
            if moved < 3:
                self.log("Calibration failed: the star did not move. Check the mount connection and guide rate.")
                self.state = State.IDLE
                return
            self._ra_vec = (v[0] / self.cal_pulse_ms, v[1] / self.cal_pulse_ms)
            self.log(f"RA: {moved:.1f} px in {self.cal_pulse_ms} ms")
            self.state = State.CAL_RA_BACK
            self._pulse(Direction.WEST, self.cal_pulse_ms, now)
        elif s == State.CAL_RA_BACK:
            self._origin = pos
            self.state = State.CAL_DEC_OUT
            self._pulse(Direction.NORTH, self.cal_pulse_ms, now)
        elif s == State.CAL_DEC_OUT:
            v = (pos[0] - self._origin[0], pos[1] - self._origin[1])
            moved = math.hypot(*v)
            if moved < 3:
                self.log("Calibration failed: no Dec motion (Dec backlash or guiding disabled?)")
                self.state = State.IDLE
                return
            dec = (v[0] / self.cal_pulse_ms, v[1] / self.cal_pulse_ms)
            self.calibration = Calibration(self._ra_vec, dec)
            self.log(f"Dec: {moved:.1f} px in {self.cal_pulse_ms} ms; axes "
                     f"{90 - self.calibration.orthogonality_error_deg:.0f}° apart")
            self.state = State.CAL_DEC_BACK
            self._pulse(Direction.SOUTH, self.cal_pulse_ms, now)
        elif s == State.CAL_DEC_BACK:
            self.log("Calibration complete")
            self.state = State.IDLE
        elif s == State.GUIDING:
            if self.target is None:
                self.target = pos
                self.log(f"Reference position locked at ({pos[0]:.0f}, {pos[1]:.0f})")
                return
            dx, dy = self.target[0] - pos[0], self.target[1] - pos[1]
            err = math.hypot(dx, dy)
            if self.max_error_px is not None and err > self.max_error_px:
                self.log(f"Recentring paused: the star is {err:.0f} px from the reference, too far to "
                         "trust. Check the star, then switch Auto-centre on again.")
                self.state = State.IDLE
                self.paused = True
                self.last_correction = None
                return
            if err <= self.tolerance_px:
                self.last_correction = None
                return
            ra, dec = self.calibration.pulses_for(dx * self.aggressiveness, dy * self.aggressiveness)
            self.last_correction = (ra, dec)
            self.log(f"Recentring: error {err:.1f} px -> RA {ra:+.0f} ms, Dec {dec:+.0f} ms")
            # one axis per cycle keeps the mount's pulse queue simple
            if abs(ra) >= abs(dec):
                self._pulse(Direction.EAST if ra > 0 else Direction.WEST, ra, now)
            else:
                self._pulse(Direction.NORTH if dec > 0 else Direction.SOUTH, dec, now)

    def emergency_stop(self) -> None:
        self.state = State.STOPPED
        if self.mount is not None:
            self.mount.emergency_stop()
        self.log("Emergency stop: recentring is off, no more pulses will be sent. One already sent may still finish")

    def release(self) -> None:
        if self.mount is not None:
            self.mount.release()
        if self.state == State.STOPPED:
            self.state = State.IDLE
        self.state = State.IDLE
        self.log("Emergency stop released")
