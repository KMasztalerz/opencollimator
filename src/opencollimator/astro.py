"""Small positional astronomy helpers for finding a collimation star.

Accuracy goal: a few arcseconds, which is far inside a collimation camera's
field of view. Uses the IAU 1976 precession angles, proper motion from the
catalogue and the IAU 1982 sidereal time. Refraction and nutation are left out
(both are below an arcminute at the altitudes that are good for collimation).
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import resources

J2000 = 2451545.0


def julian_date(t: datetime) -> float:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp() / 86400.0 + 2440587.5


def gmst_deg(jd: float) -> float:
    """Greenwich mean sidereal time in degrees."""
    d = jd - J2000
    tc = d / 36525.0
    g = 280.46061837 + 360.98564736629 * d + 0.000387933 * tc * tc - tc ** 3 / 38710000.0
    return g % 360.0


def lst_deg(jd: float, lon_deg: float) -> float:
    """Local sidereal time in degrees (east longitude positive)."""
    return (gmst_deg(jd) + lon_deg) % 360.0


def precess(ra_deg: float, dec_deg: float, jd: float) -> tuple[float, float]:
    """J2000 mean place -> mean place of the date (IAU 1976)."""
    t = (jd - J2000) / 36525.0
    a = math.radians
    zeta = a((2306.2181 * t + 0.30188 * t * t + 0.017998 * t ** 3) / 3600)
    z = a((2306.2181 * t + 1.09468 * t * t + 0.018203 * t ** 3) / 3600)
    theta = a((2004.3109 * t - 0.42665 * t * t - 0.041833 * t ** 3) / 3600)
    ra, dec = a(ra_deg), a(dec_deg)
    A = math.cos(dec) * math.sin(ra + zeta)
    B = math.cos(theta) * math.cos(dec) * math.cos(ra + zeta) - math.sin(theta) * math.sin(dec)
    C = math.sin(theta) * math.cos(dec) * math.cos(ra + zeta) + math.cos(theta) * math.sin(dec)
    ra2 = math.atan2(A, B) + z
    dec2 = math.asin(max(-1.0, min(1.0, C)))
    return math.degrees(ra2) % 360.0, math.degrees(dec2)


def alt_az(ra_deg: float, dec_deg: float, lat_deg: float, lst: float) -> tuple[float, float]:
    """Altitude and azimuth (north = 0, east = 90) in degrees."""
    ha = math.radians((lst - ra_deg) % 360.0)
    dec, lat = math.radians(dec_deg), math.radians(lat_deg)
    sin_alt = math.sin(dec) * math.sin(lat) + math.cos(dec) * math.cos(lat) * math.cos(ha)
    alt = math.asin(max(-1.0, min(1.0, sin_alt)))
    y = -math.cos(dec) * math.sin(ha)
    x = math.sin(dec) * math.cos(lat) - math.cos(dec) * math.sin(lat) * math.cos(ha)
    return math.degrees(alt), math.degrees(math.atan2(y, x)) % 360.0


def hour_angle_h(ra_deg: float, lst: float) -> float:
    """Hour angle in hours, -12..12 (negative = east of the meridian)."""
    return ((lst - ra_deg + 180.0) % 360.0 - 180.0) / 15.0


def separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    r = math.radians
    c = (math.sin(r(dec1)) * math.sin(r(dec2))
         + math.cos(r(dec1)) * math.cos(r(dec2)) * math.cos(r(ra1 - ra2)))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def offset_position(ra_deg: float, dec_deg: float, east_deg: float, north_deg: float) -> tuple[float, float]:
    """Move a position by small offsets on the sky (east and north, in degrees)."""
    dec2 = max(-89.999, min(89.999, dec_deg + north_deg))
    ra2 = ra_deg + east_deg / max(math.cos(math.radians(dec2)), 1e-3)
    return ra2 % 360.0, dec2


def format_ra(ra_deg: float) -> str:
    h = (ra_deg % 360.0) / 15.0
    hh = int(h)
    mm = int((h - hh) * 60)
    ss = ((h - hh) * 60 - mm) * 60
    return f"{hh:02d}h {mm:02d}m {ss:04.1f}s"


def format_dec(dec_deg: float) -> str:
    sign = "-" if dec_deg < 0 else "+"
    d = abs(dec_deg)
    dd = int(d)
    mm = int((d - dd) * 60)
    ss = ((d - dd) * 60 - mm) * 60
    return f"{sign}{dd:02d}° {mm:02d}′ {ss:02.0f}″"


@dataclass(frozen=True)
class Star:
    hr: int
    name: str
    designation: str
    ra_deg: float  # J2000
    dec_deg: float
    vmag: float
    pm_ra: float  # arcsec / yr, includes cos(dec)
    pm_dec: float
    double: bool

    @property
    def label(self) -> str:
        return f"{self.name} ({self.designation})" if self.name else self.designation

    def apparent(self, jd: float) -> tuple[float, float]:
        """Mean place of the date (JNow), with proper motion."""
        years = (jd - J2000) / 365.25
        dec = self.dec_deg + self.pm_dec * years / 3600.0
        ra = self.ra_deg + self.pm_ra * years / 3600.0 / max(math.cos(math.radians(dec)), 1e-6)
        return precess(ra, dec, jd)

    def j2000_epoch_now(self, jd: float) -> tuple[float, float]:
        """J2000 equinox with proper motion applied (for mounts that take J2000)."""
        years = (jd - J2000) / 365.25
        dec = self.dec_deg + self.pm_dec * years / 3600.0
        ra = self.ra_deg + self.pm_ra * years / 3600.0 / max(math.cos(math.radians(dec)), 1e-6)
        return ra % 360.0, dec


_catalogue: list[Star] | None = None


def bright_stars() -> list[Star]:
    """The bundled bright-star list (Yale Bright Star Catalogue, V <= 4.5)."""
    global _catalogue
    if _catalogue is None:
        text = resources.files("opencollimator").joinpath("resources/bright_stars.csv").read_text(encoding="utf-8")
        rows = csv.DictReader(line for line in text.splitlines() if not line.startswith("#"))
        _catalogue = [Star(int(r["hr"]), r["name"], r["designation"], float(r["ra_deg"]), float(r["dec_deg"]),
                           float(r["vmag"]), float(r["pm_ra"]), float(r["pm_dec"]), r["double"] == "1")
                      for r in rows]
    return _catalogue


@dataclass
class Candidate:
    star: Star
    ra_deg: float  # JNow
    dec_deg: float
    alt: float
    az: float
    hour_angle_h: float
    distance_deg: float | None  # from the telescope's current position, when known

    @property
    def side(self) -> str:
        return "east" if self.hour_angle_h < 0 else "west"


def suggest(lat_deg: float, lon_deg: float, when: datetime | None = None, *,
            min_alt: float = 45.0, mag_range: tuple[float, float] = (0.5, 3.5),
            near: tuple[float, float] | None = None, avoid_meridian_h: float = 0.25,
            include_doubles: bool = False, limit: int = 12) -> list[Candidate]:
    """Bright single stars high in the sky, closest to ``near`` (JNow RA, Dec) or to the zenith.

    High stars suffer least from seeing and atmospheric dispersion. Stars just
    next to the meridian are left out because a German equatorial mount may flip
    while you collimate.
    """
    jd = julian_date(when or datetime.now(timezone.utc))
    lst = lst_deg(jd, lon_deg)
    out = []
    for s in bright_stars():
        if not (mag_range[0] <= s.vmag <= mag_range[1]) or (s.double and not include_doubles):
            continue
        ra, dec = s.apparent(jd)
        alt, az = alt_az(ra, dec, lat_deg, lst)
        if alt < min_alt:
            continue
        ha = hour_angle_h(ra, lst)
        if abs(ha) < avoid_meridian_h:
            continue
        dist = separation_deg(ra, dec, *near) if near else None
        out.append(Candidate(s, ra, dec, alt, az, ha, dist))
    if near:
        out.sort(key=lambda c: c.distance_deg)
    else:
        out.sort(key=lambda c: -c.alt)
    return out[:limit]


def spiral_offsets(rings: int) -> list[tuple[int, int]]:
    """Square spiral grid steps around (0, 0): (0,0), (1,0), (1,1), (0,1), (-1,1), ..."""
    pts = [(0, 0)]
    x = y = 0
    dx, dy = 1, 0
    run = 1
    while True:
        for _ in range(2):
            for _ in range(run):
                x, y = x + dx, y + dy
                if max(abs(x), abs(y)) > rings:
                    return pts
                pts.append((x, y))
            dx, dy = -dy, dx
        run += 1
