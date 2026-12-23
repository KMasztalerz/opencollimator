"""Real background stars for the simulator.

When the simulated telescope points at a star, the stars around it are taken from the Gaia DR3
catalogue (through the CDS VizieR service, cached on disk) and drawn faintly behind the main star,
over the field of view plus a 20 % border so drift and slews bring them in and out like on a real
night. Offline, or before the download finishes, a random field with realistic star counts is used.

Only the target's coordinates are sent; nothing else. Background stars are cheap: one defocused-disc
stamp per optics setting, scaled by brightness, no diffraction model or turbulence.
"""
from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

VIZIER = "https://vizier.cds.unistra.fr/viz-bin/asu-tsv"
MAG_LIMIT = 17.0
MAX_STARS = 400
BORDER = 0.2  # extra field around the view, each side, as a fraction of the view
DEFAULT_TARGET = (279.2347, 38.7837, 0.03)  # Vega: where the simulator points before any GoTo


@dataclass
class FieldStar:
    east: float  # arcsec from the target, towards east
    north: float  # arcsec from the target, towards north
    mag: float


def cache_dir() -> Path:
    from .config import Settings

    return Settings.path().parent / "starfields"


def parse_asu_tsv(text: str, ra0: float, dec0: float) -> list[FieldStar]:
    """Parse VizieR's tab-separated answer (comments, header, units and dash lines, then rows)."""
    out: list[FieldStar] = []
    cosd = math.cos(math.radians(dec0))
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        try:
            ra, dec, mag = float(parts[0]), float(parts[1]), float(parts[2])
        except ValueError:
            continue  # header, units and dash lines
        east = ((ra - ra0 + 180.0) % 360.0 - 180.0) * cosd * 3600.0
        north = (dec - dec0) * 3600.0
        if math.hypot(east, north) < 3.0 or mag < 6.0:  # the target itself
            continue
        out.append(FieldStar(east, north, mag))
    out.sort(key=lambda s: s.mag)
    return out[:MAX_STARS]


def fetch_gaia(ra: float, dec: float, radius_deg: float, timeout: float = 15.0) -> list[FieldStar]:
    import requests

    params = {"-source": "I/355/gaiadr3", "-c": f"{ra:.5f} {dec:+.5f}", "-c.rd": f"{radius_deg:.4f}",
              "-out": "RA_ICRS,DE_ICRS,Gmag", "Gmag": f"<{MAG_LIMIT:g}", "-out.max": str(MAX_STARS * 2),
              "-sort": "Gmag"}
    r = requests.get(VIZIER, params=params, timeout=timeout, headers={"User-Agent": "OpenCollimator simulator"})
    r.raise_for_status()
    return parse_asu_tsv(r.text, ra, dec)


def synthetic_field(radius_deg: float, seed: int, mag_limit: float = MAG_LIMIT) -> list[FieldStar]:
    """Random stars with roughly the sky's average counts: about 60 per square degree to mag 11.5,
    rising 0.34 dex per magnitude (Tycho-2 to Gaia averages)."""
    rng = np.random.default_rng(seed)
    area = math.pi * radius_deg ** 2
    n = int(rng.poisson(61.0 * 10 ** (0.34 * (mag_limit - 11.5)) * area))
    n = min(n, MAX_STARS)
    # magnitudes from the same cumulative law: N(<m) ~ 10**(0.34 m)
    u = rng.uniform(0, 1, n)
    mags = mag_limit + np.log10(np.maximum(u, 1e-9)) / 0.34
    r = radius_deg * 3600 * np.sqrt(rng.uniform(0, 1, n))
    a = rng.uniform(0, 2 * math.pi, n)
    stars = [FieldStar(float(r[i] * math.cos(a[i])), float(r[i] * math.sin(a[i])), float(mags[i]))
             for i in range(n) if mags[i] > 6]
    stars.sort(key=lambda s: s.mag)
    return stars


def identify(ra_deg: float, dec_deg: float) -> tuple[float, float, float]:
    """GoTo targets are in today's coordinates; the catalogue is J2000/ICRS. When the target is one of
    the bundled bright stars (within 0.5 deg), use its catalogue position and magnitude."""
    from .astro import bright_stars, separation_deg

    best, dist = None, 0.5
    for s in bright_stars():
        d = separation_deg(ra_deg, dec_deg, s.ra_deg, s.dec_deg)
        if d < dist:
            best, dist = s, d
    if best is None:
        return ra_deg, dec_deg, 2.0
    return best.ra_deg, best.dec_deg, best.vmag


class StarField:
    """Keeps the sky model's background stars in step with where the simulated telescope points."""

    def __init__(self, sky, online: bool = True, fetch=fetch_gaia):
        self.sky = sky
        self.online = online
        self._fetch = fetch
        self.target: tuple[float, float, float] | None = None
        self.source = ""  # "Gaia DR3", "cached", "random (offline)"
        self._gen = 0

    def radius_deg(self) -> float:
        s = self.sky
        half_diag = 0.5 * math.hypot(s.width, s.height) * s.arcsec_per_px / 3600.0
        return min(0.5, max(0.05, half_diag * (1 + 2 * BORDER)))

    def set_target(self, ra: float, dec: float, mag: float = 2.0, wait: bool = False) -> None:
        self.target = (ra, dec, mag)
        self._gen += 1
        gen = self._gen
        radius = self.radius_deg()
        seed = int((ra * 1000) % 100000) * 7 + int((dec + 90) * 1000)
        with self.sky.lock:
            self.sky.field_target_mag = mag
            self.sky.field_stars = synthetic_field(radius, seed)
        self.source = "random (offline)"
        cached = self._cache_path(ra, dec, radius)
        try:
            stars = [FieldStar(*v) for v in json.loads(cached.read_text())]
            self._install(stars, gen, "cached Gaia DR3")
            return
        except (OSError, ValueError, TypeError):
            pass
        if not self.online or os.environ.get("OPENCOLLIMATOR_OFFLINE"):
            return

        def work():
            try:
                stars = self._fetch(ra, dec, radius)
            except Exception:  # noqa: BLE001 - offline or service down: keep the random field
                return
            try:
                cached.parent.mkdir(parents=True, exist_ok=True)
                cached.write_text(json.dumps([[s.east, s.north, s.mag] for s in stars]))
            except OSError:
                pass
            self._install(stars, gen, "Gaia DR3")

        t = threading.Thread(target=work, daemon=True)
        t.start()
        if wait:
            t.join()

    def _install(self, stars, gen: int, source: str) -> None:
        if gen != self._gen:
            return  # the telescope has moved on
        with self.sky.lock:
            self.sky.field_stars = stars
        self.source = source

    @staticmethod
    def _cache_path(ra: float, dec: float, radius: float) -> Path:
        return cache_dir() / f"{ra:.3f}_{dec:+.3f}_{radius:.3f}.json"


def disc_stamp(R: float, obstruction: float, seeing_px: float) -> tuple[np.ndarray, int]:
    """Unit-sum image of one background star: a defocused disc with its central shadow, or a seeing
    blob in focus."""
    import cv2

    sig = max(seeing_px, 0.7)
    half = int(math.ceil(max(R, 0.0) + 3 * sig)) + 1
    yy, xx = np.mgrid[-half:half + 1, -half:half + 1].astype(np.float32)
    r = np.hypot(xx, yy)
    if R > 2:
        img = ((r <= R) & (r >= R * obstruction)).astype(np.float32)
        img = cv2.GaussianBlur(img, (0, 0), sig)
    else:
        img = np.exp(-(r ** 2) / (2 * sig ** 2)).astype(np.float32)
    img /= max(float(img.sum()), 1e-9)
    return img, half


#: total light of a magnitude-10 star in 1 s at gain 100 through a 203 mm aperture, in the simulator's
#: frame units (1 = full scale). Chosen so field stars look as on a real camera: mag 10-12 clear in a
#: second, mag 14-15 only just above the noise. (The main star is drawn brighter than photometry says,
#: so it can be collimated at 10 ms; field stars do not follow it.)
FLUX_MAG10 = 8.0


def field_flux(mag10_scale: float, exposure_ms: float, gain: float, aperture_mm: float) -> float:
    return mag10_scale * exposure_ms / 1000.0 * gain / 100.0 * (aperture_mm / 203.0) ** 2


def draw_field(frame: np.ndarray, stars, sx: float, sy: float, scale_arcsec_px: float, angle_rad: float,
               flux_mag10: float, stamp: np.ndarray, half: int) -> None:
    """Add the background stars to ``frame`` (in place), placed relative to the main star at (sx, sy)."""
    if not stars or flux_mag10 <= 0:
        return
    h, w = frame.shape
    ex, ey = math.cos(angle_rad), math.sin(angle_rad)
    nx, ny = -ey, ex
    for s in stars:
        x = sx + (s.east * ex + s.north * nx) / scale_arcsec_px
        y = sy + (s.east * ey + s.north * ny) / scale_arcsec_px
        xi, yi = int(round(x)), int(round(y))
        x0, y0 = xi - half, yi - half
        X0, Y0 = max(0, x0), max(0, y0)
        X1, Y1 = min(w, x0 + 2 * half + 1), min(h, y0 + 2 * half + 1)
        if X1 <= X0 or Y1 <= Y0:
            continue
        flux = flux_mag10 * 10 ** (-0.4 * (s.mag - 10.0))
        frame[Y0:Y1, X0:X1] += stamp[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0] * np.float32(flux)
