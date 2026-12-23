"""Analysis of a defocused star (the "donut").

A defocused star in an obstructed telescope shows a bright disc (the image of
the illuminated aperture) with a dark hole (the shadow of the secondary
mirror). When the optics are collimated the two are concentric. The offset
between the centre of the outer edge and the centre of the shadow is the
main collimation error signal; its direction tells which way to move the star
with the collimation screws.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Circle:
    x: float
    y: float
    r: float
    major: float
    minor: float
    angle: float

    @property
    def circularity(self) -> float:
        return float(self.minor / self.major) if self.major > 0 else 0.0


@dataclass
class DonutResult:
    outer: Circle  # crop coordinates
    inner: Circle | None
    offset_x: float  # inner centre minus outer centre, px
    offset_y: float
    obstruction: float  # inner radius / outer radius
    circularity: float  # outer edge minor/major axis
    centring_score: float  # 0..100, 100 = perfect concentric, round rings
    thin_side_deg: float  # direction of the thin side of the ring (image coords, 0 = +x, 90 = +y)
    ring_profile: np.ndarray  # ring thickness vs angle (36 samples)
    valid: bool
    shadow_contrast: float = float("nan")  # brightness in the shadow / brightness of the ring (0 = black)
    # Light centroid minus area centroid of the filled disc, px. Coma from a large collimation error piles
    # the light on one side; this points the same way as the shadow offset and keeps growing when the
    # ring itself is too lopsided to fit (simulator: 0.10 R at 10 % error, 0.24 R at 30 %, 0.27 R at 40 %).
    asymmetry_x: float = 0.0
    asymmetry_y: float = 0.0

    @property
    def asymmetry(self) -> float:
        """Brightness asymmetry as a fraction of the outer radius."""
        return math.hypot(self.asymmetry_x, self.asymmetry_y) / self.outer.r if self.outer.r > 0 else 0.0

    @property
    def delta_r(self) -> float:
        return float(math.hypot(self.offset_x, self.offset_y))

    @property
    def relative_offset(self) -> float:
        """Offset as a fraction of the outer radius (independent of defocus)."""
        return self.delta_r / self.outer.r if self.outer.r > 0 else float("nan")


def _fit(contour: np.ndarray) -> Circle | None:
    if contour is None or len(contour) < 5:
        return None
    (cx, cy), (a, b), ang = cv2.fitEllipse(contour)
    major, minor = max(a, b) / 2.0, min(a, b) / 2.0
    m = cv2.moments(contour)
    if m["m00"] > 0:  # area centroid is less noisy than the ellipse centre
        cx, cy = m["m10"] / m["m00"], m["m01"] / m["m00"]
    return Circle(float(cx), float(cy), float(math.sqrt(major * minor)), float(major), float(minor), float(ang))


def _ring_profile(ring: np.ndarray, outer: Circle, n: int = 36) -> np.ndarray:
    """Ring thickness vs angle: walk n rays from the outer centre in 0.5 px steps and count ring pixels."""
    ang = 2 * np.pi * np.arange(n) / n
    rr = np.arange(0, outer.major * 1.3, 0.5)
    xs = np.rint(outer.x + np.outer(np.cos(ang), rr)).astype(np.intp)
    ys = np.rint(outer.y + np.outer(np.sin(ang), rr)).astype(np.intp)
    inside = (xs >= 0) & (xs < ring.shape[1]) & (ys >= 0) & (ys < ring.shape[0])
    hit = np.zeros_like(inside)
    hit[inside] = ring[ys[inside], xs[inside]] != 0
    return (hit.sum(axis=1) * 0.5).astype(np.float32)


def _shadow_contrast(img: np.ndarray, outer: Circle, inner: Circle) -> float:
    """Mean brightness in the middle of the shadow divided by the median brightness of the ring."""
    # only the box around the outer circle matters
    x0, y0 = max(0, int(outer.x - outer.r)), max(0, int(outer.y - outer.r))
    x1, y1 = min(img.shape[1], int(outer.x + outer.r) + 2), min(img.shape[0], int(outer.y + outer.r) + 2)
    box = img[y0:y1, x0:x1]
    yy, xx = np.ogrid[y0:y1, x0:x1]
    r_in2 = (xx - inner.x) ** 2 + (yy - inner.y) ** 2
    r_out2 = (xx - outer.x) ** 2 + (yy - outer.y) ** 2
    hole = box[r_in2 < (0.7 * inner.r) ** 2]
    ring = box[(r_out2 < (0.9 * outer.r) ** 2) & (r_in2 > (1.2 * inner.r) ** 2)]
    if hole.size == 0 or ring.size == 0:
        return float("nan")
    level = float(np.median(ring))
    if level <= 0:
        return float("nan")
    # median, not mean: in calm air a bright diffraction spot stands in the middle of a real shadow
    return max(0.0, float(np.median(hole))) / level


def centring_score(rel_offset: float, circularity: float) -> float:
    """Combine concentricity and roundness into a 0-100 score.

    rel_offset: shadow offset / outer radius. 0.15 or more scores 0 on the
    concentricity term. circularity: minor/major of the outer edge.
    """
    conc = max(0.0, 1.0 - rel_offset / 0.15)
    rnd = max(0.0, min(1.0, (circularity - 0.80) / 0.20))
    return float(100.0 * (0.75 * conc + 0.25 * rnd))


def analyse_donut(crop: np.ndarray, background: float, noise: float,
                  threshold_fraction: float = 0.30, min_hole_fraction: float = 0.01,
                  min_hole_circularity: float = 0.70, max_shadow_contrast: float = 0.42) -> DonutResult | None:
    img = np.asarray(crop, dtype=np.float32) - background
    if img.shape[0] < 16 or img.shape[1] < 16:
        return None
    blur_sigma = max(1.0, min(img.shape) / 120.0)
    sm = cv2.GaussianBlur(img, (0, 0), blur_sigma)
    bright = float(np.percentile(sm, 99.5))
    # The noise floor is set on the blurred image (see below): a big, faint ring is dimmer than 5 raw
    # sigmas per pixel but stands far above the averaged noise, and must still be found.
    if bright <= 5 * noise / (2 * math.sqrt(math.pi) * blur_sigma):
        return None
    # Threshold relative to the typical brightness of the disc, not its brightest part: with a large
    # collimation error coma piles the light into a bright crescent on one side, and a threshold at 30 % of
    # that crescent cut away the dim side. The outer circle then shifted with the shadow and the offset
    # went back towards zero (a false "collimated" reading). For an evenly lit ring nothing changes.
    # The blur averages the pixel noise down (white noise: sigma / (2 sqrt(pi) blur_sigma)), so the noise
    # floor is set on the blurred image; the old floor of 5 raw sigmas hid the dim side of a comatic ring.
    floor = 5 * noise / (2 * math.sqrt(math.pi) * blur_sigma)
    lit = sm[sm > max(floor, 0.15 * bright)]
    level = float(np.median(lit)) if lit.size else bright
    thr = max(floor, threshold_fraction * min(bright, 1.25 * level))
    mask = (sm > thr).astype(np.uint8)
    # Spider vanes of a Newtonian or RC cut the ring into separate pieces; without this the biggest
    # piece (a quarter ring with no hole) was taken as the star. A closing as wide as ~4 % of the crop
    # (crop = 4.4 ring radii, so ~0.18 radius) bridges vanes but leaves the secondary shadow open.
    k = int(np.clip(min(img.shape) / 25, 3, 41)) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    ring = (labels == biggest).astype(np.uint8)
    ring = cv2.morphologyEx(ring, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

    contours, hierarchy = cv2.findContours(ring, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    hierarchy = hierarchy[0]
    outer_idx = max((i for i in range(len(contours)) if hierarchy[i][3] < 0),
                    key=lambda i: cv2.contourArea(contours[i]))
    outer = _fit(contours[outer_idx])
    if outer is None:
        return None
    outer_area = cv2.contourArea(contours[outer_idx])
    holes = [i for i in range(len(contours)) if hierarchy[i][3] == outer_idx]
    inner = None
    if holes:
        h = max(holes, key=lambda i: cv2.contourArea(contours[i]))
        if cv2.contourArea(contours[h]) >= min_hole_fraction * outer_area:
            inner = _fit(contours[h])

    filled = np.zeros_like(ring)
    cv2.drawContours(filled, contours, outer_idx, 1, thickness=-1)
    ys, xs = np.nonzero(filled)
    w = np.clip(sm[ys, xs], 0, None)
    asym = (0.0, 0.0)
    if w.sum() > 0:
        asym = (float((xs * w).sum() / w.sum() - xs.mean()), float((ys * w).sum() / w.sum() - ys.mean()))

    contrast = float("nan")
    if inner is not None:
        # A real secondary-mirror shadow is round and nearly black. On an unobstructed (refractor) disc,
        # seeing blotches, dust shadows and noise dip below the threshold too and make "holes" that are
        # irregular and only a little darker than the disc; their offset is noise, not collimation.
        # Real captures: true shadows 0.01-0.40 contrast and >= 0.79 roundness; refractor blotches
        # 0.35-1.0 contrast and mostly < 0.7 roundness.
        contrast = _shadow_contrast(sm, outer, inner)
        if inner.circularity < min_hole_circularity or not contrast < max_shadow_contrast:
            inner = None

    if inner is None:
        return DonutResult(outer, None, 0.0, 0.0, 0.0, outer.circularity,
                           float("nan"), float("nan"), np.zeros(36), False, contrast, *asym)

    ox, oy = inner.x - outer.x, inner.y - outer.y
    rel = math.hypot(ox, oy) / outer.r
    # ring thickness profile: walk rays from the outer centre
    profile = _ring_profile(ring, outer)
    thin = math.degrees(math.atan2(oy, ox)) % 360
    return DonutResult(
        outer=outer,
        inner=inner,
        offset_x=float(ox),
        offset_y=float(oy),
        obstruction=float(inner.r / outer.r),
        circularity=outer.circularity,
        centring_score=centring_score(rel, outer.circularity),
        thin_side_deg=float(thin),
        ring_profile=profile,
        valid=True,
        shadow_contrast=contrast,
        asymmetry_x=asym[0],
        asymmetry_y=asym[1],
    )


def spread_index(crop: np.ndarray, background: float, noise: float) -> float:
    """How the light is spread around its centre: <r^2> / <r>^2, weighted by brightness.

    A disc or ring gives 1.03-1.13 however speckled the seeing makes it, a focused star (bright in the
    middle, fading outwards) 1.2 or more. It does not depend on the size, the image scale or the brightness.
    """
    img = cv2.GaussianBlur(np.asarray(crop, dtype=np.float32) - background, (0, 0), 1.0)
    peak = float(np.percentile(img, 99.8)) if img.size > 5000 else float(img.max())
    w = np.where(img > max(0.08 * peak, 3.0 * noise), img, 0.0)
    _, labels = cv2.connectedComponents((w > 0).astype(np.uint8), connectivity=8)
    ys, xs = np.nonzero(labels == labels[np.unravel_index(int(np.argmax(img)), img.shape)])
    v = w[ys, xs]
    total = float(v.sum())
    if total <= 0:
        return float("nan")
    r = np.hypot(xs - (xs * v).sum() / total, ys - (ys * v).sum() / total)
    mean = float((r * v).sum() / total)
    return float((r * r * v).sum() / total) / mean ** 2 if mean > 0 else float("nan")


def lopsided_light(crop: np.ndarray, background: float, noise: float) -> tuple[float, float, Circle] | None:
    """Where the light sits inside the faint outline of a badly distorted star.

    With a very large collimation error the ring folds into a bright arc with a dim fan behind it. The arc
    alone looks like a small object; the outline at a few per cent of its brightness shows the whole star.
    Returns (dx, dy, outline): light centroid minus outline centroid, px. It points the way the shadow is off.
    """
    img = np.asarray(crop, dtype=np.float32) - background
    s = max(1.5, min(img.shape) / 100.0)
    sm = cv2.GaussianBlur(img, (0, 0), s)
    peak = float(np.percentile(sm, 99.8))
    thr = max(4 * noise / (2 * math.sqrt(math.pi) * s), 0.03 * peak)
    if peak <= 2 * thr:
        return None
    mask = (sm > thr).astype(np.uint8)
    k = int(np.clip(min(img.shape) / 25, 3, 41)) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    py, px = np.unravel_index(int(np.argmax(sm)), sm.shape)
    mine = [c for c in contours if cv2.pointPolygonTest(c, (float(px), float(py)), False) >= 0]
    outline = _fit(mine[0]) if mine else None
    if outline is None:
        return None
    fill = np.zeros_like(mask)
    cv2.drawContours(fill, mine, 0, 1, thickness=-1)
    ys, xs = np.nonzero(fill)
    w = np.clip(sm[ys, xs], 0, None)
    return (float((xs * w).sum() / w.sum() - xs.mean()), float((ys * w).sum() / w.sum() - ys.mean()), outline)


def ring_enhance(img8: np.ndarray) -> np.ndarray:
    """Local contrast boost that makes faint diffraction rings visible (display only)."""
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4))
    return clahe.apply(img8)
