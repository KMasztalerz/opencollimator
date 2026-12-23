"""High-quality star images for the simulator: real-time scalar diffraction (Fourier optics).

The same physics as the star images on the website (Goodman, "Introduction to Fourier Optics";
Suiter, "Star Testing Astronomical Telescopes"), made fast enough to run every frame:

  PSF(lambda) = |FFT{ P * exp(i 2 pi (W + seeing) / lambda) }|^2

* P: annular pupil (central obstruction) with a 4-vane spider.
* W: Zernike defocus (Z4) and coma (Z7/Z8). On-axis coma is what a tilted mirror, i.e. a
  miscollimated telescope, produces.
* Several wavelengths (450-650 nm), each rescaled to its own diffraction scale.
* Seeing: one large Kolmogorov phase screen (Lane et al. 1992 FFT method) that drifts across the
  aperture like wind (frozen flow), so the rings boil from frame to frame. Tilt is removed; image
  motion is added separately by the simulator.

Sizes follow the optics: the defocus in waves is chosen so the ring has the requested radius at the
current image scale, and the pupil sampling grows with it. OpenCV's FFT keeps a frame at a few ms.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

WAVELENGTHS_NM = (460.0, 510.0, 550.0, 600.0, 640.0)
WEIGHTS = tuple(math.exp(-((w - 540.0) / 90.0) ** 2) for w in WAVELENGTHS_NM)
ARCSEC = 206264.806


class FourierStar:
    def __init__(self, aperture_mm: float = 203.0, vane_mm: float = 1.5, seed: int | None = None):
        self.aperture_mm = aperture_mm
        self.vane_mm = vane_mm
        self.rng = np.random.default_rng(seed)
        self._pupil_key = None
        self._screen_key = None
        self._screen = None
        self._pos = np.zeros(2)
        self._scale_key = None
        self._scale = 1.0

    # ------------------------------------------------------------ geometry
    def lambda_over_d_arcsec(self, nm: float = 550.0) -> float:
        return ARCSEC * nm * 1e-9 / (self.aperture_mm * 1e-3)

    def _pupil(self, npup: int, obstruction: float):
        key = (npup, round(obstruction, 3))
        if key != self._pupil_key:
            c = (np.arange(npup, dtype=np.float32) - npup / 2 + 0.5) / (npup / 2)
            u, v = np.meshgrid(c, c)
            rho = np.hypot(u, v)
            theta = np.arctan2(v, u)
            vane = self.vane_mm / (self.aperture_mm / 2)
            p = (rho <= 1) & (rho >= obstruction)
            # spider vanes, antialiased: a vane thinner than a pupil sample still blocks its share of
            # light (otherwise thin vanes vanish between samples and the spikes with them)
            hw = vane / 2 * npup / 2  # half width in samples
            tu = np.clip(np.abs(u) * npup / 2 - hw + 0.5, 0.0, 1.0)
            tv = np.clip(np.abs(v) * npup / 2 - hw + 0.5, 0.0, 1.0)
            m = (p * tu * tv).astype(np.float32)
            z4 = (math.sqrt(3) * (2 * rho ** 2 - 1)).astype(np.float32)
            radial = (math.sqrt(8) * (3 * rho ** 3 - 2 * rho)).astype(np.float32)
            z7, z8 = radial * np.sin(theta), radial * np.cos(theta)
            # tilt removal by projection onto u and v over the pupil
            nu = (u * m) / max(float((u * u * m).sum()), 1e-9)
            nv = (v * m) / max(float((v * v * m).sum()), 1e-9)
            self._pup = (u, v, m, z4, z7, z8, nu, nv)
            self._pupil_key = key
        return self._pup

    def _phase_screen(self, npup: int, r0_m: float):
        """Big periodic Kolmogorov screen (radians at 550 nm); a window of it drifts each frame."""
        key = (npup, round(r0_m, 4))
        if key != self._screen_key:
            n = 4 * npup
            dx = self.aperture_mm * 1e-3 / npup
            f = np.fft.fftfreq(n, dx).astype(np.float32)
            fx, fy = np.meshgrid(f, f)
            ff = np.hypot(fx, fy)
            ff[0, 0] = 1.0
            psd = 0.023 * r0_m ** (-5 / 3) * ff ** (-11 / 3)
            psd[0, 0] = 0.0
            amp = np.sqrt(psd) / (n * dx)
            spec = np.dstack([self.rng.standard_normal((n, n)).astype(np.float32) * amp,
                              self.rng.standard_normal((n, n)).astype(np.float32) * amp])
            scr = cv2.dft(spec, flags=cv2.DFT_INVERSE | cv2.DFT_REAL_OUTPUT)  # unscaled inverse = n*n*ifft
            self._screen = scr.astype(np.float32)
            self._screen_key = key
        return self._screen

    # ------------------------------------------------------------ rendering
    def render(self, defocus_px: float, coma_x: float, coma_y: float, obstruction: float,
               arcsec_per_px: float, seeing_fwhm_arcsec: float, dt: float = 0.033,
               wind_m_s: float = 8.0, exposure_s: float = 0.01, sub_frames: int = 1) -> tuple[np.ndarray, float]:
        """Star image at camera scale (float32, arbitrary units, same flux for the same optics).

        Returns (image, half size in camera pixels). The seeing changes during the exposure;
        ``sub_frames`` short sub-exposures are averaged to show that (more is smoother but slower).
        coma_x / coma_y are Zernike coma coefficients in waves RMS at 550 nm.
        """
        lod_px = self.lambda_over_d_arcsec() / arcsec_per_px  # camera px per lambda/D
        R_lod = max(defocus_px, 0.0) / lod_px  # ring radius in lambda/D
        w_pv = R_lod / 4.0  # radius = 4 * W_pv  (lambda/D units)
        if w_pv < 0.25:  # in focus: fine sampling of the Airy pattern
            q, npup = 3, 192  # a wide field (96 λ/D) so the spider's spikes show on bright stars
            a4 = 0.0
        else:
            q = 2
            # >= 12 pupil samples per wave of defocus keeps the phase from aliasing
            npup = int(min(384, max(64, math.ceil(12 * w_pv / 16) * 16)))
            a4 = min(w_pv, npup / 12) / (2 * math.sqrt(3))
        nfft = npup * q
        u, v, m, z4, z7, z8, nu, nv = self._pupil(npup, obstruction)
        W = a4 * z4 + coma_y * z7 + coma_x * z8  # waves at 550 nm

        # half size of the image we keep, in fft pixels (ring plus diffraction/seeing margin)
        seeing_lod = seeing_fwhm_arcsec / self.lambda_over_d_arcsec()
        keep = int(min(nfft // 2 - 2, (4 * w_pv + 3 * max(seeing_lod, 1.0) + 6) * q))
        if w_pv < 0.25:
            keep = nfft // 2 - 2  # in focus: room for the spider's diffraction spikes
        out = np.zeros((2 * keep, 2 * keep), np.float32)
        field = np.zeros((nfft, nfft, 2), np.float32)
        c = nfft // 2
        has_seeing = seeing_fwhm_arcsec > 0.05
        steps = max(1, int(sub_frames)) if has_seeing else 1
        if has_seeing:
            r0 = 0.98 * 550e-9 / (seeing_fwhm_arcsec / ARCSEC)
            big = self._phase_screen(npup, r0)
            n = big.shape[0]
            idx = np.arange(npup)
            # the air moves this far (in pupil samples) during each part of the exposure
            step = np.array([1.0, 0.37]) * wind_m_s * max(exposure_s, dt) / steps / (self.aperture_mm * 1e-3 / npup)
        for _ in range(steps):
            phase_w = W
            if has_seeing:
                self._pos += step
                ix, iy = int(self._pos[0]) % n, int(self._pos[1]) % n
                win = big[np.ix_((iy + idx) % n, (ix + idx) % n)]  # periodic screen: wrap around
                win = win - float((win * nu).sum()) * u - float((win * nv).sum()) * v  # remove tilt
                phase_w = W + win / (2 * math.pi)  # waves at 550 nm
            for lam, wt in zip(WAVELENGTHS_NM, WEIGHTS, strict=True):
                ph = (2 * math.pi * 550.0 / lam) * phase_w
                field[:npup, :npup, 0] = m * np.cos(ph)
                field[:npup, :npup, 1] = m * np.sin(ph)
                spec = cv2.dft(field, flags=cv2.DFT_COMPLEX_OUTPUT)
                mag = cv2.magnitude(spec[..., 0], spec[..., 1])
                img = np.fft.fftshift(mag * mag)
                # longer wavelengths spread wider: zoom about the centre by lam/550, keep the middle
                s = lam / 550.0
                M = np.float32([[s, 0, (1 - s) * c - (c - keep)], [0, s, (1 - s) * c - (c - keep)]])
                out += (wt / steps) * cv2.warpAffine(img, M, (2 * keep, 2 * keep), flags=cv2.INTER_LINEAR)
        # fade the outer edge of the box, so no square border shows when the star is bright
        yy, xx = np.mgrid[0:2 * keep, 0:2 * keep].astype(np.float32) - (keep - 0.5)
        rr = np.sqrt(xx * xx + yy * yy) / keep
        # (only outside the ring itself: the taper starts past the geometric ring edge)
        t0 = 0.75 if w_pv < 0.25 else min(0.97, (4 * w_pv + 2) * q / keep)
        out *= np.clip((1.0 - rr) / max(1.0 - t0, 0.02), 0.0, 1.0) ** 2
        # to camera pixels: fft pixel = (lambda/D)/q
        zoom = lod_px / q
        if a4 > 0 and w_pv > npup / 12:  # beyond what we sample: stretch the pattern to the requested size
            zoom *= w_pv / (npup / 12)
        size = max(8, 2 * int(round(keep * zoom)))  # even, so the centre is well defined
        cam = cv2.resize(out, (size, size), interpolation=cv2.INTER_AREA if zoom < 1 else cv2.INTER_LINEAR)
        cam *= 1.0 / max(zoom * zoom, 1e-9)  # keep total flux independent of the image scale
        return cam, size / 2


def coma_for_offset(rel_offset: float, defocus_waves_rms: float, obstruction: float) -> float:
    """Zernike coma (waves RMS) that shifts the shadow by ``rel_offset`` of the ring radius.

    Ray optics on Z4 + Z8: the ring centre moves by 2*sqrt(8)*(6 rho^2 - 2)*c and the ring radius is
    8*sqrt(3)*a4 (both in lambda/D); the shadow edge is at rho = obstruction. A positive coefficient
    moves the shadow towards -x, hence the minus sign.
    """
    k = 12 * math.sqrt(8) * (1 - obstruction ** 2) / (8 * math.sqrt(3))
    return -rel_offset * defocus_waves_rms / k
