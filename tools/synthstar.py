"""Physically realistic synthetic star images with known truth, for testing the analysis.

This is deliberately separate from the practice simulator (``simulation.py`` / ``optics_sim.py``): test images
made by the same model that the app is tuned on would hide the app's mistakes. Differences that matter:

* Wavefront in Seidel terms (defocus, coma, astigmatism, spherical, trefoil), so the true shadow offset
  follows from ray optics in one line (see ``Optics.true_offset``) and not from a fit.
* No resampling: the pupil grid is chosen per wavelength so that every colour lands on the same image grid,
  finer than the camera pixel, and is then summed over the real pixel area.
* Atmosphere: two von Karman layers with wind, tilt included (the star wanders by itself), averaged over the
  exposure, plus slow tube currents.
* Camera in electrons: photon noise, read noise with a tail of noisy pixels, dark current, hot and warm
  pixels, hot columns, row banding, pixel response, amp glow, dust, vignetting, colour (Bayer) mosaic,
  cosmic rays, clipping at full well, 8 to 16 bit output.

References: Goodman, Introduction to Fourier Optics; Schroeder, Astronomical Optics; Welford, Aberrations of
Optical Systems; Lane, Glindemann & Dainty 1992 (phase screens); Janesick, Photon Transfer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np
from scipy import fft as _fft

ARCSEC = 206264.806
#: nm, and how strongly each wavelength shows up in the red, green and blue pixels of a colour camera
BANDS = ((470.0, (0.05, 0.25, 0.9)), (540.0, (0.12, 1.0, 0.25)), (620.0, (0.9, 0.2, 0.05)))


@dataclass
class Optics:
    aperture_mm: float = 203.0
    obstruction: float = 0.34
    vanes: int = 0
    vane_mm: float = 1.0
    arcsec_per_px: float = 0.3
    defocus: float = 6.0  # waves at 550 nm, edge of the pupil; the sign is the side of focus
    coma: float = 0.0  # waves at the pupil edge (W131): what a tilted mirror makes
    coma_deg: float = 0.0  # image direction the true shadow offset points to
    astig: float = 0.0
    astig_deg: float = 0.0
    spherical: float = 0.0
    trefoil: float = 0.0
    trefoil_deg: float = 0.0
    shadow_shift: float = 0.0  # secondary off the axis (fraction of the pupil radius), a real mechanical offset
    shadow_shift_deg: float = 0.0
    clips: int = 0  # primary mirror clips cutting into the edge

    @property
    def lod_px(self) -> float:
        return ARCSEC * 550e-9 / (self.aperture_mm * 1e-3) / self.arcsec_per_px

    @property
    def ring_px(self) -> float:
        return 4 * abs(self.defocus) * self.lod_px

    @property
    def true_offset(self) -> tuple[float, float]:
        """Shadow centre minus outer edge centre, as a fraction of the ring radius (ray optics).

        Coma c rho^3 cos(theta) moves the image of the pupil circle rho by 4 c rho^2 lambda/D; the outer edge
        is rho = 1 and the shadow rho = obstruction, the ring radius is 4 |defocus| lambda/D.
        """
        k = self.coma * (1 - self.obstruction ** 2) / max(abs(self.defocus), 1e-9)
        a = math.radians(self.coma_deg)
        s = math.copysign(self.shadow_shift, self.defocus)
        b = math.radians(self.shadow_shift_deg)
        return k * math.cos(a) + s * math.cos(b), k * math.sin(a) + s * math.sin(b)

    @classmethod
    def for_ring(cls, ring_px: float, rel_offset: float, side: int = 1, **kw) -> Optics:
        """Optics with a ring of this radius and this true relative offset (from coma)."""
        o = cls(**kw)
        o.defocus = side * ring_px / (4 * o.lod_px)
        o.coma = rel_offset * abs(o.defocus) / (1 - o.obstruction ** 2)
        return o

    def pupil(self, u: np.ndarray, v: np.ndarray, du: float) -> np.ndarray:
        """Transmission at pupil coordinates (1 = edge); edges are antialiased over one sample du."""
        rho = np.hypot(u, v)
        m = np.clip((1 - rho) / du + 0.5, 0, 1)
        if self.obstruction > 0:
            b = math.radians(self.shadow_shift_deg)
            r = np.hypot(u - self.shadow_shift * math.cos(b), v - self.shadow_shift * math.sin(b))
            m = m * np.clip((r - self.obstruction) / du + 0.5, 0, 1)
        hw = self.vane_mm / self.aperture_mm
        for i in range(self.vanes):
            a = 2 * math.pi * i / self.vanes + 0.3
            along, across = u * math.cos(a) + v * math.sin(a), -u * math.sin(a) + v * math.cos(a)
            cover = np.clip((hw - np.abs(across)) / du + 0.5, 0, min(1.0, 2 * hw / du))
            m = m * np.where(along > 0, 1 - cover, 1)
        for i in range(self.clips):
            a = 2 * math.pi * i / self.clips + 1.0
            m = m * (np.hypot(u - math.cos(a), v - math.sin(a)) > 0.05)
        return m.astype(np.float32)

    def wavefront(self, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        """Waves at 550 nm."""
        r2 = u * u + v * v
        a, b, c = (math.radians(x) for x in (self.coma_deg, self.astig_deg, self.trefoil_deg))
        # the image moves along the gradient of W, and the shadow offset is minus the edge's shift
        w = self.defocus * r2 - self.coma * r2 * (u * math.cos(a) + v * math.sin(a))
        # spherical is balanced with defocus so the edge of the ring stays where defocus puts it
        w = w + self.spherical * (r2 * r2 - 2 * r2)
        th = np.arctan2(v, u)
        w = w + self.astig * r2 * np.cos(2 * (th - b)) / 2
        w = w + self.trefoil * r2 * np.sqrt(r2) * np.cos(3 * (th - c))
        return w.astype(np.float32)


@dataclass
class Air:
    seeing_arcsec: float = 2.0
    wind_m_s: float = 8.0
    outer_scale_m: float = 20.0
    tube_waves: float = 0.0  # RMS of slow warm air inside the tube


class _Screen:
    """Periodic von Karman phase screen in waves at 550 nm; sampled at any position."""

    def __init__(self, r0_m: float, size_m: float, L0: float, rng, n: int = 1024):
        self.n, self.dx = n, size_m / n
        f = np.fft.fftfreq(n, self.dx)
        k2 = f[None, :] ** 2 + f[:, None] ** 2 + 1 / L0 ** 2
        amp = np.sqrt(0.023 * r0_m ** (-5 / 3)) * k2 ** (-11 / 12) / size_m
        amp[0, 0] = 0
        noise = rng.standard_normal((n, n)) + 1j * rng.standard_normal((n, n))
        s = np.fft.ifft2(noise * amp).real * n * n
        self.s = np.pad((s / (2 * math.pi)).astype(np.float32), ((0, 1), (0, 1)), mode="wrap")

    def at(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        fx = np.mod(x / self.dx, self.n).astype(np.float32)
        fy = np.mod(y / self.dx, self.n).astype(np.float32)
        return cv2.remap(self.s, fx, fy, cv2.INTER_LINEAR)


class StarMovie:
    """Noise-free star images (unit total flux) of one telescope under one sky, one per exposure."""

    def __init__(self, optics: Optics, air: Air | None = None, exposure_s: float = 0.02, frame_dt: float = 0.05,
                 seed: int = 0, sub: int | None = None, half_px: int | None = None):
        self.o, self.air = optics, air
        self.exposure_s, self.dt = exposure_s, max(frame_dt, exposure_s)
        self.rng = np.random.default_rng(seed)
        o = optics
        seeing_px = (air.seeing_arcsec if air else 0) / o.arcsec_per_px
        extra = 4 * (abs(o.coma) * 3 + abs(o.astig) + 3 * abs(o.trefoil) + 2 * abs(o.spherical)) * o.lod_px
        self.half = half_px or int(math.ceil(o.ring_px + extra + 3.5 * seeing_px + 10 * o.lod_px + 6))
        # image grid: camera pixel / os, at least Nyquist for the bluest band
        nyq = o.lod_px * BANDS[0][0] / 550.0 / 2
        self.os = max(1, math.ceil(1 / nyq))
        self.n = _fft.next_fast_len(2 * self.half * self.os)
        self.n += self.n % 2
        while self.n % (2 * self.os):
            self.n += 2
        self.half = self.n // (2 * self.os)
        self.bands = []
        for nm, rgb in BANDS:
            across = 2 * o.lod_px * (nm / 550.0)  # pupil diameter / sample = n / (os * lod_px)
            samples = self.n * 2 / (self.os * across)
            c = (np.arange(int(min(self.n, math.ceil(samples) + 3))) + 0.0)
            c = (c - (len(c) - 1) / 2) / (samples / 2)
            u, v = np.meshgrid(c, c)
            u, v = u.astype(np.float32), v.astype(np.float32)
            m = o.pupil(u, v, 2 / samples)
            self.bands.append((550.0 / nm, rgb, u, v, m / math.sqrt(float((m * m).sum())), o.wavefront(u, v)))
        self.layers = []
        if air is not None and air.seeing_arcsec > 0:
            r0 = 0.98 * 550e-9 * ARCSEC / air.seeing_arcsec
            size = max(8 * o.aperture_mm * 1e-3, 3.0)
            for frac, speed, ang in ((0.7, 0.6, 0.4), (0.3, 1.8, 2.0)):
                self.layers.append((_Screen(r0 * frac ** (-3 / 5), size, air.outer_scale_m, self.rng),
                                    air.wind_m_s * speed * math.cos(ang), air.wind_m_s * speed * math.sin(ang)))
        if air is not None and air.tube_waves > 0:
            s = _Screen(o.aperture_mm * 1e-3 / 2, 2.0, 0.15, self.rng, 256)
            s.s *= air.tube_waves / max(float(s.s.std()), 1e-9)
            self.layers.append((s, 0.05, 0.02))
        # air cells must move less than ~r0/2 between samples of the exposure
        if sub is None:
            sub = 1
            if air is not None and air.seeing_arcsec > 0:
                sub = int(np.clip(math.ceil(air.wind_m_s * exposure_s / (0.5 * r0)), 1, 8))
        self.sub = sub if self.layers else 1
        self.t = 0.0
        self.air_offset: list[tuple[float, float]] = []  # per frame: shadow offset added by the air's own coma
        # mean slope of the wavefront around the outer edge and around the shadow's edge: a slope of one wave
        # per pupil radius moves that circle's image by 2 lambda/D
        th = np.linspace(0, 2 * np.pi, 72, endpoint=False)
        self._edge = [(np.concatenate([r * np.cos(th) for r in rr]).astype(np.float32)[None],
                       np.concatenate([r * np.sin(th) for r in rr]).astype(np.float32)[None])
                      for rr in ((0.92, 0.95, 0.98), [o.obstruction + q for q in (0.02, 0.05, 0.08)])]

    def _slope(self, s: _Screen, x0: float, y0: float, R: float, u, v) -> np.ndarray:
        h = 0.03
        return np.array([float(np.mean(s.at((u + h * i) * R + x0, (v + h * j) * R + y0)
                                       - s.at((u - h * i) * R + x0, (v - h * j) * R + y0))) / (2 * h)
                         for i, j in ((1, 0), (0, 1))])

    def frame(self, colour: bool = False) -> np.ndarray:
        """Next exposure: (2 half, 2 half) or (2 half, 2 half, 3) for R, G, B pixels."""
        acc = np.zeros((2 * self.half, 2 * self.half, 3), np.float32)
        R = self.o.aperture_mm * 0.5e-3
        air = np.zeros(2)
        for i in range(self.sub):
            t = self.t + self.exposure_s * (i + 0.5) / self.sub
            for s, vx, vy in self.layers:
                outer, inner = (self._slope(s, vx * t + 1.0, vy * t + 1.0, R, *e) for e in self._edge)
                air += 2 * (inner - outer) / self.sub
            for k, rgb, u, v, m, w in self.bands:
                ph = w
                for s, vx, vy in self.layers:
                    ph = ph + s.at(u * R + vx * t + 1.0, v * R + vy * t + 1.0)
                f = np.zeros((self.n, self.n), np.complex64)
                q = len(m)
                a = f[:q, :q]
                arg = (2 * math.pi * k) * ph
                a.real, a.imag = m * np.cos(arg), m * np.sin(arg)
                I = _fft.fft2(f)
                I = I.real ** 2 + I.imag ** 2
                I = np.fft.fftshift(I) / self.n ** 2
                h, os = 2 * self.half, self.os
                I = I.reshape(h, os, h, os).sum(axis=(1, 3))
                for ch in range(3):
                    acc[..., ch] += I * (rgb[ch] / self.sub)
        self.t += self.dt
        air /= 4 * max(abs(self.o.defocus), 1e-9)  # as a fraction of the ring radius
        self.air_offset.append((float(air[0]), float(air[1])))
        if colour:
            return acc / float(acc[..., 1].sum())
        g = acc.sum(axis=2)
        return g / float(g.sum())


@dataclass
class Camera:
    width: int = 1280
    height: int = 960
    bits: int = 8
    e_per_adu: float = 40.0  # at 8 bit: 40 e-/ADU, i.e. a 10 ke- full well at 255
    read_noise_e: float = 1.6
    bias_adu: float = 8.0
    dark_e_s: float = 0.1
    hot_pixels: int = 60  # brighter than the noise in a short exposure
    hot_fraction_max: float = 1.0  # brightest hot pixel as a fraction of full scale
    hot_clusters: int = 0  # 2x2 .. 3x3 groups (cosmic-ray damage, warm clusters)
    hot_columns: int = 0
    banding_e: float = 0.0  # row noise
    prnu: float = 0.01
    amp_glow_e: float = 0.0
    dust: int = 0
    vignetting: float = 0.0
    colour: bool = False
    seed: int = 1
    _fixed: dict = field(default_factory=dict, repr=False)

    def fixed(self) -> dict:
        if self._fixed:
            return self._fixed
        r = np.random.default_rng(self.seed)
        h, w = self.height, self.width
        full = (1 << self.bits) * self.gain_e
        hot = np.zeros((h, w), np.float32)
        if self.hot_pixels:
            lev = np.minimum(r.exponential(0.25, self.hot_pixels), 1) * self.hot_fraction_max * full
            hot[r.integers(0, h, self.hot_pixels), r.integers(0, w, self.hot_pixels)] = lev
        for _ in range(self.hot_clusters):
            y, x, k = r.integers(4, h - 4), r.integers(4, w - 4), r.integers(2, 4)
            hot[y:y + k, x:x + k] += r.uniform(0.3, 1.0, (k, k)) * self.hot_fraction_max * full
        for x in r.integers(0, w, self.hot_columns):
            hot[:, x] += 0.15 * full
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        flat = 1 + self.prnu * r.standard_normal((h, w)).astype(np.float32)
        if self.vignetting:
            flat *= 1 - self.vignetting * ((xx - w / 2) ** 2 + (yy - h / 2) ** 2) / ((w / 2) ** 2 + (h / 2) ** 2)
        for _ in range(self.dust):
            x, y, R = r.uniform(0, w), r.uniform(0, h), r.uniform(8, 40)
            d = np.hypot(xx - x, yy - y)
            flat *= 1 - 0.12 * np.clip((R - d) / 3, 0, 1) * np.clip((d - 0.4 * R) / 3, 0, 1)
        glow = self.amp_glow_e * np.exp(-((w - xx) / (0.25 * w) + (h - yy) / (0.25 * h)))
        # most pixels are quiet, a few per cent are several times noisier (CMOS random telegraph noise)
        rn = self.read_noise_e * np.where(r.random((h, w)) < 0.02, r.uniform(2, 6, (h, w)), 1).astype(np.float32)
        self._fixed = dict(hot=hot, flat=flat, glow=glow.astype(np.float32), rn=rn)
        return self._fixed

    @property
    def gain_e(self) -> float:
        return self.e_per_adu * 2.0 ** (8 - self.bits)

    @property
    def full_e(self) -> float:
        return (1 << self.bits) * self.gain_e

    def expose(self, light_e: np.ndarray, rng, exposure_s: float = 0.02, cosmics: int = 0) -> np.ndarray:
        """light_e: electrons per pixel from the sky and stars (h, w) or (h, w, 3) for a colour camera."""
        f = self.fixed()
        if light_e.ndim == 3:  # RGGB mosaic
            m = light_e[..., 1].copy()
            m[0::2, 0::2] = light_e[0::2, 0::2, 0]
            m[1::2, 1::2] = light_e[1::2, 1::2, 2]
            light_e = m
        e = light_e * f["flat"] + f["glow"] + self.dark_e_s * exposure_s
        e = np.where(e < 1e6, rng.poisson(np.clip(e, 0, 1e6)), e).astype(np.float32)
        e += f["hot"] * rng.normal(1, 0.05, e.shape).astype(np.float32)
        e += rng.standard_normal(e.shape, dtype=np.float32) * f["rn"]
        if self.banding_e:
            e += self.banding_e * rng.standard_normal((self.height, 1)).astype(np.float32)
        for _ in range(cosmics):
            y, x, a = rng.uniform(0, self.height), rng.uniform(0, self.width), rng.uniform(0, math.pi)
            for s in range(rng.integers(1, 12)):
                j, i = int(y + s * math.sin(a)), int(x + s * math.cos(a))
                if 0 <= j < self.height and 0 <= i < self.width:
                    e[j, i] += rng.uniform(0.1, 0.6) * self.full_e
        adu = e / self.gain_e + self.bias_adu * 2.0 ** (self.bits - 8)
        maxv = (1 << self.bits) - 1
        return np.clip(np.rint(adu), 0, maxv).astype(np.uint8 if self.bits <= 8 else np.uint16)


def place(scene: np.ndarray, stamp: np.ndarray, x: float, y: float, flux_e: float) -> None:
    """Add a star image (its middle at pixel x, y) to a scene in electrons; parts outside are cut off."""
    h, w = scene.shape[:2]
    half = stamp.shape[0] // 2
    ix, iy = math.floor(x), math.floor(y)
    s = cv2.warpAffine(stamp, np.float32([[1, 0, x - ix], [0, 1, y - iy]]), stamp.shape[1::-1])
    x0, y0 = ix - half, iy - half
    X0, Y0, X1, Y1 = max(0, x0), max(0, y0), min(w, x0 + 2 * half), min(h, y0 + 2 * half)
    if X1 > X0 and Y1 > Y0:
        scene[Y0:Y1, X0:X1] += flux_e * s[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0]
