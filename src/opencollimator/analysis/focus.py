"""How far to defocus for collimating.

The defocused ring must be big enough that the secondary shadow is clearly
resolved through the seeing, and the image must be in the geometric regime
(5.5 waves of defocus or more) so the shadow offset follows the miscollimation. A
larger ring makes the offset smaller relative to the ring and so harder to
read. The band below sits between those limits:

* shadow radius (obstruction × ring radius) at least 2 × seeing FWHM
* ring radius at least 22 λ/D (5.5 waves of defocus): closer to focus, diffraction rings pull the shadow edge
  and the offset reads up to half too small (measured on simulated stars with a known error)
* upper end 1.6 × the lower end, and the ring must fit well inside the frame
"""
from __future__ import annotations

from dataclasses import dataclass

LAMBDA_M = 550e-9
DEFAULT_SEEING_ARCSEC = 2.5


@dataclass
class FocusTarget:
    r_min: float  # ring radius band, camera pixels
    r_max: float
    too_big_for_frame: bool = False  # the lower limit does not fit: less magnification or more binning

    @property
    def r_best(self) -> float:
        return 0.5 * (self.r_min + self.r_max)


def smallest_true_ring(aperture_mm: float, arcsec_per_px: float) -> float:
    """Ring radius (px) at 5.5 waves of defocus. A smaller ring makes a bad telescope look collimated."""
    return 22.0 * 206265.0 * LAMBDA_M / max(aperture_mm * 1e-3, 1e-3) / max(arcsec_per_px, 1e-4)


def focus_target(aperture_mm: float, obstruction: float, arcsec_per_px: float,
                 seeing_fwhm_arcsec: float | None = None, frame_short_px: int | None = None) -> FocusTarget:
    """Ring radius band (px) that is best for collimating with this telescope and seeing."""
    aps = max(arcsec_per_px, 1e-4)
    seeing = seeing_fwhm_arcsec if seeing_fwhm_arcsec and seeing_fwhm_arcsec > 0.2 else DEFAULT_SEEING_ARCSEC
    eps = max(obstruction, 0.25)  # refractors: judge the ring itself, as if a small shadow were there
    r_min = max(2.0 * (seeing / aps) / eps, smallest_true_ring(aperture_mm, aps), 6.0)
    r_max = 1.6 * r_min
    too_big = False
    if frame_short_px:
        cap = 0.35 * frame_short_px  # leave room for drift and the measuring box
        if r_max > cap:
            r_max = max(cap, 6.0)
            too_big = r_min > cap
            r_min = min(r_min, 0.7 * r_max)
    return FocusTarget(r_min, r_max, too_big)


def focus_hint(ring_radius_px: float | None, target: FocusTarget) -> tuple[str, str]:
    """(text, tone) for the user: tone is '', 'good' or 'warn'."""
    best = target.r_best
    if target.too_big_for_frame:
        return ("Ring too big for this frame: use less magnification (Barlow) or more binning", "warn")
    if ring_radius_px is None or ring_radius_px <= 2:
        return (f"Defocus until the ring radius is about {best:.0f} px", "warn")
    if ring_radius_px < target.r_min:
        return (f"Defocus more: ring {ring_radius_px:.0f} px, aim for {best:.0f} px", "warn")
    if ring_radius_px > target.r_max:
        return (f"Defocus less: ring {ring_radius_px:.0f} px, aim for {best:.0f} px", "warn")
    return ("Focus OK for collimating", "good")
