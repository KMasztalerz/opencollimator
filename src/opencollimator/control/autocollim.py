"""Closed-loop motorised collimation (experimental).

The controller needs only a defocused star and a set of motors. It does not
need to know the telescope design or which way the screws turn:

1. **Learn.** Each motor in turn is moved by ``probe_steps`` and the change in
   the shadow offset (dx, dy) is measured. That gives a 2×N *response matrix*
   J: offset change per step for every motor.
2. **Correct.** The move that cancels the current offset is the least-squares
   solution of ``J · steps = -offset`` (minimum norm when N > 2, so three
   screws share the work). It is scaled by ``gain`` and clipped to
   ``max_move`` steps per motor for safety.
3. **Settle and measure** (the mount recentring, if on, brings the star back),
   then repeat until ΔR stays under ``tolerance_px`` or ``max_iterations`` is
   reached. If an iteration makes things clearly worse, the response matrix is
   relearned once, then the run stops.

Like the recentring controller it is a pure state machine fed with
measurements, so it is testable without hardware.
"""
from __future__ import annotations

import enum
import math

import numpy as np

from ..drivers.collimator.base import Collimator, CollimatorError


class AState(enum.Enum):
    IDLE = "idle"
    BASELINE = "measuring baseline"
    PROBE = "learning motor response"
    CORRECT = "correcting"
    DONE = "collimated"
    FAILED = "stopped: not converging"
    STOPPED = "emergency stop"


class AutoCollimator:
    def __init__(self, motors: Collimator | None = None, log=print):
        self.motors = motors
        self.log = log
        self.state = AState.IDLE
        self.probe_steps = 200
        self.gain = 0.7
        self.max_move = 1500
        self.tolerance_px = 0.6
        # also done when ΔR is within this share of the ring radius (the app's "Collimated within"):
        # a fixed pixel tolerance can sit below the noise floor on big or faint rings
        self.tolerance_rel = 0.02
        self.ring_radius = 0.0  # set by the app from the measured ring
        self.max_iterations = 15
        self.settle_s = 1.5
        self.average_s = 1.5
        self.response: np.ndarray | None = None  # 2 x N, px per step
        self.iteration = 0
        self.history: list[float] = []
        self._wait_until = 0.0
        self._samples: list[tuple[float, float]] = []
        self._t0 = None
        self._axis = 0
        self._base: tuple[float, float] | None = None
        self._relearned = False
        self._fine_relearned = False
        self._learn_coarse = False
        self._last_coarse = False
        self.coarse = False
        self._ok_count = 0
        self.lost_timeout_s = 30.0  # give up after this long without a readable star
        self._last_reading: float | None = None
        self._base_coarse = False
        self._scale_retries = 0
        self._probe = self.probe_steps  # current probe; grows when the noise hides it
        self._reading_err = self._base_err = 0.0
        self._coarse_best: list[float] = []

    # ------------------------------------------------------------------
    def start(self, now: float, learn: bool | None = None) -> None:
        if self.motors is None:
            raise RuntimeError("Connect the collimation motors first")
        n = len(self.motors.axes)
        if n < 2:
            raise RuntimeError("At least two motors are needed to move the shadow in two directions")
        if learn is None:
            learn = self.response is None or self.response.shape[1] != n
        self.iteration = 0
        self.history = []
        self._last_reading = None
        self._scale_retries = 0
        self._probe = self.probe_steps
        self._coarse_best = []
        if not self.motors.journal:
            self.motors.reset_session()
        self._relearned = False
        self._fine_relearned = False
        self._learn_coarse = False
        self._last_coarse = False
        self.coarse = False
        self._ok_count = 0
        self._begin(AState.BASELINE if learn else AState.CORRECT, now)
        if learn:
            self.response = np.zeros((2, n))
            self._axis = 0
        self.log(f"Auto-collimation started ({'learning' if learn else 'using learned'} motor response)")

    def stop(self) -> None:
        if self.state not in (AState.IDLE, AState.DONE, AState.FAILED):
            self.log("Auto-collimation stopped")
        if self.motors is not None and self.state in (AState.PROBE, AState.CORRECT, AState.BASELINE):
            try:
                self.motors.abort()
            except Exception:  # noqa: BLE001
                pass
        self.state = AState.IDLE

    def emergency_stop(self) -> None:
        self.state = AState.STOPPED
        if self.motors is not None:
            self.motors.emergency_stop()

    def release(self) -> None:
        if self.motors is not None:
            self.motors.release()
        self.state = AState.IDLE

    @property
    def active(self) -> bool:
        return self.state in (AState.BASELINE, AState.PROBE, AState.CORRECT)

    # ------------------------------------------------------------------
    def _begin(self, state: AState, now: float, wait: float = 0.0) -> None:
        self.state = state
        self._wait_until = now + wait
        self._samples = []
        self._t0 = None

    def _collect(self, offset: tuple[float, float] | None, now: float, coarse: bool = False):
        if now < self._wait_until:
            return None
        if self.motors.is_moving():
            self._wait_until = now + self.settle_s
            self._samples = []
            self._t0 = None
            return None
        if offset is None:
            return None
        if self._t0 is None:
            self._t0 = now
        self._samples.append((offset[0], offset[1], 1.0 if coarse else 0.0))
        if now - self._t0 < self.average_s or len(self._samples) < 3:
            return None
        a = np.array(self._samples)
        self._samples, self._t0 = [], None
        self.coarse = bool(a[:, 2].mean() > 0.5)
        a = a[a[:, 2] == (1.0 if self.coarse else 0.0)]  # never average readings on two scales
        # uncertainty of the median, for judging whether a probe did anything
        self._reading_err = 1.25 * float(np.hypot(*a[:, :2].std(axis=0))) / math.sqrt(len(a))
        return float(np.median(a[:, 0])), float(np.median(a[:, 1]))

    def _move_all(self, steps: np.ndarray, now: float, reason: str) -> None:
        for i, s in enumerate(steps):
            if int(round(s)):
                self.motors.move(i, int(round(s)), reason)
        self._wait_until = now + 0.2 + self.settle_s

    def update(self, offset: tuple[float, float] | None, now: float, coarse: bool = False) -> None:
        """``_update``, but a refused or failed motor move ends the session instead of reaching the caller."""
        try:
            self._update(offset, now, coarse)
        except CollimatorError as e:
            self.log(f"Stopped: {e}")
            self.state = AState.FAILED

    def _update(self, offset: tuple[float, float] | None, now: float, coarse: bool = False) -> None:
        """Feed the raw shadow offset (inner minus outer centre, px) of a valid defocused star.

        ``coarse``: the star is too lopsided for a shadow fit (a large collimation error) and the offset is
        the ring's brightness asymmetry instead. It points the right way but on another scale, so while it
        lasts the loop takes half-size steps and never declares success, and a response learned on coarse
        readings is learned again once real shadow offsets come back.
        """
        if not self.active or self.motors is None:
            return
        if offset is not None or self._last_reading is None:
            self._last_reading = now
        elif now - self._last_reading > self.lost_timeout_s:
            self.log(f"Stopped: no readable star for {self.lost_timeout_s:.0f} s. Motors are where the last "
                     "correction left them; Return to start undoes all moves.")
            self.state = AState.FAILED
            return
        m = self._collect(offset, now, coarse)
        if m is None:
            return
        st = self.state
        if st in (AState.BASELINE, AState.PROBE):
            if self._axis == 0 and st == AState.BASELINE:
                self._learn_coarse = self.coarse
        elif st == AState.CORRECT and self._learn_coarse and not self.coarse and not self._fine_relearned:
            self.log("Shadow offsets are back (error now small): learning the motor response again for "
                     "the fine steps")
            self._fine_relearned = True
            self._learn_coarse = False
            self.response = np.zeros_like(self.response)
            self._axis = 0
            self.history = []
            self._begin(AState.BASELINE, now)
            return
        if st == AState.BASELINE:
            self._base = m
            self._base_coarse = self.coarse
            self._base_err = self._reading_err
            self.motors.move(self._axis, self._probe,
                             f"probe: offset {m[0]:+.2f},{m[1]:+.2f} px")
            self._begin(AState.PROBE, now, 0.2 + self.settle_s)
        elif st == AState.PROBE and self.coarse != self._base_coarse and self._scale_retries < 4:
            # the probe moved the star across the limit between coarse and fine readings: the difference
            # would mix two scales and could even learn the motor backwards
            self._scale_retries += 1
            self.motors.move(self._axis, -self._probe, "undo probe: the kind of reading changed")
            self._begin(AState.BASELINE, now, 0.2 + self.settle_s)
        elif st == AState.PROBE:
            moved = np.array(m) - np.array(self._base)
            if (math.hypot(*moved) < 5.0 * math.hypot(self._reading_err, self._base_err)
                    and 2 * self._probe <= min(4 * self.probe_steps, self.max_move)):
                # lost in the noise: a response learned from this could point anywhere
                self.motors.move(self._axis, -self._probe, "undo probe: too small to see")
                self._probe *= 2
                self.log(f"{self.motors.axes[self._axis]}: the probe was lost in the noise, trying "
                         f"{self._probe} steps")
                self._begin(AState.BASELINE, now, 0.2 + self.settle_s)
                return
            d = moved / self._probe
            self.response[:, self._axis] = d
            self.log(f"{self.motors.axes[self._axis]}: {math.hypot(*d) * 1000:.2f} px per 1000 steps")
            # undo the probe so learning does not change collimation
            self.motors.move(self._axis, -self._probe, f"undo probe: offset {m[0]:+.2f},{m[1]:+.2f} px")
            self._axis += 1
            if self._axis < len(self.motors.axes):
                self._begin(AState.BASELINE, now, 0.2 + self.settle_s)
                return
            if np.linalg.matrix_rank(self.response, tol=1e-6) < 2:
                self.log("Motor response is too small or the motors all act the same way: "
                         "increase the probe steps or check the couplings")
                self.state = AState.FAILED
                return
            self._begin(AState.CORRECT, now, 0.2 + self.settle_s)
        elif st == AState.CORRECT:
            dr = math.hypot(*m)
            if self.coarse != self._last_coarse:
                self.history = []  # different scales: do not compare across the switch
            self._last_coarse = self.coarse
            self.history.append(dr)
            if not self.coarse and dr <= max(self.tolerance_px, self.tolerance_rel * self.ring_radius):
                self._ok_count += 1
                if self._ok_count >= 2:
                    self.log(f"Collimated: ΔR {dr:.2f} px after {self.iteration} corrections")
                    self.state = AState.DONE
                    return
                self._begin(AState.CORRECT, now)
                return
            self._ok_count = 0
            # close to the goal, seeing alone changes the reading by this much: that is not "worse"
            goal = max(self.tolerance_px, self.tolerance_rel * self.ring_radius)
            if len(self.history) >= 2 and dr > max(1.3 * self.history[-2] + 0.3, 0.0 if self.coarse else 2.0 * goal):
                if not self._relearned:
                    self.log("Correction made things worse: relearning the motor response")
                    self._relearned = True
                    self.response = np.zeros_like(self.response)
                    self._axis = 0
                    self._begin(AState.BASELINE, now)
                    return
                self.log("Still diverging after relearning: stopping")
                self.state = AState.FAILED
                return
            if self.coarse:
                self._coarse_best.append(dr)
                if len(self._coarse_best) > 4 and min(self._coarse_best[-3:]) > 0.85 * self._coarse_best[0]:
                    self.log("Stopped: the error is too large to judge progress. Return to start, bring the "
                             "shadow roughly to the middle by hand, then try again")
                    self.state = AState.FAILED
                    return
            else:
                self._coarse_best = []
            if self.iteration >= self.max_iterations:
                self.log(f"Stopped after {self.iteration} corrections, ΔR {dr:.2f} px")
                self.state = AState.FAILED
                return
            steps = -np.linalg.pinv(self.response) @ np.array(m) * self.gain
            limit = self.max_move
            if self.coarse:  # direction is right, size is not: go half way and look again
                steps *= 0.5
                limit = self.max_move / 2
            # shorten all motors alike: clipping them one by one would turn the direction
            steps = steps * min(1.0, limit / max(float(np.max(np.abs(steps))), 1e-9))
            self.iteration += 1
            self.log(f"Iteration {self.iteration}: ΔR {dr:.2f} px -> moves "
                     + ", ".join(f"{s:+.0f}" for s in steps))
            self._move_all(steps, now, f"iteration {self.iteration}: offset {m[0]:+.2f},{m[1]:+.2f} px, "
                                       f"ΔR {dr:.2f} px")
