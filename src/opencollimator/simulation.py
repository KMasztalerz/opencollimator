"""Synthetic star field for testing and practice without a telescope.

The model is deliberately simple but has the properties that matter for
collimation: a defocused star is an image of the pupil (a disc with the
secondary shadow), miscollimation shifts the shadow off centre and adds coma
in focus, turning a collimation screw also moves the star in the field, and
the atmosphere blurs and jitters everything.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

SLOW_FPS = 24.0  # below this, high quality is too slow to watch and the app offers simple optics


@dataclass
class SkyModel:
    width: int = 1280
    height: int = 960
    star_x: float = 640.0
    star_y: float = 480.0
    defocus_px: float = 60.0  # radius of the defocused disc; 0 = in focus
    obstruction: float = 0.33
    collim_x: float = 0.12  # collimation error, fraction of the defocus radius
    collim_y: float = -0.06
    seeing_px: float = 2.0  # gaussian sigma of the seeing blur
    jitter_px: float = 0.8  # random image motion per frame
    drift_x_px_s: float = 0.15  # tracking drift
    drift_y_px_s: float = -0.05
    #: periodic error of the mount's worm gear, along the RA direction on the sensor
    pe_amp_px: float = 0.0
    pe_period_s: float = 480.0
    pe_angle_deg: float = 25.0
    peak_adu: float = 0.7  # fraction of full scale for the brightest pixel at 10 ms, gain 100
    read_noise: float = 0.012  # fraction of full scale
    sky: float = 0.0015  # sky glow per 10 ms at gain 100 (fraction of full scale); grows with exposure
    bias: float = 0.03  # camera offset pedestal, does not grow with exposure
    hot_pixels: int = 25
    screw_angles_deg: tuple = (90.0, 210.0, 330.0)
    screw_star_shift_px: float = 120.0  # star motion per unit of screw turn
    screw_collim: float = 0.10  # collimation change per unit of screw turn
    rng_seed: int | None = None
    #: "high": real-time diffraction model with drifting seeing (see optics_sim.py); "simple": fast drawing
    quality: str = "simple"
    arcsec_per_px: float = 0.3  # image scale used by the high-quality model
    #: high quality only. False (default): the diffraction star is computed once per optics setting and
    #: the air is drawn as blur plus gentle boiling, so the ring is steady enough to collimate on.
    #: True: a moving turbulent phase screen every frame (speckle, like 10 ms exposures in poor seeing).
    live_turbulence: bool = False
    aperture_mm: float = 203.0
    #: background stars (sim_starfield.FieldStar), relative to the main star, and the main star's magnitude
    field_stars: list = field(default_factory=list, repr=False)
    field_target_mag: float = 2.0
    field_angle_deg: float = 25.0  # sky orientation on the sensor (same as the simulated mount's)
    field_enabled: bool = True
    field_online: bool = False  # the app turns this on: download real stars from Gaia (VizieR)
    _hot: np.ndarray | None = field(default=None, repr=False)

    def __post_init__(self):
        self.rng = np.random.default_rng(self.rng_seed)
        self.lock = threading.Lock()
        self._psf_key = None
        self._psf = None
        self._fourier = None
        self._hq_scale: dict = {}
        self.hq_ms = 0.0  # smoothed time to draw one high-quality frame (star and background)
        self._hq_frames = 0
        self._live_ms = 0.0  # smoothed time of one live-turbulence star, for the sub-frame budget
        # set when high quality cannot reach SLOW_FPS here; the simulator never switches by itself,
        # the app asks the user first
        self.too_slow = False
        self._hq_sub = 1
        self._steady_key = None
        self._flux_ref: dict = {}
        self._steady = None
        self._boil = None
        self._boil_t = 0.0
        self._stamp_key = None
        self._stamp = None
        self.starfield = None  # sim_starfield.StarField, made on first use
        self._expo = (10.0, 100.0)

    # --- background stars -------------------------------------------------
    def point_at(self, ra_deg: float, dec_deg: float, mag: float | None = None) -> None:
        """The telescope now points at (ra, dec), the main star: load the real stars around it."""
        from .sim_starfield import StarField, identify

        ra, dec, m = identify(ra_deg, dec_deg)
        if self.starfield is None:
            self.starfield = StarField(self)
        self.starfield.online = self.field_online
        self.starfield.set_target(ra, dec, mag if mag is not None else m)

    def _draw_field(self, frame, sx, sy, binning, exposure_ms, gain) -> None:
        from .sim_starfield import DEFAULT_TARGET, FLUX_MAG10, disc_stamp, draw_field, field_flux

        if not self.field_enabled:
            return
        if self.starfield is None:
            self.point_at(*DEFAULT_TARGET[:2], DEFAULT_TARGET[2])
        with self.lock:
            stars = self.field_stars
        if not stars:
            return
        R, sig = self.defocus_px / binning, self.seeing_px / binning
        key = (round(R, 1), round(self.obstruction, 2), round(sig, 2))
        if key != self._stamp_key:
            self._stamp = disc_stamp(R, self.obstruction, sig)
            self._stamp_key = key
        stamp, half = self._stamp
        draw_field(frame, stars, sx, sy, max(self.arcsec_per_px, 1e-3) * binning,
                   math.radians(self.field_angle_deg),
                   field_flux(FLUX_MAG10, exposure_ms, gain, self.aperture_mm), stamp, half)

    # --- interaction -----------------------------------------------------
    def turn_screw(self, index: int, turns: float) -> None:
        a = math.radians(self.screw_angles_deg[index % 3])
        with self.lock:
            self.collim_x += self.screw_collim * turns * math.cos(a)
            self.collim_y += self.screw_collim * turns * math.sin(a)
            self.star_x += self.screw_star_shift_px * turns * math.cos(a)
            self.star_y += self.screw_star_shift_px * turns * math.sin(a)

    def move_star(self, dx: float, dy: float) -> None:
        with self.lock:
            self.star_x += dx
            self.star_y += dy

    def step(self, dt: float) -> None:
        with self.lock:
            self.star_x += self.drift_x_px_s * dt
            self.star_y += self.drift_y_px_s * dt
            if self.pe_amp_px:
                self._pe_t = getattr(self, "_pe_t", 0.0) + dt
                w = 2 * math.pi / max(self.pe_period_s, 1.0)
                v = self.pe_amp_px * w * math.cos(w * self._pe_t) * dt  # derivative of the sine error
                a = math.radians(self.pe_angle_deg)
                self.star_x += v * math.cos(a)
                self.star_y += v * math.sin(a)

    # --- rendering -------------------------------------------------------
    def render(self, exposure_ms: float = 10.0, gain: float = 100.0, bits: int = 8,
               binning: int = 1) -> np.ndarray:
        with self.lock:
            sx, sy = self.star_x, self.star_y
            R = self.defocus_px
            cx_err, cy_err = self.collim_x, self.collim_y
        w, h = self.width // binning, self.height // binning
        sx, sy, R = sx / binning, sy / binning, R / binning
        # image motion from seeing: a longer exposure averages it out, so the star moves less from frame
        # to frame but is smeared wider (that part is added as blur when the star is drawn)
        tt = self.jitter_px / math.sqrt(1.0 + exposure_ms / 20.0)
        sx += self.rng.normal(0, tt)
        sy += self.rng.normal(0, tt)

        brightness = gain / 100.0 * exposure_ms / 10.0
        self._expo = (exposure_ms, gain)
        if self.quality == "high":
            t0 = time.perf_counter()
            img, half = self._render_hq(R, cx_err, cy_err, binning, exposure_ms)
            if img is not None:
                img = img * (self.peak_adu * brightness)
                out = self._compose(img, half, sx, sy, w, h, brightness, bits, binning)
                self._time_hq((time.perf_counter() - t0) * 1000)
                return out
        # The star's shape only changes when the optics change, so it is drawn once and reused.
        # (Redrawing it every frame made big defocused stars drop to a few frames per second.)
        key = (round(R, 2), round(cx_err, 4), round(cy_err, 4), round(self.obstruction, 3),
               round(self.seeing_px, 2), binning)
        if key != self._psf_key:
            self._psf = self._draw_star(R, cx_err, cy_err, binning)
            self._psf_key = key
        img, half, rel_peak = self._psf
        img = img * (self.peak_adu * rel_peak * brightness / 0.5)
        return self._compose(img, half, sx, sy, w, h, brightness, bits, binning)

    def _time_hq(self, ms: float) -> None:
        self._hq_frames += 1
        if self._hq_frames <= 5:  # the first frames include one-off set-up work
            return
        self.hq_ms = ms if self.hq_ms == 0 else 0.9 * self.hq_ms + 0.1 * ms
        if self._hq_frames > 20:
            self.too_slow = self.hq_ms > 1000.0 / SLOW_FPS

    def reset_timing(self) -> None:
        """Start measuring afresh (after the user changed the quality settings)."""
        self.hq_ms, self._hq_frames, self.too_slow = 0.0, 0, False

    def _render_hq(self, R: float, cx_err: float, cy_err: float, binning: int, exposure_ms: float):
        """Diffraction-model star, scaled so its bright part matches the simple model's brightness."""
        import time as _time

        from .optics_sim import FourierStar, coma_for_offset

        if self._fourier is None or self._fourier.aperture_mm != self.aperture_mm:
            self._fourier = FourierStar(self.aperture_mm, seed=self.rng_seed)
        fs = self._fourier
        aps = max(0.02, self.arcsec_per_px) * binning
        lod = fs.lambda_over_d_arcsec() / aps
        # collimation error is the shadow offset as a fraction of the ring radius (as in the simple
        # model); in focus, the coma of the same error at a 60 px ring is used
        a4 = (max(R, 60.0 / binning) / lod / 4) / (2 * math.sqrt(3))
        cx = coma_for_offset(cx_err, a4, self.obstruction)
        cy = coma_for_offset(cy_err, a4, self.obstruction)
        seeing = 2.355 * self.seeing_px * self.arcsec_per_px
        if not self.live_turbulence:
            return self._render_steady(fs, R, cx, cy, aps, binning, exposure_ms)
        t = _time.perf_counter()
        # average up to 4 seeing states within the exposure, as many as fit a ~30 ms budget
        per = self._live_ms / max(self._hq_sub, 1) if self._live_ms else 5.0
        self._hq_sub = int(min(4, max(1, 30.0 // max(per, 1.0))))
        img, half = fs.render(R if R > 2.0 else 0.0, cx, cy, self.obstruction, aps, seeing,
                              dt=1 / 30, exposure_s=exposure_ms / 1000.0, sub_frames=self._hq_sub)
        ms = (_time.perf_counter() - t) * 1000
        self._live_ms = ms if self._live_ms == 0 else 0.9 * self._live_ms + 0.1 * ms
        key = (round(R), round(self.obstruction, 2), round(aps, 3), round(seeing, 1))
        sc = self._hq_scale.get(key)
        if sc is None:
            sc = 1.0 / max(float(np.percentile(img, 99.9)), 1e-12)
            self._hq_scale[key] = sc
        rel_peak = 0.5 if R > 2.0 else 0.4
        return (img * (sc * rel_peak / 0.5)).astype(np.float32), int(half)

    def _render_steady(self, fs, R: float, cx: float, cy: float, aps: float, binning: int,
                       exposure_ms: float = 10.0):
        """Diffraction star computed once per optics setting, then seeing blur and slow boiling.

        Collimating on a live phase screen is like collimating in very poor seeing with 10 ms
        exposures: the ring breaks into speckles and the measurement jumps. Real collimation is done
        when the air is steady, and the eye (and the smoothing) average the rest, so this is the default.
        """
        # the image motion averaged within a long exposure widens the star (long-exposure seeing)
        smear = self.jitter_px * math.sqrt(exposure_ms / (exposure_ms + 20.0))
        sig = math.hypot(self.seeing_px, smear) / binning
        key = (round(R, 1), round(cx, 4), round(cy, 4), round(self.obstruction, 3), round(aps, 4),
               round(sig, 2), binning)
        if key != self._steady_key:
            img, half = fs.render(R if R > 2.0 else 0.0, cx, cy, self.obstruction, aps, 0.0)
            if sig > 0.05:
                img = cv2.GaussianBlur(img, (0, 0), sig)
            # the star's light is conserved: the same total as a reference ring of 60 px, whose
            # brightest part sits at the usual level. A focused star is then hundreds of times brighter
            # per pixel than the ring, so it saturates its core and shows the spider's spikes, like a
            # real star does.
            rkey = (round(self.obstruction, 3), round(aps, 4), round(sig, 2), binning)
            ref = self._flux_ref.get(rkey)
            if ref is None:
                r_ref = 60.0 / binning
                ring, _ = fs.render(r_ref, 0.0, 0.0, self.obstruction, aps, 0.0)
                if sig > 0.05:
                    ring = cv2.GaussianBlur(ring, (0, 0), sig)
                ref = float(ring.sum()) / max(float(np.percentile(ring, 99.9)), 1e-12)
                self._flux_ref[rkey] = ref
            img = img * (0.6 * ref / max(float(img.sum()), 1e-12))  # 0.6: headroom for the ring's bright side
            self._steady, self._steady_key = (img.astype(np.float32), int(half)), key
        img, half = self._steady
        # boiling: brightness ripples of about the air-cell size that drift and change slowly
        amp = min(0.25, 0.08 * self.seeing_px) / math.sqrt(1.0 + exposure_ms / 20.0)
        if R <= 2.0:
            amp = 0.0  # a focused star twinkles and moves, its shape does not boil like a ring
        if amp > 0.005:
            n = img.shape[0]
            cell = max(4, int(n / 6))
            if self._boil is None or self._boil[0].shape[0] != n:
                self._boil = [self._ripple(n, cell), self._ripple(n, cell)]
                self._boil_t = 0.0
            self._boil_t += 0.12
            if self._boil_t >= 1.0:
                self._boil = [self._boil[1], self._ripple(n, cell)]
                self._boil_t = 0.0
            a, b = self._boil
            mod = 1.0 + amp * ((1.0 - self._boil_t) * a + self._boil_t * b)
            img = img * mod
        return img, half

    def _ripple(self, n: int, cell: int) -> np.ndarray:
        k = max(2, n // cell + 1)
        small = self.rng.standard_normal((k, k)).astype(np.float32)
        return cv2.resize(small, (n, n), interpolation=cv2.INTER_CUBIC)

    def _draw_star(self, R: float, cx_err: float, cy_err: float, binning: int):
        """Normalised star image (peak 1), its half size, and its relative brightness."""
        half = int(max(R * 1.6, 12 / binning)) + 8
        ss = int(min(4, max(1, round(120 / max(R, 1)))))  # supersampling: fine for small stars only
        n = 2 * half * ss
        yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
        xx = (xx + 0.5) / ss - half
        yy = (yy + 0.5) / ss - half
        if R > 2.0:
            # pupil image: outer disc slightly tilted (coma) + offset shadow
            ox, oy = cx_err * R, cy_err * R
            r_out = np.hypot(xx, yy)
            disc = (r_out <= R).astype(np.float32)
            shadow = (np.hypot(xx - ox, yy - oy) <= self.obstruction * R).astype(np.float32)
            pupil = disc * (1 - shadow)
            # miscollimation brightens one side of the disc
            tilt = 1.0 + 0.6 * (cx_err * xx + cy_err * yy) / max(R, 1)
            pupil *= np.clip(tilt, 0.2, 2.0)
            # Fresnel ring structure, faint
            pupil *= 1.0 + 0.12 * np.cos(r_out * 2 * math.pi / max(R / 6, 1.5))
            img = cv2.resize(pupil, (2 * half, 2 * half), interpolation=cv2.INTER_AREA)
            peak = 0.5
        else:
            # in focus: core whose spread grows with miscollimation (coma)
            sig = 1.0 + 25 * math.hypot(cx_err, cy_err) / binning
            coma_x, coma_y = cx_err * 8, cy_err * 8
            r2 = xx ** 2 + yy ** 2
            core = np.exp(-r2 / 2.0)
            flare = 0.35 * np.exp(-((xx - coma_x) ** 2 + (yy - coma_y) ** 2) / (2 * sig ** 2))
            img = cv2.resize(core + flare, (2 * half, 2 * half), interpolation=cv2.INTER_AREA)
            peak = 0.4
        if self.seeing_px > 0:
            img = cv2.GaussianBlur(img, (0, 0), self.seeing_px / binning)
        img = (img / max(float(img.max()), 1e-6)).astype(np.float32)
        return img, half, peak

    def _compose(self, img, half, sx, sy, w, h, brightness, bits, binning) -> np.ndarray:
        sky = self.sky * brightness
        frame = np.full((h, w), self.bias + sky, dtype=np.float32)
        x0, y0 = int(round(sx)) - half, int(round(sy)) - half
        # sub-pixel placement
        fx, fy = sx - round(sx), sy - round(sy)
        img = cv2.warpAffine(img, np.float32([[1, 0, fx], [0, 1, fy]]), img.shape[::-1])
        X0, Y0 = max(0, x0), max(0, y0)
        X1, Y1 = min(w, x0 + 2 * half), min(h, y0 + 2 * half)
        if X1 > X0 and Y1 > Y0:
            frame[Y0:Y1, X0:X1] += img[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0]
        self._draw_field(frame, sx, sy, binning, *self._expo)
        # shot noise (approximate) + read noise
        noise = self.rng.standard_normal(frame.shape, dtype=np.float32)
        frame += noise * np.float32(self.read_noise + 0.02 * math.sqrt(max(sky, 0)))
        if X1 > X0 and Y1 > Y0:  # extra shot noise from the star's own light only (no edge at the box)
            star = np.clip(img[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0], 0, None)
            frame[Y0:Y1, X0:X1] += noise[Y0:Y1, X0:X1][::-1] * (0.02 * np.sqrt(star))
        if self._hot is None or self._hot.shape[0] != self.hot_pixels:
            self._hot = np.column_stack([self.rng.integers(0, self.height, self.hot_pixels),
                                         self.rng.integers(0, self.width, self.hot_pixels)])
        hy, hx = self._hot[:, 0] // binning, self._hot[:, 1] // binning
        ok = (hy < h) & (hx < w)
        frame[hy[ok], hx[ok]] = 0.9
        maxv = (1 << bits) - 1
        return (np.clip(frame, 0, 1) * maxv).astype(np.uint8 if bits <= 8 else np.uint16)
