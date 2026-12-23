"""Star detection, background estimation and cropping."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

try:  # OpenCV is optional for the pure analysis layer
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None


@dataclass
class Background:
    level: float
    sigma: float
    step: float = 0.0  # rounding step of the camera's numbers (1 for a single 8-bit frame), 0 = not known


@dataclass
class StarLocation:
    x: float  # centroid, full-frame pixels
    y: float
    peak: float
    flux: float
    radius: float  # approximate radius of the illuminated area, px


def to_float(frame: np.ndarray) -> np.ndarray:
    """Return a 2-D float32 luminance image from any camera frame."""
    a = np.asarray(frame)
    if a.ndim == 3:
        if a.shape[2] == 4:
            a = a[:, :, :3]
        a = a.mean(axis=2)
    return a.astype(np.float32, copy=False)


def _clipped(sample: np.ndarray, iterations: int) -> Background:
    med = float(np.median(sample))
    sigma = 1.4826 * float(np.median(np.abs(sample - med)))
    if sigma < 1e-6:  # flat (clipped or quantised) background: fall back to the plain scatter
        sigma = float(np.std(sample))
    for _ in range(iterations):
        keep = np.abs(sample - med) < 3.0 * max(sigma, 1e-6)
        if keep.sum() < 16:
            break
        kept = sample[keep]
        new_med, new_sigma = float(np.median(kept)), float(np.std(kept))
        if abs(new_med - med) < 1e-3 and abs(new_sigma - sigma) < 1e-3:
            break
        med, sigma = new_med, new_sigma
    return Background(med, max(sigma, 1e-3))


def rounded_background(img: np.ndarray, bg: Background, step: float) -> Background:
    """Background of a frame whose numbers are rounded to ``step``.

    In 8 bit at low gain the whole sky sits on one or two numbers. Its noise then measures as zero, and its
    median is up to half a step off the true level, enough to make the sky itself look like a huge faint
    star. The mean does not have that problem, and rounding alone gives a noise of 0.29 of a step.
    """
    sigma = max(bg.sigma, 0.3 * step)
    if bg.sigma > 1.5 * step:
        return Background(bg.level, sigma, step)
    k = max(1, int(np.sqrt(img.size / 60_000)))
    a = img[::k, ::k]
    near = a[np.abs(a - bg.level) < 3.0 * max(sigma, 0.7 * step)]
    return Background(float(near.mean()) if near.size > 16 else bg.level, sigma, step)


def _dark_tiles(a: np.ndarray, step: int, tiles: int = 12) -> Background | None:
    """Background from the darkest quarter of a grid of tiles (median level, MAD noise per tile)."""
    sub = a[::step, ::step]
    h, w = sub.shape
    th, tw = h // tiles, w // tiles
    if th < 4 or tw < 4:
        return None
    blocks = sub[: th * tiles, : tw * tiles].reshape(tiles, th, tiles, tw).swapaxes(1, 2).reshape(tiles * tiles, -1)
    med = np.median(blocks, axis=1)
    mad = 1.4826 * np.median(np.abs(blocks - med[:, None]), axis=1)
    dark = np.argsort(med)[: max(4, len(med) // 4)]
    sigma = float(np.median(mad[dark]))
    if sigma < 1e-6:
        sigma = float(np.median(blocks[dark].std(axis=1)))
    return Background(float(np.median(med[dark])), max(sigma, 1e-3))


def estimate_background(img: np.ndarray, iterations: int = 5) -> Background:
    """Sigma-clipped background level and noise, computed on a subsample.

    Starts from the median and the MAD (median absolute deviation), which stay
    on the background even when a big defocused star fills a third of the frame.
    A plain standard deviation would include the star, and clipping at 3 of
    those sigmas would then never remove it. When the star (or a glow around it)
    covers most of the view, even the median lands on the star, so the darkest
    quarter of a 12 x 12 grid of tiles is measured too and used when it is
    clearly darker. Both happen in real recordings with a small region of interest.
    """
    a = np.asarray(img, dtype=np.float32)
    step = max(1, int(np.sqrt(a.size / 60_000)))
    bg = _clipped(a[::step, ::step].ravel(), iterations)
    dark = _dark_tiles(a, step)
    if dark is not None and dark.level < bg.level - 3.0 * dark.sigma:
        return dark
    return bg


def _glow_map(img: np.ndarray, tiles: int = 24) -> np.ndarray | None:
    """Light that comes in from the border of the frame (amplifier glow), as a smooth image.

    Medians of a grid of tiles, then a morphological reconstruction from the border: brightness that can be
    reached from the border without going through darker sky is kept, a star surrounded by sky is not.
    """
    h, w = img.shape
    step = max(1, int(np.sqrt(img.size / 60_000)))
    sub = img[::step, ::step]
    th, tw = sub.shape[0] // tiles, sub.shape[1] // tiles
    if th < 4 or tw < 4:
        return None
    med = np.median(sub[: th * tiles, : tw * tiles].reshape(tiles, th, tiles, tw).swapaxes(1, 2)
                    .reshape(tiles, tiles, -1), axis=2).astype(np.float32)
    glow = np.full_like(med, med.min())
    glow[0], glow[-1], glow[:, 0], glow[:, -1] = med[0], med[-1], med[:, 0], med[:, -1]
    for _ in range(3 * tiles):
        grown = np.minimum(cv2.dilate(glow, np.ones((3, 3), np.uint8)), med)
        if np.array_equal(grown, glow):
            break
        glow = grown
    return cv2.resize(glow, (w, h), interpolation=cv2.INTER_LINEAR)


def _smooth(img: np.ndarray, k: int) -> np.ndarray:
    if cv2 is not None:
        return cv2.blur(img, (k, k))
    pad = k // 2
    p = np.pad(img, pad, mode="edge")
    c = p.cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    return (s / (k * k))[: img.shape[0], : img.shape[1]]


def flatten_background(img: np.ndarray, bg: Background, tiles: int = 12) -> np.ndarray | None:
    """Remove a smooth sky gradient (moonlight, street lights, twilight); None when the sky is already flat.

    A gradient of a few noise sigmas across the frame puts half the sky above the star threshold, and the
    star is then lost in one huge "object". A quadratic surface is fitted to the medians of a grid of tiles,
    dropping the tiles that stand above it (the star, however big) until the rest agree. The result keeps
    the level ``bg.level``.
    """
    if cv2 is None:  # pragma: no cover
        return None
    h, w = img.shape
    step = max(1, int(np.sqrt(img.size / 60_000)))
    sub = img[::step, ::step]
    th, tw = sub.shape[0] // tiles, sub.shape[1] // tiles
    if th < 4 or tw < 4:
        return None
    med = np.median(sub[: th * tiles, : tw * tiles].reshape(tiles, th, tiles, tw).swapaxes(1, 2)
                    .reshape(tiles * tiles, -1), axis=1)
    tol = max(0.5 * bg.sigma, 0.3)
    if np.percentile(med, 75) - np.percentile(med, 5) < 1.5 * tol:
        return None  # flat: nearly every frame ends here
    c = (np.arange(tiles) + 0.5) / tiles * 2 - 1
    x, y = (q.ravel() for q in np.meshgrid(c * tw * tiles / sub.shape[1], c * th * tiles / sub.shape[0]))
    basis = np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], 1)
    keep = med <= np.percentile(med, 70)
    for _ in range(12):
        coef, *_ = np.linalg.lstsq(basis[keep], med[keep], rcond=None)
        res = med - basis @ coef
        new = res < max(2.0 * float(np.median(np.abs(res[keep]))) * 1.4826, tol)
        if new.sum() < 40 or (new == keep).all():
            break
        keep = new
    res = med[keep] - basis[keep] @ coef
    # trust the surface only when it describes most of the sky, on every side of the frame
    sides = (x < -0.3, x > 0.3, y < -0.3, y > 0.3)
    if keep.sum() < 0.45 * len(med) or float(np.std(res)) > 1.5 * tol or min(int(keep[q].sum()) for q in sides) < 8:
        return None
    if float(np.ptp(basis @ coef)) < 1.5 * tol:
        return None
    yy = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    xx = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
    k = [np.float32(q) for q in coef]
    # by rows and columns: much faster than building the full basis for megapixel frames
    surf = (k[0] + k[2] * yy + k[5] * yy * yy) + (k[1] * xx + k[3] * xx * xx) + (k[4] * yy) * xx
    return img - surf + np.float32(bg.level)


def remove_hot_pixels(img: np.ndarray, sigma: float, k: float = 6.0, level: float | None = None) -> np.ndarray:
    """Replace isolated bright pixels (hot pixels, cosmic rays) with the median of their neighbours.

    A pixel is replaced when it is ``k`` noise sigmas above the 3x3 median. A sharp star on big pixels is
    only 2-3 px wide and its peak looks almost like that, so with ``level`` (the sky background) given, a
    peak that has its neighbours lit in proportion is kept: that is light, not a defect.
    """
    if cv2 is None:  # pragma: no cover
        return img
    a = np.ascontiguousarray(img, dtype=np.float32)
    med = cv2.medianBlur(a, 3)
    hot = (a - med) > max(k * sigma, 1e-6)
    if not hot.any():
        return a if level is None else _remove_hot_clusters(a, sigma, level)
    ys, xs = np.nonzero(hot)
    if level is not None and len(ys) < 50_000:
        glow = med[ys, xs] - level
        # clearly lit neighbours all around are proof enough even for a star less than 1.5 px wide
        ratio = np.where(glow > 10.0 * sigma, 8.0, 3.5)
        soft = (glow > max(2.0 * sigma, 1e-6)) & (a[ys, xs] - med[ys, xs] < ratio * glow)
        if soft.any():
            # inside a big defocused star the neighbours are lit as well: there the wider surroundings are
            # as bright as the neighbours, next to a small star they are dark
            sy, sx = ys[soft], xs[soft]
            pad = cv2.copyMakeBorder(a, 3, 3, 3, 3, cv2.BORDER_REPLICATE)
            off = [(j, i) for j in range(-3, 4) for i in range(-3, 4) if max(abs(i), abs(j)) == 3]
            far = np.median(np.stack([pad[sy + 3 + j, sx + 3 + i] for j, i in off]), axis=0) - level
            star = np.zeros(len(ys), bool)
            star[np.nonzero(soft)[0]] = far < 0.35 * glow[soft]
            ys, xs = ys[~star], xs[~star]
    out = a.copy()
    out[ys, xs] = med[ys, xs]
    return out if level is None else _remove_hot_clusters(out, sigma, level)


def _remove_hot_clusters(a: np.ndarray, sigma: float, level: float) -> np.ndarray:
    """Replace groups of 2 to 12 hot pixels on dark sky, told from a sharp star by the dark pixels around them."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats((a > level + max(10.0 * sigma, 1e-6)).astype(np.uint8),
                                                           connectivity=8)
    small = np.nonzero(stats[1:, cv2.CC_STAT_AREA] <= 12)[0] + 1
    if not len(small) or len(small) > 1000:
        return a
    out = a
    h, w = a.shape
    kernel = np.ones((3, 3), np.uint8)
    for i in small:
        x, y, bw, bh, _ = stats[i]
        x0, y0, x1, y1 = max(0, x - 1), max(0, y - 1), min(w, x + bw + 1), min(h, y + bh + 1)
        core = labels[y0:y1, x0:x1] == i
        box = a[y0:y1, x0:x1]
        rim = box[(cv2.dilate(core.astype(np.uint8), kernel) > 0) & ~core] - level
        # judged right beside the bright part: a bright sharp star is dark again a few pixels further out
        peak = float(box[core].max() - level)
        bright = core & (box - level > 0.3 * peak)
        beside = box[(cv2.dilate(bright.astype(np.uint8), kernel) > 0) & ~bright] - level
        if float(beside.mean()) < max(0.05 * peak, sigma):
            if out is a:
                out = a.copy()
            out[y0:y1, x0:x1][core] = level + float(np.median(rim))
    return out


def _is_defect(raw: np.ndarray, mask: np.ndarray, x: int, y: int, bw: int, bh: int, sigma: float,
               lit_part: float = 0.04) -> bool:
    """A small group of hot pixels: bright pixels with dark ones right beside them.

    Star light is spread by the telescope and the air, so the pixels around the bright core of even the
    sharpest star are lit; around a defect they are at the sky level.
    """
    x0, y0 = max(0, x - 2), max(0, y - 2)
    box = raw[y0:y + bh + 2, x0:x + bw + 2]
    inside = mask[y0:y + bh + 2, x0:x + bw + 2]
    peak = float(box[inside].max()) if inside.any() else 0.0
    core = ((box > 0.35 * peak) & inside).astype(np.uint8)
    n = int(core.sum())
    if n > 30 or max(bw, bh) > 48 or peak <= 8 * sigma:  # big objects, and faint ones where the test means nothing
        return False
    rim = cv2.dilate(core, np.ones((3, 3), np.uint8)) - core
    lit = box[rim > 0]
    return lit.size > 0 and float(np.mean(lit)) < max(lit_part * peak, 1.0 * sigma)


def _is_edge_glow(sm: np.ndarray, comp: np.ndarray, stat: np.ndarray, k: int) -> bool:
    """Light leaking in at the border (amplifier glow, a lit corner), as opposed to a star cut by the border.

    A star in or out of focus has an edge as sharp as the seeing; a glow fades over hundreds of pixels.
    """
    h, w = sm.shape
    x, y, bw, bh, area = stat
    if (x > 0 and y > 0 and x + bw < w and y + bh < h) or area < 0.002 * h * w:
        return False
    box, inside = sm[y:y + bh, x:x + bw], comp[y:y + bh, x:x + bw]
    peak = float(box[inside].max())
    steepest = 0.0
    for a, m in ((box, inside), (box.T, inside.T)):
        if a.shape[1] > 2 * k:
            both = m[:, 2 * k:] & m[:, :-2 * k]
            if both.any():
                steepest = max(steepest, float(np.percentile(np.abs(a[:, 2 * k:] - a[:, :-2 * k])[both], 97)))
    return steepest < 0.3 * peak


def find_star(img: np.ndarray, bg: Background | None = None, k_sigma: float = 5.0,
              hint: tuple[float, float] | None = None, hint_radius: float = 0,
              min_radius: float = 0.0, _glow_peak: float = 0.0) -> StarLocation | None:
    """Locate the brightest extended object (in or out of focus).

    The search runs on a block-smoothed image so that a defocused donut with a
    dark centre is still found as one object. Objects smaller than ``min_radius``
    pixels (hot pixels, noise) are ignored. If ``hint`` is given, only the
    region around it is searched (used to follow a selected star).
    """
    img = to_float(img)
    if bg is None:
        bg = estimate_background(img)
    h, w = img.shape
    x0 = y0 = 0
    sub = img
    if hint is not None and hint_radius > 0:
        x0 = int(max(0, hint[0] - hint_radius))
        y0 = int(max(0, hint[1] - hint_radius))
        x1 = int(min(w, hint[0] + hint_radius))
        y1 = int(min(h, hint[1] + hint_radius))
        if x1 - x0 > 8 and y1 - y0 > 8:
            sub = img[y0:y1, x0:x1]
    k = max(3, (min(sub.shape) // 64) | 1)
    sm = _smooth(sub - bg.level, k)
    thr = k_sigma * bg.sigma / np.sqrt(k)  # noise drops with averaging
    if float(sm.max()) < thr:
        return None
    if cv2 is None:  # pragma: no cover
        py, px = divmod(int(np.argmax(sm)), sm.shape[1])
        blob = sm > max(thr, 0.15 * sm[py, px])
    else:
        # every object above the noise; keep the brightest one that is large enough to be a star
        n, labels, stats, _ = cv2.connectedComponentsWithStats((sm > thr).astype(np.uint8), connectivity=8)
        if n <= 1:
            return None
        flux = np.bincount(labels.ravel(), weights=np.clip(sm, 0, None).ravel(), minlength=n)
        flux[0] = 0
        raw = sub - bg.level
        best = -1
        for cand in np.argsort(flux)[::-1][:20]:  # brightest first; small objects (hot pixels) are skipped
            if flux[cand] <= 0:
                break
            if min_radius <= 0:
                best = int(cand)
                break
            x, y, bw, bh, _ = stats[cand]
            comp = labels == cand
            if _is_defect(raw, comp, x, y, bw, bh, bg.sigma):
                continue
            if _glow_peak:  # skip what is left of the glow, mostly in the outermost pixels
                border = x == 0 or y == 0 or x + bw == w or y + bh == h
                if float(sm[comp].max()) < (0.4 if border else 0.12) * _glow_peak:
                    continue
                # the glow is gone but its photon noise is not: measure the noise right here
                near = raw[max(0, y - 24):y + bh + 24:2, max(0, x - 24):x + bw + 24:2]
                noise = 1.4826 * float(np.median(np.abs(near - np.median(near))))
                if float(sm[comp].max()) < k_sigma * noise / math.sqrt(k):
                    continue
            if (hint is None and stats[cand][cv2.CC_STAT_AREA] < 0.002 * sub.size and float(sm[comp].max()) < 3 * thr
                    and (x == 0 or y == 0 or x + bw == w or y + bh == h)):
                continue  # faint and cut by the border: the last trace of a glow, or a star nobody can use
            if hint is None and not _glow_peak and _is_edge_glow(sm, comp, stats[cand], k):
                glow = _glow_map(img)
                if glow is None:
                    continue
                # look again without the glow: it may hide the real star, or break into star-like pieces
                img = img - glow
                sky = estimate_background(img)
                if bg.step:
                    sky = rounded_background(img, sky, bg.step)
                img = _remove_hot_clusters(img, sky.sigma, sky.level)  # those the glow had hidden
                return find_star(img, sky, k_sigma, None, 0, min_radius,
                                 float(sm[comp].max()))
            box = raw[y:y + bh, x:x + bw][labels[y:y + bh, x:x + bw] == cand]
            # size = radius of the area brighter than half the object's peak (hot pixel: 1 px)
            r_half = math.sqrt(np.count_nonzero(box > 0.5 * float(box.max())) / math.pi)
            if float(sm[comp].max()) < 1.5 * bg.step and (r_half > 4 or float(box.max()) < 6 * bg.step):
                continue  # a patch of sky one number brighter than the rest: a slow gradient, rounded
            # at the lowest setting, accept the 3-pixel cores of sharp stars too: _is_defect has already
            # sorted out the hot pixels by their dark surroundings
            # (and a star so sharp that one pixel holds most of it, if its surroundings are well lit)
            peak = float(box.max())
            if r_half >= (min_radius if min_radius > 1.0 else 0.75 * min_radius) or (
                    min_radius <= 1.0 and peak > 20 * bg.sigma
                    and not _is_defect(raw, comp, x, y, bw, bh, bg.sigma, 0.06)):
                best = int(cand)
                break
        if best < 0:
            return None
        comp = labels == best
        peak = float(sm[comp].max())
        # tighten to the core of that object, as before (15 % of its peak)
        blob = comp & (sm > max(thr, 0.15 * peak))
    ys, xs = np.nonzero(blob)
    vals = np.clip(sub[ys, xs] - bg.level, 0, None)
    flux = float(vals.sum())
    if flux <= 0:
        return None
    cx = float((xs * vals).sum() / flux) + x0
    cy = float((ys * vals).sum() / flux) + y0
    radius = float(np.sqrt(blob.sum() / np.pi))
    return StarLocation(cx, cy, float(sub.max()), flux, radius)


def crop(img: np.ndarray, cx: float, cy: float, half: int) -> tuple[np.ndarray, int, int]:
    """Crop a square around (cx, cy), clipped to the frame. Returns (crop, x0, y0)."""
    h, w = img.shape[:2]
    x0 = int(round(cx)) - half
    y0 = int(round(cy)) - half
    x0c, y0c = max(0, x0), max(0, y0)
    x1c, y1c = min(w, x0 + 2 * half), min(h, y0 + 2 * half)
    return img[y0c:y1c, x0c:x1c], x0c, y0c
