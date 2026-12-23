"""Frame-by-frame analysis pipeline: find star, measure, smooth, stack."""
from __future__ import annotations

import dataclasses
import math
import time
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

from .donut import DonutResult, analyse_donut, lopsided_light, spread_index
from .histogram import HistogramStats, histogram
from .psf import PSFResult, measure_psf
from .stack import LiveStack
from .star import (
    Background,
    StarLocation,
    crop,
    estimate_background,
    find_star,
    flatten_background,
    remove_hot_pixels,
    rounded_background,
    to_float,
)
from .vibration import HalfLifeFilter, VectorFilter


@dataclass
class Measurement:
    t: float
    frame_index: int
    background: Background
    hist: HistogramStats
    star: StarLocation | None = None
    star_crop: np.ndarray | None = None
    crop_origin: tuple[int, int] = (0, 0)
    psf: PSFResult | None = None
    donut: DonutResult | None = None
    defocused: bool = False
    overexposed: bool = False  # the whole frame is (nearly) white
    saturated: bool = False  # the star itself has a clipped (saturated) area
    coarse: bool = False  # offset comes from the brightness asymmetry of a lopsided ring (large error)
    averaged: int = 1  # the ring was read from the mean of this many recent frames (poor seeing)
    # smoothed values
    offset_x: float = float("nan")
    offset_y: float = float("nan")
    centring_score: float = float("nan")
    fwhm_arcsec: float = float("nan")
    stability_pct: float | None = None
    # carried-over values
    last_valid_fwhm_arcsec: float = float("nan")
    last_defocused: DonutResult | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def delta_r(self) -> float:
        return math.hypot(self.offset_x, self.offset_y)


def _touches_edge(d: DonutResult, shape: tuple[int, ...], margin: float = 2.0) -> bool:
    o = d.outer
    r = max(o.r, o.major)
    return (o.x - r < margin or o.y - r < margin
            or o.x + r > shape[1] - 1 - margin or o.y + r > shape[0] - 1 - margin)


def _ring_half_needed(d: DonutResult | None, sx: float, sy: float) -> float:
    """Half-size of a crop centred on the star centroid (sx, sy) that holds the whole outer ring."""
    if d is None or d.outer.r <= 6:
        return 0.0
    o = d.outer
    return max(o.r, o.major) + max(abs(o.x - sx), abs(o.y - sy)) + 6.0


def _without_shadow(d: DonutResult) -> DonutResult:
    return dataclasses.replace(d, inner=None, offset_x=0.0, offset_y=0.0, obstruction=0.0,
                               centring_score=float("nan"), thin_side_deg=float("nan"), valid=False)


def _flat_disc(crop: np.ndarray, background: float) -> bool:
    """True for a flat-topped disc with a sharp edge (defocused star), False for a peaked star.

    Compares the radii of the areas above 10 %, 30 % and 50 % of the peak. A seeing
    blob (Gaussian or Moffat) widens steadily as the level drops (r10/r30 >= 1.24,
    r50/r30 <= 0.83); a defocused disc, even with Fresnel rings, keeps nearly the
    same radius down to its edge (real refractor stars: r10/r30 <= 1.17, r50/r30 >= 0.87).
    """
    img = cv2.GaussianBlur(np.asarray(crop, dtype=np.float32) - background, (0, 0), 1.5)
    peak = float(np.percentile(img, 99.9))
    if peak <= 0:
        return False
    a10, a30, a50 = (np.count_nonzero(img > f * peak) for f in (0.1, 0.3, 0.5))
    if a30 == 0:
        return False
    return math.sqrt(a10 / a30) < 1.2 and math.sqrt(a50 / a30) > 0.85


class Analyzer:
    """Stateful analysis of a stream of frames."""

    def __init__(self, max_adu: float = 255, arcsec_per_px: float = 1.0, half_life_s: float = 2.0):
        self.max_adu = max_adu
        self.arcsec_per_px = arcsec_per_px
        self.stack = LiveStack(128)
        self.offset_f = VectorFilter(half_life_s)
        self.index_f = HalfLifeFilter(half_life_s)
        self.fwhm_f = HalfLifeFilter(half_life_s)
        self.dr_f = HalfLifeFilter(half_life_s)
        self.dr_f.floor = 2.0  # px: a nearly collimated star should not look "unstable"
        self.selected: tuple[float, float] | None = None  # user-chosen star
        self.track_radius = 0.0
        self.last_star: StarLocation | None = None  # last star found while searching the whole view
        self.coarse_asymmetry = 0.12  # brightness asymmetry (fraction of R) that marks a large error
        self.min_ring_roundness = 0.90  # minor/major axis of the outer edge; real rings measure 0.93-1.0
        self.max_ring_jump = 0.15  # reject rings whose radius is this far (fraction) from the recent median
        self._ring_r: deque[float] = deque(maxlen=5)  # outer radii of the last rings (short: focusing changes them)
        self._ring_need: deque[float] = deque(maxlen=15)  # crop half-size the ring needed (lopsided rings)
        self._ring_half = 0.0
        self._star_r: deque[float] = deque(maxlen=15)  # star radii while tracking (sets a steady crop size)
        self._crop_t: deque[float] = deque(maxlen=16)  # times of the last stacked crops
        self._single: deque[tuple[float, float] | None] = deque(maxlen=10)  # last single-frame relative offsets
        self._steady: deque[tuple[float, float, float]] = deque(maxlen=400)  # (t, x, y) accepted relative offsets
        self._good_t: deque[float] = deque(maxlen=3)  # times of the last accepted readings
        self._was_coarse = False
        self._coarse_votes = 0  # frames in a row that ask for the other kind of reading
        self._spread: deque[float] = deque(maxlen=5)
        self._shadow_seen: deque[bool] = deque(maxlen=5)  # did the last frames show a secondary shadow?
        self.last_valid_fwhm = float("nan")
        self.last_defocused: DonutResult | None = None
        self.reference: DonutResult | None = None  # stored ring outline
        self.frame_index = 0
        # detection settings (exposed in the Detection panel)
        self.star_sigma = 5.0  # star must stand this many noise sigmas above the background
        self.ring_fraction = 0.30  # ring edge threshold, fraction of the ring brightness
        self.average_frames = 1  # average N frames before analysis (fainter stars, steadier rings)
        self.min_star_px = 1.0  # ignore objects whose half-brightness radius is smaller (hot pixels)
        self.min_fwhm_px = 1.0  # a PSF narrower than this is noise or a hot pixel, not a star
        self.max_focused_fwhm_arcsec = 15.0  # wider than any seeing: not an in-focus star
        self.average_window_s = 1.2  # in poor seeing the ring is read from the mean of the frames in this time
        self.max_hold_s = 5.0  # how long the last good values stay on screen while no ring can be trusted
        self.max_star_spread = 1.165  # spread_index below this: a disc or ring, not a focused star
        self.hot_pixel_filter = True  # replace isolated hot pixels before analysis and display
        self._avg: list[np.ndarray] = []
        self.clean: np.ndarray | None = None  # last analysed frame (after hot pixel removal/averaging)

    def set_half_life(self, s: float) -> None:
        self.offset_f.set_half_life(s)
        for f in (self.index_f, self.fwhm_f, self.dr_f):
            f.half_life_s = s

    def reset(self) -> None:
        self._ring_r.clear()
        self._star_r.clear()
        self._ring_need.clear()
        self._ring_half = 0.0
        self._shadow_seen.clear()
        self._crop_t.clear()
        self._single.clear()
        self._steady.clear()
        self._good_t.clear()
        self._spread.clear()
        self._was_coarse = False
        self._coarse_votes = 0
        self.stack.reset()
        self.offset_f.reset()
        for f in (self.index_f, self.fwhm_f, self.dr_f):
            f.reset()

    def _is_coma(self, d: DonutResult | None, shadow: bool) -> bool:
        """A lopsided ring from a big collimation error, as opposed to a hand, a dew shield or a
        caption in the way. Coma keeps the ring in one piece (roundness >= 0.5) and piles the light
        on the side the shadow moved to; a blocking object puts its dent anywhere."""
        if d is None or d.outer.r <= 6 or d.circularity < 0.5:
            return False
        if not shadow:
            # the shadow is squeezed against the rim and lost: ask for a clearer lopsided ring
            return d.asymmetry >= 1.6 * self.coarse_asymmetry
        if d.circularity >= self.min_ring_roundness or d.asymmetry < self.coarse_asymmetry:
            return False
        off = math.hypot(d.offset_x, d.offset_y)
        if off <= 0:
            return False
        cos = (d.offset_x * d.asymmetry_x + d.offset_y * d.asymmetry_y) / (off * d.asymmetry * d.outer.r)
        return cos >= 0.7

    def _hold(self, m: Measurement) -> None:
        """Keep showing the last good values for a while: this frame's ring is not to be trusted.

        Not a value from one or two lucky frames, though, and not for ever: with two overlapping stars or
        something blocking the light it would stay on screen as if it were still being measured.
        """
        self._steady.clear()  # and no "Collimated" on old readings
        if len(self._good_t) < 3 or m.t - self._good_t[-1] > self.max_hold_s:
            return
        if self.offset_f.fx.value is not None:
            m.offset_x, m.offset_y = self.offset_f.fx.value, self.offset_f.fy.value
            m.centring_score = self.index_f.value if self.index_f.value is not None else float("nan")
            m.stability_pct = self.dr_f.stability_pct

    def _contradicts(self, d: DonutResult) -> bool:
        off = d.delta_r
        if off < 0.05 * d.outer.r or d.asymmetry < 0.07:
            return False
        return d.offset_x * d.asymmetry_x + d.offset_y * d.asymmetry_y < 0

    def _wants_coarse(self, d: DonutResult | None, shadow: bool) -> bool:
        """Read this frame by its bright side? A shadow that is found and further off than the light is the
        better reading. Near the limit the choice would flip from frame to frame, between two scales, so it
        changes only after several frames agree."""
        want = self._is_coma(d, shadow) and not (shadow and d.delta_r >= d.asymmetry * d.outer.r)
        self._coarse_votes = self._coarse_votes + 1 if want != self._was_coarse else 0
        if not shadow or d is None:  # no choice: without a shadow only the bright side is left
            return want
        if self._coarse_votes and self._coarse_votes < 5 and (self._was_coarse or self._steady):
            return self._was_coarse and d.asymmetry > 0.5 * self.coarse_asymmetry
        return want

    def _scale_change(self, coarse: bool) -> None:
        """Coarse and real offsets are on different scales: never smooth one into the other."""
        if coarse != self._was_coarse:
            self._was_coarse = coarse
            self.offset_f.reset()
            self.index_f.reset()
            self.dr_f.reset()
        if coarse:
            self._steady.clear()

    def _coarse(self, m: Measurement, d: DonutResult, t: float) -> None:
        """Steer by the brightness asymmetry of a badly lopsided ring."""
        m.notes.append("Large collimation error: coarse reading from the bright side")
        m.defocused = True
        m.coarse = True
        self._scale_change(True)
        self.last_defocused = d
        m.last_defocused = d
        m.offset_x, m.offset_y = self.offset_f.update(d.asymmetry_x, d.asymmetry_y, t)
        m.centring_score = self.index_f.update(0.0, t)
        self.dr_f.update(math.hypot(d.asymmetry_x, d.asymmetry_y), t)
        self._good_t.append(t)
        m.stability_pct = self.dr_f.stability_pct

    def _folded_ring(self, img: np.ndarray, star: StarLocation, bg: Background, psf: PSFResult):
        """(crop, origin, donut) of a star whose ring is folded over by a very large collimation error, or None."""
        if psf.ellipticity < 0.2:  # an arc or a fan is never round
            return None
        half = int(min(512, max(64.0, 2.5 * psf.fwhm_px, 3.0 * star.radius)))
        c, x0, y0 = crop(img, star.x, star.y, half)
        found = lopsided_light(c, bg.level, bg.sigma)
        if found is None:
            return None
        dx, dy, outline = found
        if outline.r < max(20.0, 1.3 * star.radius) or math.hypot(dx, dy) < 0.2 * outline.r:
            return None
        return c, (x0, y0), DonutResult(outline, None, 0.0, 0.0, 0.0, outline.circularity, float("nan"), float("nan"),
                                        np.zeros(36), False, float("nan"), dx, dy)

    def _ring_jumped(self, r: float) -> bool:
        """True if this ring's radius is far from the median of the recent accepted rings."""
        if len(self._ring_r) < 3:
            return False
        med = float(np.median(self._ring_r))
        if abs(r - med) <= self.max_ring_jump * med:
            return False
        # count the rejected size too, so a real change of focus is accepted after a few frames
        self._ring_r.append(r)
        return True

    def forget_average(self) -> None:
        """The optics are being moved: do not mix frames from before and after."""
        self._crop_t.clear()
        self._single.clear()
        self._steady.clear()

    def _seeing_breaks_ring(self) -> bool:
        """The last single frames disagree about the ring, or often do not show one."""
        if len(self._single) < 4:
            return False
        good = [q for q in self._single if q is not None]
        if len(good) < 0.8 * len(self._single):
            return True
        a = np.array(good)
        # median deviation: a single odd frame (a gust, a passing hand) is handled elsewhere
        return 1.4826 * float(np.median(np.hypot(*(a - np.median(a, axis=0)).T))) > 0.03

    def _averaged_donut(self, star: StarLocation, x0: int, y0: int, noise: float) -> tuple[DonutResult | None, int]:
        """Ring measured on the mean of the last frames, in the coordinates of the current crop.

        Turbulence tears a short exposure into speckles, whose gaps look like a shadow in the wrong place or
        hide the real one. The speckles differ from frame to frame, so their mean is the smooth ring again.
        """
        now = self._crop_t[-1] if self._crop_t else 0.0
        n = sum(now - q <= self.average_window_s for q in self._crop_t)
        if n < 3:  # a slow camera: three frames, if they are not too old
            n = 3 if len(self._crop_t) >= 3 and now - self._crop_t[-3] <= 4 * self.average_window_s else n
        n = min(n, self.stack.count, 6 if self.stack.size > 600 else 16)
        if n < 3:
            return None, 1
        d = analyse_donut(self.stack.recent(n), 0.0, noise / math.sqrt(n), threshold_fraction=self.ring_fraction)
        if d is None or _touches_edge(d, (self.stack.size, self.stack.size)):
            return None, 1
        dx, dy = star.x - x0 - self.stack.size / 2.0, star.y - y0 - self.stack.size / 2.0
        inner = d.inner and dataclasses.replace(d.inner, x=d.inner.x + dx, y=d.inner.y + dy)
        return dataclasses.replace(d, outer=dataclasses.replace(d.outer, x=d.outer.x + dx, y=d.outer.y + dy),
                                   inner=inner), n

    def collimated(self, m: Measurement, tolerance: float = 0.05) -> bool:
        """The shadow offset is within ``tolerance`` (fraction of the ring radius) and known well enough.

        One lucky frame is not proof: the offset must hold over at least 5 readings and half a second, and
        the error of their mean must be small against the tolerance.
        """
        d = m.donut
        if m.coarse or not m.defocused or d is None or not d.valid or d.outer.r <= 0 or not math.isfinite(m.delta_r):
            return False
        a = np.array([q for q in self._steady if m.t - q[0] <= 3.0])
        if len(a) < 5 or a[-1, 0] - a[0, 0] < 0.5:
            return False
        # readings closer together than the air's memory (or the averaging window) are not independent
        apart = self.average_window_s / 2 if m.averaged > 1 else 0.05
        n = min(len(a), 1 + (a[-1, 0] - a[0, 0]) / apart)
        err = float(np.hypot(*a[:, 1:].std(axis=0))) / math.sqrt(n)
        mean = float(np.hypot(*a[:, 1:].mean(axis=0)))
        return max(mean, m.delta_r / d.outer.r) <= tolerance and err <= 0.4 * tolerance

    def select_star(self, x: float, y: float) -> None:
        self.selected = (x, y)
        self.track_radius = 0.0
        s = self.last_star
        if s is not None and math.hypot(x - s.x, y - s.y) <= max(2.0 * s.radius, 16.0):
            # the click is on the star we already see: start with its size, so the first tracked
            # frames search a window around the whole star and not only a 64 px patch of a big donut
            self.track_radius = s.radius
        self.reset()

    def _background(self, img: np.ndarray, frame: np.ndarray) -> Background:
        bg = estimate_background(img)
        if np.issubdtype(np.asarray(frame).dtype, np.integer):
            return rounded_background(img, bg, 1.0 / math.sqrt(max(len(self._avg), 1)))
        return bg

    def star_near(self, frame: np.ndarray, x: float, y: float, radius: float = 48.0):
        """The star under a click, or None when there is only sky there."""
        img = to_float(frame)
        bg = self._background(img, frame)
        if self.hot_pixel_filter:
            img = remove_hot_pixels(img, bg.sigma, level=bg.level)
        flat = flatten_background(img, bg)
        if flat is not None:
            img, bg = flat, self._background(flat, frame)
        s = find_star(img, bg, k_sigma=self.star_sigma, hint=(x, y), hint_radius=radius,
                      min_radius=self.min_star_px)
        if s is None or math.hypot(s.x - x, s.y - y) > max(radius, 1.5 * s.radius):
            return None
        return s

    def clear_selection(self) -> None:
        self.selected = None
        self.reset()

    def process(self, frame: np.ndarray, t: float | None = None) -> Measurement:
        t = time.monotonic() if t is None else t
        self.frame_index += 1
        img = to_float(frame)
        if self.average_frames > 1:
            if self._avg and self._avg[0].shape != img.shape:
                self._avg = []
            self._avg.append(img)
            del self._avg[:-self.average_frames]
            img = np.mean(self._avg, axis=0, dtype=np.float32) if len(self._avg) > 1 else img
        elif self._avg:
            self._avg = []
        bg = self._background(img, frame)
        if self.hot_pixel_filter:
            img = remove_hot_pixels(img, bg.sigma, level=bg.level)
        self.clean = img
        m = Measurement(t, self.frame_index, bg, histogram(img, self.max_adu))
        m.last_valid_fwhm_arcsec = self.last_valid_fwhm
        m.last_defocused = self.last_defocused
        if bg.level > 0.7 * self.max_adu or m.hist.saturated_pct > 25.0:
            m.overexposed = True
            m.notes.append("Frame overexposed: shorten the exposure or lower the gain")
            return m

        flat = flatten_background(img, bg)
        if flat is not None:
            img = flat
            m.background = bg = self._background(img, frame)
        hint_r = max(64.0, self.track_radius * 3.0) if self.selected else 0.0
        star = find_star(img, bg, k_sigma=self.star_sigma, hint=self.selected, hint_radius=hint_r,
                         min_radius=self.min_star_px)
        if star is None:
            m.notes.append("No star found")
            if self.selected is not None:
                # keep showing where the star was, so a faint star fades into the noise instead of vanishing
                half = int(max(32, min(512, self.track_radius * 2.2)))
                c, x0, y0 = crop(img, self.selected[0], self.selected[1], half)
                m.star_crop, m.crop_origin = c, (x0, y0)
            return m
        radius = star.radius
        if self.selected is not None:
            self.selected = (star.x, star.y)  # follow drift
            # size the crop from the recent median radius: under bad seeing a single frame's
            # radius jumps by a factor of 2-3, and a crop that jumps with it cuts the ring off
            self._star_r.append(star.radius)
            radius = float(np.median(self._star_r))
            self.track_radius = radius
        else:
            self.last_star = star
        m.star = star
        half = int(max(32, min(512, max(radius * 2.2, self._ring_half))))
        c, x0, y0 = crop(img, star.x, star.y, half)
        donut = analyse_donut(c, bg.level, bg.sigma, threshold_fraction=self.ring_fraction)
        need = _ring_half_needed(donut, star.x - x0, star.y - y0)
        for _ in range(6):
            if need <= half or half >= 512:
                break
            # a lopsided ring (coma from a big collimation error) has its light centroid far from the
            # ring centre and a small light radius, so the crop cut it off: crop again, big enough
            half = int(min(512, max(need, half * 1.25)))
            c, x0, y0 = crop(img, star.x, star.y, half)
            donut = analyse_donut(c, bg.level, bg.sigma, threshold_fraction=self.ring_fraction)
            need = _ring_half_needed(donut, star.x - x0, star.y - y0)
        if self.selected is not None:
            self._ring_need.append(need)
            self._ring_half = float(np.median(self._ring_need))
        m.star_crop, m.crop_origin = c, (x0, y0)
        m.saturated = int(np.count_nonzero(c >= 0.98 * self.max_adu)) >= 12

        # stack size follows star size, rounded to keep reallocations rare
        size = int(math.ceil(max(64, 2 * half) / 32) * 32)
        # grow at once, shrink only on a big change: seeing makes the measured size flicker,
        # and every resize starts the stack again
        if size > self.stack.size or size < 0.6 * self.stack.size:
            self.stack.resize(min(size, 1024))
        self.stack.add(c, star.x - x0, star.y - y0, bg.level)
        self._crop_t.append(t)

        good = donut is not None and donut.valid and donut.outer.r > 6
        self._single.append((donut.offset_x / donut.outer.r, donut.offset_y / donut.outer.r) if good else None)
        clipped = donut is not None and donut.outer.r > 6 and _touches_edge(donut, c.shape)
        if self._seeing_breaks_ring() and not clipped:
            avg, n = self._averaged_donut(star, x0, y0, bg.sigma)
            if avg is not None and avg.valid and avg.outer.r > 6:
                donut, m.averaged = avg, n
        m.donut = donut
        shadow = donut is not None and donut.valid and donut.outer.r > 6
        self._shadow_seen.append(shadow)
        # A real secondary shadow is there in every frame. On an unobstructed disc, seeing now and then
        # makes a dark round blotch that looks like one; a single such frame must not start the arrow.
        if shadow and sum(self._shadow_seen) < min(3, len(self._shadow_seen)):
            shadow = False
            donut = m.donut = None if donut is None else _without_shadow(donut)
        if clipped and (shadow or donut.asymmetry >= self.coarse_asymmetry):
            # part of the ring is outside the view (or outside the 1024 px analysis window): the edge fit
            # is pulled inwards on that side, which looks exactly like a collimation error
            m.notes.append("Star touches the edge of the view: defocus less or centre it")
            m.defocused = True
            self.last_defocused = donut
            m.last_defocused = donut
        elif self._wants_coarse(donut, shadow):
            # (A shadow that was found and is further off than the light is still the better reading.)
            # A lopsided ring with the light piled on one side: coma from a LARGE collimation error. The
            # ring is too distorted to fit, or the shadow is squeezed against the rim and lost, so steer
            # by the brightness asymmetry instead. It points the
            # same way as the shadow offset, so the arrow and the motorised loop keep moving the right way
            # instead of seeing a false zero.
            self._coarse(m, donut, t)
        elif shadow and donut.circularity < self.min_ring_roundness and not self._is_coma(donut, shadow):
            # the outer edge is not round: a hand, screwdriver or dew shield blocks part of the light, or
            # seeing tore the ring apart. Its centre is meaningless, so keep the last good values.
            m.notes.append("Ring not round: something blocks the light, or bad seeing")
            m.defocused = True
            self._hold(m)
        elif shadow and self._ring_jumped(donut.outer.r):
            # a speckle frame or a wrong edge: the ring size jumped. Keep showing the last good values
            # instead of feeding the wrong offset into the smoothing (the ring is still drawn as found).
            m.notes.append("Ring skipped: size jumped (seeing)")
            m.defocused = True
            self._hold(m)
        elif shadow and self._contradicts(donut):
            # coma moves the shadow and the light to the same side; here they point apart, so at least one
            # of them is made by the air (warm currents in the tube, heavy seeing) and not by the mirrors
            m.notes.append("Unclear ring: let the telescope cool or defocus more")
            m.defocused = True
            self._hold(m)
        elif shadow:
            self._ring_r.append(donut.outer.r)
            self._scale_change(False)
            self._steady.append((t, donut.offset_x / donut.outer.r, donut.offset_y / donut.outer.r))
            m.defocused = True
            self.last_defocused = donut
            m.last_defocused = donut
            m.offset_x, m.offset_y = self.offset_f.update(donut.offset_x, donut.offset_y, t)
            m.centring_score = self.index_f.update(donut.centring_score, t)
            self.dr_f.update(donut.delta_r, t)
            self._good_t.append(t)
            m.stability_pct = self.dr_f.stability_pct
        elif donut is not None and donut.outer.r > 6 and _flat_disc(c, bg.level):
            # a big flat disc with no hole: an unobstructed telescope (refractor) or a shadow that is
            # filled in. Its width is the defocus, not seeing, so it must not show up as a FWHM.
            if m.saturated:
                # a clipped star is flat-topped too: the cure is a shorter exposure, not more defocus
                m.notes.append("Star saturated: shorten the exposure or lower the gain")
            else:
                m.notes.append("No central shadow: defocus more, or this telescope has no secondary mirror")
        else:
            psf = measure_psf(c, bg.level, self.max_adu, noise=bg.sigma)
            m.psf = psf
            wide = psf is not None and psf.fwhm_px >= 8.0 and not m.saturated
            if wide:
                self._spread.append(spread_index(c, bg.level, bg.sigma))
            ring_like = wide and self._spread and float(np.median(self._spread)) < self.max_star_spread
            folded = self._folded_ring(img, star, bg, psf) if psf is not None and psf.fwhm_px >= 8.0 else None
            if folded is not None:
                m.psf = None
                m.star_crop, m.crop_origin, m.donut = folded
                self._coarse(m, m.donut, t)
            elif ring_like:
                # a disc or ring by the way its light is spread, but the shadow is lost in the blur
                m.psf = None
                m.notes.append("Defocused, but no clear shadow: defocus more, or average more frames")
            elif psf is not None and psf.fwhm_px < self.min_fwhm_px:
                # narrower than any real star image: a hot pixel or noise picked up with a low threshold
                m.notes.append("Too small to be a star: raise the star threshold or the min star size")
                m.psf = None
            elif psf is not None and psf.fwhm_px * self.arcsec_per_px > self.max_focused_fwhm_arcsec:
                # far wider than seeing allows, and no ring found: a faint, very defocused star
                m.notes.append("Star too wide to be in focus, but no ring found: expose longer or change the focus")
                m.psf = None
            elif psf is not None:
                if psf.saturated:
                    m.notes.append("Star is overexposed")
                else:
                    fw = psf.fwhm_px * self.arcsec_per_px
                    m.fwhm_arcsec = self.fwhm_f.update(fw, t)
                    self.last_valid_fwhm = m.fwhm_arcsec
                    m.stability_pct = self.fwhm_f.stability_pct
            m.last_valid_fwhm_arcsec = self.last_valid_fwhm
        return m
