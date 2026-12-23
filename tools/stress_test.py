"""Run the analysis on synthetic star movies with known truth and list every wrong answer.

    python tools/stress_test.py [--group typical,harsh] [--n 150] [--out DIR] [--jobs 4]

Star images come from ``synthstar.py``. The noise-free movies are kept in --cache, so a second run after a
code change only repeats the camera noise (same seeds) and the analysis. Needs scipy (in the dev extra).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from synthstar import Air, Camera, Optics, StarMovie, place  # noqa: E402

from opencollimator.analysis.pipeline import Analyzer  # noqa: E402

FRAMES, DT = 14, 0.25
SCOPES = {  # aperture mm, obstruction, vanes, vane mm, arcsec/px range
    "SCT 8": (203, 0.34, 0, 0, (0.15, 0.4)),
    "SCT 11": (280, 0.34, 0, 0, (0.12, 0.35)),
    "Newtonian 8": (200, 0.25, 4, 1.0, (0.2, 0.75)),
    "Newtonian 12": (300, 0.22, 4, 1.5, (0.15, 0.5)),
    "Newtonian 5": (130, 0.35, 3, 2.0, (0.3, 0.9)),
    "RC 8": (203, 0.47, 4, 2.0, (0.3, 0.6)),
    "Mak 5": (127, 0.33, 0, 0, (0.25, 0.5)),
}
GROUPS = ("typical", "harsh", "small", "big", "faint", "large_error", "refractor", "focus", "empty", "field")


def make_case(group: str, i: int) -> dict:
    r = np.random.default_rng([GROUPS.index(group), i])
    name = list(SCOPES)[int(r.integers(len(SCOPES)))]
    ap, eps, vanes, vmm, (s0, s1) = SCOPES[name]
    c = dict(group=group, i=i, scope=name, seed=int(r.integers(1 << 30)))
    o = dict(aperture_mm=ap, obstruction=eps, vanes=vanes, vane_mm=vmm or 1.0,
             arcsec_per_px=float(r.uniform(s0, s1)), coma_deg=float(r.uniform(0, 360)))
    rel, ring = float(r.choice([0, 0.02, 0.05, 0.08, 0.12, 0.18])), float(r.uniform(45, 130))
    air = dict(seeing_arcsec=float(r.uniform(1, 2.5)), wind_m_s=float(r.uniform(3, 12)))
    cam = dict(bits=int(r.choice([8, 16])), hot_pixels=int(r.integers(20, 200)), seed=int(r.integers(1 << 30)))
    c.update(peak=float(r.uniform(0.35, 0.8)), sky_e=float(r.uniform(0.5, 20)),
             exposure=float(r.choice([0.01, 0.02, 0.05])),
             drift=float(r.uniform(0, 3)), cosmics=0, cloud=0.0, average=1)
    if group in ("harsh", "field"):
        o.update(astig=float(r.uniform(0, 0.8)), astig_deg=float(r.uniform(0, 180)),
                 spherical=float(r.uniform(-0.6, 0.6)), trefoil=float(r.uniform(0, 0.25)),
                 trefoil_deg=float(r.uniform(0, 120)), clips=int(r.choice([0, 3])))
        air.update(seeing_arcsec=float(r.uniform(1.5, 4)), tube_waves=float(r.choice([0, 0.15, 0.3])))
        cam.update(hot_pixels=int(r.integers(200, 3000)), hot_clusters=int(r.integers(0, 12)),
                   hot_columns=int(r.integers(0, 3)), banding_e=float(r.uniform(0, 4)),
                   prnu=float(r.uniform(0.005, 0.03)), amp_glow_e=float(r.uniform(0, 400)),
                   dust=int(r.integers(0, 6)), vignetting=float(r.uniform(0, 0.4)), colour=bool(r.random() < 0.4),
                   read_noise_e=float(r.uniform(1.5, 8)))
        c.update(peak=float(r.uniform(0.12, 0.8)), sky_e=float(r.uniform(1, 600)), drift=float(r.uniform(0, 15)),
                 cosmics=int(r.integers(0, 3)), cloud=float(r.choice([0, 0.5])))
        ring = float(r.uniform(30, 150))
    if group == "field":
        c["companions"] = [dict(dx=float(r.uniform(-450, 450)), dy=float(r.uniform(-350, 350)),
                                f=float(10 ** r.uniform(-2, -0.2))) for _ in range(int(r.integers(1, 5)))]
    elif group == "small":
        ring = float(r.uniform(12, 40))
    elif group == "big":
        ring = float(r.uniform(150, 330))
    elif group == "faint":
        c["peak"] = float(r.uniform(0.02, 0.1))
    elif group == "large_error":
        rel = float(r.uniform(0.22, 0.6))
    elif group == "refractor":
        o.update(obstruction=0.0, vanes=0)
    elif group == "focus":
        ring, rel = 0.0, 0.0
        c["peak"] = float(r.uniform(0.2, 0.7))
        c["coma"] = float(r.choice([0, 0, 0.5, 1.5]))
    elif group == "empty":
        cam.update(hot_pixels=2000, hot_clusters=int(r.integers(0, 15)), hot_columns=int(r.integers(0, 2)),
                   banding_e=float(r.uniform(0, 4)), amp_glow_e=float(r.uniform(0, 300)))
        c["peak"] = 0.0
    c.update(optics=o, air=air, cam=cam, ring=ring, rel=rel, side=int(r.choice([-1, 1])))
    return c


def optics_of(c: dict) -> Optics:
    if c["ring"] <= 0:
        return Optics(defocus=0.0, coma=c.get("coma", 0.0), **c["optics"])
    return Optics.for_ring(c["ring"], c["rel"], c["side"], **c["optics"])


def movie(c: dict, cache: Path) -> tuple[np.ndarray, np.ndarray]:
    """Star images, and per frame the shadow offset that the air adds by itself (tube currents have coma)."""
    f, fa = cache / f"{c['group']}-{c['i']}.npy", cache / f"{c['group']}-{c['i']}.air.npy"
    if f.exists() and fa.exists():
        return np.load(f), np.load(fa)
    # the time between frames is long compared with the air's memory, so frames are independent looks
    m = StarMovie(optics_of(c), Air(**c["air"]), c["exposure"], DT, seed=c["seed"], half_px=None)
    colour = c["cam"].get("colour", False)
    s = np.stack([m.frame(colour) for _ in range(FRAMES)]).astype(np.float32)
    np.save(f, s)
    np.save(fa, np.array(m.air_offset))
    return s, np.array(m.air_offset)


def frames(c: dict, stamps: np.ndarray):
    cam = Camera(**c["cam"])
    rng = np.random.default_rng(c["seed"] + 1)
    colour = stamps.ndim == 4
    g = stamps[..., 1] if colour else stamps
    if c["ring"] > 0:  # brightness of the 200 brightest pixels, or a tenth of a small ring
        top = int(np.clip(0.3 * c["ring"] ** 2, 10, 200))
        unit = float(np.percentile(np.partition(g.reshape(len(g), -1), -top, axis=1)[:, -top:], 5))
    else:
        unit = float(g.max())
    flux = c["peak"] * cam.full_e / unit if c["peak"] else 0.0
    room = min(cam.height / 2 - 10, max(60.0, g.shape[1] / 2))
    x = float(rng.uniform(room, cam.width - room))
    y = float(rng.uniform(room, cam.height - room))
    a = rng.uniform(0, 2 * math.pi)
    c["xy"] = []
    for s in stamps:
        shape = (cam.height, cam.width, 3) if colour else (cam.height, cam.width)
        scene = np.full(shape, c["sky_e"], np.float32)
        if flux:
            k = 1 - c["cloud"] * rng.random()
            place(scene, s, x, y, flux * k)
            for q in c.get("companions", ()):
                place(scene, s, x + q["dx"], y + q["dy"], flux * k * q["f"])
        c["xy"].append((x, y))
        yield cam.expose(scene, rng, c["exposure"], c["cosmics"]), cam
        x += c["drift"] * DT * math.cos(a)
        y += c["drift"] * DT * math.sin(a)


def said_collimated(an: Analyzer, m, o: Optics) -> bool:
    if hasattr(an, "collimated"):
        from opencollimator.analysis.focus import smallest_true_ring
        return an.collimated(m) and m.donut.outer.r >= smallest_true_ring(o.aperture_mm, o.arcsec_per_px)
    d = m.donut  # versions before 1.6: the rule the main window used
    return (m.defocused and d is not None and d.valid and math.isfinite(m.delta_r)
            and m.delta_r / d.outer.r <= 0.05 and (m.stability_pct is None or m.stability_pct < 20))


def run_case(args) -> dict:
    group, i, cache, out = args
    cv2.setNumThreads(1)
    c = make_case(group, i)
    o = optics_of(c)
    stamps, air = movie(c, Path(cache))
    an, ms, t_proc = None, [], []
    for k, (f, cam) in enumerate(frames(c, stamps)):
        if an is None:
            an = Analyzer((1 << cam.bits) - 1, o.arcsec_per_px)
        t0 = time.perf_counter()
        m = an.process(f, k * DT)
        t_proc.append(time.perf_counter() - t0)
        if an.selected is None and m.star is not None:
            an.select_star(m.star.x, m.star.y)
        ms.append((m, said_collimated(an, m, o)))
        if k == len(stamps) - 1 and out:
            last = f
    m = ms[-1][0]
    x, y = c["xy"][-1]
    d = m.donut
    tx, ty = o.true_offset if c["ring"] else (0.0, 0.0)
    optical = math.hypot(tx, ty)
    if c["ring"]:  # what the light really shows over the last second or two, warm air included
        tx, ty = tx + float(air[-8:, 0].mean()), ty + float(air[-8:, 1].mean())
    R = max(c["ring"], 1.0)
    true = math.hypot(tx, ty)
    r = dict(group=group, i=i, scope=c["scope"], ring=round(R), true=round(true, 3),
             optical=round(optical, 3), seeing=round(c["air"]["seeing_arcsec"], 1),
             aps=round(o.arcsec_per_px, 2), exp=c["exposure"], peak=round(c["peak"], 2),
             ms=round(1000 * float(np.median(t_proc)), 1),
             notes=sorted({n[:40] for q, _ in ms for n in q.notes}), bad=[])
    bad = r["bad"]
    lost = sum(q.star is None for q, _ in ms)
    if group == "empty":
        if lost < len(ms):
            bad.append("star in empty sky")
    elif lost > 2:
        bad.append(f"star lost {lost}/{len(ms)}")
    elif m.star is not None and math.hypot(m.star.x - x, m.star.y - y) > max(
            1.0 * R, 4 * c["air"]["seeing_arcsec"] / o.arcsec_per_px, 8):
        if not any(math.hypot(m.star.x - x - q["dx"], m.star.y - y - q["dy"]) < R for q in c.get("companions", ())):
            bad.append("wrong object")
    greens = sum(v for _, v in ms)
    r["green"] = greens
    r["valid"] = sum(q.defocused for q, _ in ms)
    r["coarse"] = sum(q.coarse for q, _ in ms)
    if group in ("focus", "refractor", "empty"):
        if greens:
            bad.append(f"says collimated x{greens}")
        if r["valid"] > 2:
            bad.append(f"ring on a star without one x{r['valid']}")
        if group == "focus":
            mean = stamps.mean(axis=0) if stamps.ndim == 3 else stamps.mean(axis=0)[..., 1]
            px = 2 * math.sqrt(np.count_nonzero(mean > mean.max() / 2) / math.pi)
            r["fwhm_true"], r["fwhm"] = round(px * o.arcsec_per_px, 2), round(m.fwhm_arcsec, 2)
            if not math.isfinite(m.fwhm_arcsec):
                bad.append("no FWHM")
            elif c["coma"] == 0 and not 0.67 < m.fwhm_arcsec / (px * o.arcsec_per_px) < 1.5:
                bad.append("FWHM off")
    elif not bad:
        # a shadow narrower than the seeing blur cannot be read by anyone: there only wrong claims count
        fwhm_px = math.hypot(c["air"]["seeing_arcsec"], 0.6 * 203 / o.aperture_mm) / o.arcsec_per_px
        r["shadow/blur"] = round(2 * o.obstruction * R / fwhm_px, 1)
        told = sum(any("defocus more" in n for n in q.notes) for q, _ in ms) + r["valid"]
        if r["valid"] < 0.5 * len(ms) and told < 0.7 * len(ms) and 2 * o.obstruction * R > 2.5 * fwhm_px:
            bad.append(f"ring read in only {r['valid']}/{len(ms)}")
        if math.isfinite(m.offset_x) and d is not None:
            ox, oy = m.offset_x / R, m.offset_y / R
            r["got"], r["err"] = round(math.hypot(ox, oy), 3), round(math.hypot(ox - tx, oy - ty), 3)
            r["r_ratio"] = round(d.outer.r / R, 2)
            ang = abs((math.degrees(math.atan2(oy, ox) - math.atan2(ty, tx)) + 180) % 360 - 180) if true else 0.0
            r["ang"] = round(ang)
            if true >= 0.08 and ang > 35:
                bad.append(f"arrow wrong by {ang:.0f} deg")
            if not r["coarse"] and r["err"] > max(0.04, (0.35 if abs(o.defocus) > 6 else 0.5) * true):
                # (closer to focus than 6 waves, diffraction hides part of the offset: see docs/ALGORITHMS.md)
                bad.append(f"offset off by {r['err']:.3f}")
            if abs(r["r_ratio"] - 1) > 0.2:
                bad.append(f"ring size x{r['r_ratio']}")
        if true >= 0.08 and greens:
            bad.append(f"FALSE COLLIMATED x{greens}")
    if out and bad:
        g = last.astype(np.float32)
        lo = float(np.median(g))
        cx, cy = int(x), int(y)
        h = int(max(48, 1.8 * R))
        crop = g[max(0, cy - h):cy + h, max(0, cx - h):cx + h]
        crop = np.clip((crop - lo) / max(np.percentile(crop, 99.7) - lo, 1) * 255, 0, 255).astype(np.uint8)
        im = cv2.cvtColor(cv2.resize(crop, (240, 240), interpolation=cv2.INTER_AREA), cv2.COLOR_GRAY2BGR)
        sc = 240 / (2 * h)
        if d is not None:
            ox0, oy0 = m.crop_origin[0] - max(0, cx - h), m.crop_origin[1] - max(0, cy - h)
            for q, col in ((d.outer, (90, 220, 90)), (d.inner, (80, 160, 255))):
                if q is not None:
                    cv2.circle(im, (int((q.x + ox0) * sc), int((q.y + oy0) * sc)), int(q.r * sc), col, 1)
        cv2.putText(im, f"{group}-{i} {true:.2f}", (4, 14), 0, 0.45, (0, 255, 255), 1)
        cv2.putText(im, bad[-1][:32], (4, 232), 0, 0.4, (0, 255, 255), 1)
        cv2.imwrite(str(Path(out) / f"{group}-{i}.png"), im)
    return r


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--group", default=",".join(GROUPS))
    p.add_argument("--n", type=int, default=40)
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    p.add_argument("--cache", default="/tmp/synthstar-cache")
    p.add_argument("--out", default="")
    p.add_argument("-v", action="store_true", help="list every wrong case")
    a = p.parse_args()
    Path(a.cache).mkdir(parents=True, exist_ok=True)
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        for old in Path(a.out).glob("*-*.png"):
            old.unlink()
    jobs = [(g, i, a.cache, a.out) for g in a.group.split(",") for i in range(a.start, a.start + a.n)]
    with ProcessPoolExecutor(a.jobs) as ex:
        res = list(ex.map(run_case, jobs))
    if a.out:
        (Path(a.out) / "results.json").write_text(json.dumps(res, indent=1))
    total = 0
    for g in a.group.split(","):
        rs = [r for r in res if r["group"] == g]
        nb = [r for r in rs if r["bad"]]
        total += len(nb)
        errs = [r["err"] for r in rs if "err" in r and not r["coarse"]]
        green = [r for r in rs if r["true"] <= 0.025 and g not in ("focus", "refractor", "empty")]
        extra = f"  green when true<=2.5%: {sum(r['green'] > 0 for r in green)}/{len(green)}" if green else ""
        med = f"  median offset error {np.median(errs):.3f} R" if errs else ""
        print(f"{g:12s} {len(rs) - len(nb)}/{len(rs)} right{med}{extra}  "
              f"{np.median([r['ms'] for r in rs]):.0f} ms/frame")
        if a.v:
            for r in nb:
                shown = {k: v for k, v in r.items() if k not in ("group", "i", "scope", "ms", "bad")}
                print("   ", r["i"], r["scope"], shown, "->", "; ".join(r["bad"]))
    print(f"{len(res) - total}/{len(res)} right")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
