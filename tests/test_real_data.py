"""Regression tests from real captures and from failure modes seen on real recordings."""
import math
import struct
from pathlib import Path

import cv2
import numpy as np
import pytest

from opencollimator.analysis.donut import analyse_donut
from opencollimator.analysis.pipeline import Analyzer
from opencollimator.analysis.star import estimate_background, find_star
from opencollimator.drivers.camera.avi import AviReader, UnsupportedAvi
from opencollimator.drivers.camera.video import VideoFileCamera

DATA = Path(__file__).parent / "data"


def track(frames, analyzer=None, fps=25.0):
    """Feed frames like the app does: find the star, 'click' it, then track. Returns measurements."""
    a = analyzer or Analyzer()
    out = []
    for i, f in enumerate(frames):
        m = a.process(f, i / fps)
        if a.selected is None:
            if m.star is not None:
                a.select_star(m.star.x, m.star.y)
            continue
        out.append(m)
    return a, out


def jittered(img, n=30, sigma=0.5, seed=0):
    rng = np.random.default_rng(seed)
    for _ in range(n):
        M = np.float32([[1, 0, rng.normal(0, sigma)], [0, 1, rng.normal(0, sigma)]])
        yield cv2.warpAffine(img, M, (img.shape[1], img.shape[0]), borderMode=cv2.BORDER_REPLICATE)


def donut_image(size=240, R=70.0, obstruction=0.35, off=(0.0, 0.0), bg=10.0, level=150.0, vanes=0,
                noise=2.0, seed=1):
    y, x = np.mgrid[:size, :size].astype(np.float32)
    c = size / 2
    img = np.where(np.hypot(x - c, y - c) < R, level, 0.0)
    if obstruction:
        img[np.hypot(x - c - off[0], y - c - off[1]) < obstruction * R] = 0
    for k in range(vanes):  # spider vanes cut the ring into pieces
        a = math.pi * k / vanes
        d = np.abs((x - c) * math.sin(a) - (y - c) * math.cos(a))
        img[d < 3] = 0
    img = cv2.GaussianBlur(img.astype(np.float32), (0, 0), 1.2)
    return (img + bg + np.random.default_rng(seed).normal(0, noise, img.shape)).astype(np.float32)


# --- real images -------------------------------------------------------------------------------

@pytest.mark.parametrize("name,r_min,r_max", [("freecol-donut-vanes.png", 120, 150),
                                              ("freecol-donut-small.png", 125, 150)])
def test_real_donut_is_measured_after_the_click(name, r_min, r_max):
    img = cv2.imread(str(DATA / name), cv2.IMREAD_GRAYSCALE)
    a, ms = track(jittered(img))
    assert all(m.star is not None for m in ms), "the star must not be lost after the click"
    assert all(m.defocused for m in ms), "a defocused star must not be read as an in-focus star"
    rs = [m.donut.outer.r for m in ms]
    assert r_min < np.median(rs) < r_max
    # smoothed offset settles on the per-frame value (no garbage from the first tracked frames)
    raw = np.median([m.donut.delta_r for m in ms])
    assert ms[-1].delta_r == pytest.approx(raw, abs=0.3)
    assert ms[-1].stability_pct < 5


def test_background_when_star_fills_much_of_the_frame():
    img = cv2.imread(str(DATA / "freecol-donut-small.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)
    bg = estimate_background(img)
    assert bg.level < 25 and bg.sigma < 15  # 1.3.0: sigma ~95 ADU, so the star was "below the noise"


# --- synthetic versions of what real data showed ----------------------------------------------

@pytest.mark.parametrize("fill", [0.35, 0.6, 0.8])
def test_background_with_big_star_in_small_roi(fill):
    size = 200
    R = math.sqrt(fill * size * size / math.pi)
    img = donut_image(size, R=R, obstruction=0.3)
    bg = estimate_background(img)
    assert bg.level == pytest.approx(10, abs=2)
    assert bg.sigma < 4
    assert find_star(img, bg, min_radius=1.5) is not None


def test_spider_vanes_do_not_break_the_ring():
    img = donut_image(R=80, vanes=2, off=(5.0, -3.0))
    d = analyse_donut(img, 10.0, 2.0)
    assert d is not None and d.valid
    assert d.offset_x == pytest.approx(5.0, abs=1.0)
    assert d.offset_y == pytest.approx(-3.0, abs=1.0)


def test_unobstructed_disc_gives_no_shadow_and_no_fwhm():
    """A refractor's defocused disc has no shadow: no arrow, and its size is not a FWHM."""
    rng = np.random.default_rng(4)
    frames = []
    for _ in range(25):
        img = donut_image(R=60, obstruction=0, noise=6, seed=int(rng.integers(1 << 30)))
        # seeing blotches inside the disc (what made 1.3.0 see fake shadows on real refractor videos)
        for _ in range(4):
            cx, cy = rng.uniform(90, 150, 2)
            y, x = np.mgrid[:240, :240]
            img -= 60 * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * rng.uniform(4, 9) ** 2))
        frames.append(img)
    _, ms = track(frames)
    assert not any(m.defocused for m in ms)
    assert all(not math.isfinite(m.fwhm_arcsec) for m in ms)
    assert any("No central shadow" in n for m in ms for n in m.notes)


def test_ring_size_jump_is_not_fed_into_the_smoothing():
    good = donut_image(R=70, off=(4.0, 0.0))
    bad = donut_image(R=40, obstruction=0.5, off=(-15.0, 10.0))  # a speckle frame, wrong edge
    frames = [good] * 12 + [bad] + [good] * 3
    _, ms = track(frames)
    jumped = ms[11]
    assert any("size jumped" in n for n in jumped.notes)
    assert jumped.offset_x == pytest.approx(ms[10].offset_x, abs=1e-6)
    assert ms[-1].delta_r == pytest.approx(4.0, abs=1.0)


def test_click_on_big_donut_starts_with_its_size():
    img = donut_image(size=400, R=150)
    a = Analyzer()
    m = a.process(img, 0)
    a.select_star(m.star.x + 20, m.star.y)  # the user clicks on the ring, not the exact centre
    assert a.track_radius == pytest.approx(m.star.radius)
    m2 = a.process(img, 0.04)
    assert m2.defocused and m2.donut.outer.r == pytest.approx(150, abs=4)


# --- uncompressed AVI ------------------------------------------------------------------------

def write_avi(path, frames, fourcc=0, bits=8, palette=None, top_down=False, fps=10):
    """Minimal uncompressed AVI writer (BITMAPINFOHEADER), enough to exercise the reader."""
    h, w = frames[0].shape[:2]
    stride = ((w * bits + 31) // 32) * 4
    chunks = []
    for f in frames:
        rows = f if top_down else f[::-1]
        buf = np.zeros((h, stride), np.uint8)
        buf[:, : w * bits // 8] = rows.reshape(h, -1)
        data = buf.tobytes()
        chunks.append(b"00db" + struct.pack("<I", len(data)) + data)
    movi = b"LIST" + struct.pack("<I", 4 + sum(map(len, chunks))) + b"movi" + b"".join(chunks)
    avih = b"avih" + struct.pack("<I", 56) + struct.pack("<14I", int(1e6 / fps), 0, 0, 0, len(frames), 0, 1, 0,
                                                     w, h, 0, 0, 0, 0)
    strh = b"strh" + struct.pack("<I", 56) + b"vids" + struct.pack("<I", 0) + struct.pack("<IHHIIIIIIII", 0, 0, 0,
                                                                                          0, 1, fps, 0, len(frames),
                                                                                          0, 0, 0) + b"\0" * 8
    pal = b"" if palette is None else np.column_stack([palette, np.zeros(len(palette), np.uint8)]).tobytes()
    bmi = struct.pack("<IiiHHIIiiII", 40, w, -h if top_down else h, 1, bits, fourcc, stride * h, 0, 0,
                      0 if palette is None else len(palette), 0)
    strf = b"strf" + struct.pack("<I", len(bmi) + len(pal)) + bmi + pal
    strl = b"LIST" + struct.pack("<I", 4 + len(strh) + len(strf)) + b"strl" + strh + strf
    hdrl = b"LIST" + struct.pack("<I", 4 + len(avih) + len(strl)) + b"hdrl" + avih + strl
    body = b"AVI " + hdrl + movi
    Path(path).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def test_avi_reader_24bit_bottom_up(tmp_path):
    rng = np.random.default_rng(0)
    frames = [rng.integers(0, 255, (30, 21, 3), dtype=np.uint8) for _ in range(4)]  # odd width: row padding
    p = tmp_path / "a.avi"
    write_avi(p, [f[:, :, ::-1] for f in frames], bits=24)  # stored BGR
    r = AviReader(p)
    assert (len(r), r.width, r.height) == (4, 21, 30)
    assert r.fps == pytest.approx(10)
    for i, f in enumerate(frames):
        assert np.array_equal(r.frame(i), f)
    r.close()


def test_avi_reader_y800_and_grey_palette(tmp_path):
    rng = np.random.default_rng(1)
    frames = [rng.integers(0, 255, (16, 13), dtype=np.uint8) for _ in range(3)]
    p = tmp_path / "y800.avi"
    write_avi(p, frames, fourcc=struct.unpack("<I", b"Y800")[0], top_down=True)
    assert all(np.array_equal(AviReader(p).frame(i), f) for i, f in enumerate(frames))
    p2 = tmp_path / "pal.avi"
    grey = np.repeat(np.arange(256, dtype=np.uint8)[:, None], 3, axis=1)
    write_avi(p2, frames, bits=8, palette=grey)
    r = AviReader(p2)
    assert r.frame(2).ndim == 2 and np.array_equal(r.frame(2), frames[2])


def test_avi_reader_refuses_compressed_and_camera_falls_back(tmp_path):
    p = tmp_path / "c.avi"
    write_avi(p, [np.zeros((8, 8, 3), np.uint8)], bits=24, fourcc=struct.unpack("<I", b"MJPG")[0])
    with pytest.raises(UnsupportedAvi):
        AviReader(p)


def test_video_camera_reads_uncompressed_avi_itself(tmp_path):
    frames = [np.full((20, 24, 3), v, np.uint8) for v in (10, 80, 200)]
    p = tmp_path / "rgb.avi"
    write_avi(p, frames, bits=24)
    cam = VideoFileCamera(p)
    info = cam.connect()
    assert cam._avi is not None and cam._cap is None  # OpenCV's FFmpeg is not used
    assert (info.width, info.height, cam.frame_count) == (24, 20, 3)
    got = [cam.grab() for _ in range(4)]
    assert [int(g[0, 0]) for g in got[:3]] == [10, 80, 200]
    assert got[3] is None and cam.finished
    cam.disconnect()


def test_background_with_glow_covering_most_of_the_view():
    """C8 artificial-star video: a haze plus a big donut cover over half the frame."""
    y, x = np.mgrid[:360, :640].astype(np.float32)
    glow = 30 * np.exp(-((x - 100) ** 2 + (y - 80) ** 2) / (2 * 220 ** 2))
    img = np.zeros((360, 640), np.float32) + 4 + glow
    img[:, 140:500] += donut_image(size=360, R=150, bg=0)
    img += np.random.default_rng(2).normal(0, 1.0, img.shape).astype(np.float32)
    bg = estimate_background(img)
    assert bg.level < 12 and bg.sigma < 3
    _, ms = track([img] * 6)
    assert all(m.defocused for m in ms)
    assert ms[-1].donut.outer.r == pytest.approx(150, abs=6)


def test_ring_cut_by_the_frame_edge_is_not_measured():
    img = np.zeros((300, 400), np.float32) + 10
    img[:, 100:400] = donut_image(size=300, R=140, bg=10)[:, :300]  # ring 10 px from the top and bottom
    img2 = np.zeros((300, 400), np.float32) + 10
    full = donut_image(size=360, R=160, bg=10)  # taller than the view: top and bottom are cut off
    img2[:, 20:380] = full[30:330, :]
    _, ms = track([img] * 3 + [img2] * 6)
    assert math.isfinite(ms[1].delta_r)
    assert any("edge of the view" in n for n in ms[-1].notes)
    assert not math.isfinite(ms[-1].delta_r) or ms[-1].delta_r == pytest.approx(ms[1].delta_r, abs=0.5)


def test_hand_blocking_part_of_the_ring_is_not_measured():
    """NexStar video: a hand in front of the corrector cuts a bite out of the ring."""
    good = donut_image(R=80, off=(4.0, 0.0))
    bitten = good.copy()
    y, x = np.mgrid[:240, :240]
    bitten[(x - 120) + (y - 120) > 60] = 10  # the lower right part is dark
    _, ms = track([good] * 8 + [bitten] * 3)
    assert any("not round" in n for n in ms[-1].notes)
    assert ms[-1].offset_x == pytest.approx(ms[6].offset_x, abs=1e-6)  # last good value is kept


@pytest.mark.parametrize("cx, cy", [(0.15, 0.0), (0.3, 0.0), (0.4, 0.0), (0.0, 0.3), (-0.25, -0.25)])
def test_big_collimation_error_never_reads_as_collimated(cx, cy):
    """Coma from a big error makes the ring lopsided. The reading must grow with the error and keep
    pointing the right way: a false zero would tell the user (or the motor loop) to stop."""
    from opencollimator.simulation import SkyModel

    sky = SkyModel(quality="high", collim_x=cx, collim_y=cy, rng_seed=1, width=480, height=360,
                   star_x=240, star_y=180, defocus_px=48, arcsec_per_px=0.598, jitter_px=0)
    a = Analyzer()
    m = None
    for i in range(30):
        m = a.process(sky.render(exposure_ms=10), i * 0.05)
        if a.selected is None and m.star is not None:
            a.select_star(m.star.x, m.star.y)
    rel = math.hypot(m.offset_x, m.offset_y) / 48
    assert rel > 0.12
    # same direction as the true error, within 25 degrees
    cos = (m.offset_x * cx + m.offset_y * cy) / (math.hypot(m.offset_x, m.offset_y) * math.hypot(cx, cy))
    assert cos > math.cos(math.radians(25))


def test_old_default_collimated_threshold_moves_to_5_percent(tmp_path, monkeypatch):
    """Real collimated telescopes measure 3-4 %: the old 2 % default never showed the green tick."""
    import json

    from opencollimator.config import Settings

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    assert Settings().collimated_pct == 5.0
    (tmp_path / "settings.json").write_text(json.dumps({"collimated_pct": 2.0}))
    assert Settings.load().collimated_pct == 5.0  # old file, old default
    (tmp_path / "settings.json").write_text(json.dumps({"collimated_pct": 3.0}))
    assert Settings.load().collimated_pct == 3.0  # the user's own choice is kept
    s = Settings.load()
    s.collimated_pct = 2.0
    s.save()
    assert Settings.load().collimated_pct == 2.0  # chosen again after the change: kept
