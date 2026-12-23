"""Point spread function measurements for an in-focus star."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

SIGMA_TO_FWHM = 2.0 * np.sqrt(2.0 * np.log(2.0))


@dataclass
class PSFResult:
    fwhm_px: float
    fwhm_x_px: float
    fwhm_y_px: float
    ellipticity: float  # 1 - minor/major
    angle_deg: float
    hfd_px: float  # half flux diameter
    peak: float
    saturated: bool

    def fwhm_arcsec(self, scale: float) -> float:
        return self.fwhm_px * scale


def measure_psf(crop: np.ndarray, background: float, max_adu: float,
                saturation_fraction: float = 0.98, noise: float = 0.0) -> PSFResult | None:
    """Measure FWHM from intensity-weighted second moments and the HFD.

    Second moments are robust and fast; they match a Gaussian fit closely for
    well-sampled stars and degrade gracefully for seeing-blurred ones.
    """
    img = np.asarray(crop, dtype=np.float32) - background
    if img.size < 9:
        return None
    peak = float(img.max())
    if peak <= 0:
        return None
    # ignore faint wings that are mostly noise
    w = np.where(img > max(0.05 * peak, 3.0 * noise), img, 0.0)
    # keep only pixels connected to the core: stray noise far away would inflate the moments
    n, labels = cv2.connectedComponents((w > 0).astype(np.uint8), connectivity=8)
    py, px = np.unravel_index(int(np.argmax(img)), img.shape)
    if n > 2:
        w = np.where(labels == labels[py, px], w, 0.0)
    total = float(w.sum())
    if total <= 0:
        return None
    ys, xs = np.mgrid[0:img.shape[0], 0:img.shape[1]].astype(np.float32)
    cx = float((xs * w).sum() / total)
    cy = float((ys * w).sum() / total)
    dx, dy = xs - cx, ys - cy
    mxx = float((dx * dx * w).sum() / total)
    myy = float((dy * dy * w).sum() / total)
    mxy = float((dx * dy * w).sum() / total)
    # eigenvalues of the covariance matrix
    tr = mxx + myy
    det = mxx * myy - mxy * mxy
    disc = max(tr * tr / 4 - det, 0.0)
    l1 = tr / 2 + np.sqrt(disc)
    l2 = max(tr / 2 - np.sqrt(disc), 1e-6)
    # the 5% cut truncates a Gaussian; correct the variance for it
    corr = 1.0 / 0.80
    s1, s2 = np.sqrt(l1 * corr), np.sqrt(l2 * corr)
    angle = 0.5 * np.degrees(np.arctan2(2 * mxy, mxx - myy))
    # half flux diameter
    r = np.sqrt(dx * dx + dy * dy).ravel()
    flux = np.clip(img, 0, None).ravel()
    order = np.argsort(r)
    cum = np.cumsum(flux[order])
    if cum[-1] > 0:
        idx = int(np.searchsorted(cum, cum[-1] / 2))
        hfd = 2.0 * float(r[order][min(idx, len(r) - 1)])
    else:
        hfd = float("nan")
    sat = (peak + background) >= saturation_fraction * max_adu
    return PSFResult(
        fwhm_px=float(SIGMA_TO_FWHM * np.sqrt(s1 * s2)),
        fwhm_x_px=float(SIGMA_TO_FWHM * np.sqrt(mxx * corr)),
        fwhm_y_px=float(SIGMA_TO_FWHM * np.sqrt(myy * corr)),
        ellipticity=float(1.0 - s2 / s1) if s1 > 0 else float("nan"),
        angle_deg=float(angle),
        hfd_px=hfd,
        peak=peak + background,
        saturated=bool(sat),
    )
