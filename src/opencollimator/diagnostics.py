"""Menu > Save diagnostics: one zip with what is needed to understand a problem on real hardware.

It holds the log, the settings (without the observing site), the app's current state, versions of the
app, Python and libraries, which drivers are installed, and the last few raw camera frames as FITS
plus a short SER clip. Home-folder paths are shortened to ~ so the zip can be attached to a public
GitHub issue.
"""
from __future__ import annotations

import io
import json
import platform
import sys
import time
import zipfile
from dataclasses import asdict, is_dataclass
from pathlib import Path

import numpy as np

PRIVATE_SETTINGS = ("site_lat", "site_lon")
MAX_FRAMES = 10


def _scrub(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~") if home and home != "/" else text


def _versions() -> dict:
    from . import __version__

    out = {"opencollimator": __version__, "python": sys.version.split()[0],
           "platform": platform.platform(), "machine": platform.machine()}
    for mod in ("numpy", "cv2", "PySide6", "zwoasi", "requests"):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", "?")
        except Exception:  # noqa: BLE001
            out[mod] = None
    return out


def _drivers() -> dict:
    out = {}
    try:
        from .addons import all_components

        for c in all_components():
            try:
                st = c.status()
                out[c.id] = {"installed": st.installed, "detail": _scrub(st.detail), "source": c.receipt()}
            except Exception as e:  # noqa: BLE001
                out[c.id] = {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    return out


def _settings_dict(settings) -> dict:
    d = asdict(settings) if is_dataclass(settings) else dict(settings or {})
    for k in PRIVATE_SETTINGS:
        if k in d:
            d[k] = "(removed)"
    return d


def _json(obj) -> str:
    return _scrub(json.dumps(obj, indent=2, default=str))


def build(path: str | Path, *, log_text: str = "", settings=None, status: dict | None = None,
          frames: list[np.ndarray] | None = None, camera: dict | None = None) -> Path:
    """Write the diagnostics zip and return its path."""
    from .drivers.camera.ser import SerWriter
    from .fits import write_fits

    path = Path(path)
    frames = [f for f in (frames or []) if isinstance(f, np.ndarray) and f.ndim == 2][-MAX_FRAMES:]
    readme = (
        "OpenCollimator diagnostics\n"
        f"Saved {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n\n"
        "log.txt        the app's log\n"
        "settings.json  settings (observing site removed)\n"
        "status.json    the latest measurement and state\n"
        "system.json    versions of the app, Python and libraries\n"
        "drivers.json   which optional drivers are installed and where they came from\n"
        "camera.json    the connected camera as the driver reports it\n"
        "frames/*.fits  the last raw camera frames\n"
        "clip.ser       the same frames as a short SER video\n\n"
        "Attach this zip to an issue at https://github.com/KMasztalerz/opencollimator/issues\n")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", readme)
        z.writestr("log.txt", _scrub(log_text))
        z.writestr("settings.json", _json(_settings_dict(settings)) if settings is not None else "{}")
        z.writestr("status.json", _json(status or {}))
        z.writestr("system.json", _json(_versions()))
        z.writestr("drivers.json", _json(_drivers()))
        z.writestr("camera.json", _json(camera or {}))
        for i, f in enumerate(frames):
            b = io.BytesIO()
            tmp = path.with_suffix(f".frame{i}.fits")
            try:
                write_fits(tmp, f, {"FRAME": i})
                b.write(tmp.read_bytes())
            finally:
                tmp.unlink(missing_ok=True)
            z.writestr(f"frames/frame_{i:02d}.fits", b.getvalue())
        same = [f for f in frames if f.shape == frames[-1].shape and f.dtype == frames[-1].dtype] if frames else []
        if len(same) >= 2:
            tmp = path.with_suffix(".clip.ser")
            try:
                w = SerWriter(str(tmp), same[0].shape[1], same[0].shape[0], 16 if same[0].dtype == np.uint16 else 8)
                for f in same:
                    w.write(f)
                w.close()
                z.write(tmp, "clip.ser")
            finally:
                tmp.unlink(missing_ok=True)
    return path
