"""Skyshot solver backend (github.com/ashtree74/skyshot-solver, Apache-2.0 engine).

Runs ``skyshot solve frame.fits --index DIR`` and reads the JSON it prints.
The star index is downloaded by the user from skyshot.app under its own terms
(non-commercial use); OpenCollimator never ships or mirrors it. Collimation
fields are narrow (often 0.1° or less), so the DEEP index is the one to use.
"""
from __future__ import annotations

import importlib
import json
import math
import os
import sys
import threading
from pathlib import Path

from ..config import Settings
from .base import PlateSolver, SolveError, SolveHint, SolveResult, find_program

EXE = "skyshot.exe" if sys.platform == "win32" else "skyshot"
# The engine and data release built into OpenCollimator's downloads (see .github/workflows/release.yml)
SKYSHOT_COMMIT = "76f0181"
ENGINE_VERSION = "0.1.0"
DATA_RELEASE = "2026.10.17.2"
PRESETS = {  # preset -> (label, download size in MB)
    "full": ("Full: fields from about 0.3° up", 838),
    "full-deep": ("Full + DEEP: also narrow fields (collimation cameras)", 838 + 4087),
}


def default_index_dir() -> Path:
    return Settings.path().parent / "skyshot-index"


def bundled_dir() -> Path | None:
    """Folder with the skyshot program, its licences and data tools, when the app ships them."""
    cands = [os.environ.get("OPENCOLLIMATOR_SKYSHOT_DIR", "")]
    if getattr(sys, "frozen", False):
        cands += [str(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "skyshot")]
    from ..addons.base import user_driver_dir
    cands.append(str(user_driver_dir() / "skyshot"))
    for c in cands:
        if c and Path(c).is_dir():
            return Path(c)
    return None


def parse_output(text: str) -> SolveResult | None:
    """The `solve` JSON envelope -> result, or None when not solved."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise SolveError("Skyshot printed no readable result") from e
    sol = doc.get("solution") or {}
    if sol.get("status") != "solved":
        return None
    vals = [sol.get(k) for k in ("ra", "dec", "scale_arcsec", "rotation_deg")]
    if any(v is None or not math.isfinite(float(v)) for v in vals):
        return None
    ra, dec, scale, rot = (float(v) for v in vals)
    return SolveResult(ra % 360.0, dec, scale, rot, "Skyshot", 0.0)


class SkyshotSolver(PlateSolver):
    name = "Skyshot"

    def executable(self) -> str | None:
        if self.program:
            return self.program if Path(self.program).is_file() else None
        b = bundled_dir()
        return find_program([EXE], ([str(b)] if b else []) + ["~/.cargo/bin"])

    def index_dir(self) -> Path:
        """The index folder. A data install folder holds it as index/ (and index-deep/ beside it)."""
        d = Path(self.data).expanduser() if self.data else default_index_dir()
        if (d / "index").is_dir():
            return d / "index"
        if not self.data and d.is_dir():  # default folder: the newest install inside it
            installs = sorted((p for p in d.iterdir() if (p / "index").is_dir()), key=lambda p: p.name)
            if installs:
                return installs[-1] / "index"
        return d

    def problem(self) -> str:
        if self.executable() is None:
            return "Skyshot is not installed (choose the skyshot program in Plate solving settings)"
        d = self.index_dir()
        if not d.is_dir() or not any(d.iterdir()):
            return f"No Skyshot star index in {d} (download it from skyshot.app)"
        return ""

    def command(self, fits_path: Path, hint: SolveHint, shape: tuple[int, int], timeout_s: float) -> list[str]:
        h, w = shape
        fov = max(w, h) * hint.arcsec_per_px / 3600.0
        return [self.executable() or EXE, "solve", str(fits_path), "--index", str(self.index_dir()),
                "--deadline-ms", f"{max(1.0, timeout_s - 5.0) * 1000:.0f}",
                "--min-fov", f"{fov * 0.7:.4f}", "--max-fov", f"{fov * 1.4:.4f}"]

    def _run(self, fits_path: Path, hint: SolveHint, shape: tuple[int, int],
             timeout_s: float) -> SolveResult | None:
        p = self._call(self.command(fits_path, hint, shape, timeout_s), timeout_s)
        if p.returncode == 2:
            msg = (p.stderr or "").strip().splitlines()
            raise SolveError("Skyshot: " + (msg[-1] if msg else "error"))
        return parse_output(p.stdout)


# --- star data download (consent first; data terms are the data author's, not ours) -----------
def tools_dir(program: str = "") -> Path | None:
    """Skyshot's own data tools (fetch_data.py and friends): shipped with the app, or in a source checkout."""
    cands = []
    b = bundled_dir()
    if b:
        cands.append(b / "tools")
    if program:
        cands += [p / "tools" for p in Path(program).resolve().parents[:4]]
    for c in cands:
        if (c / "fetch_data.py").is_file() and (c / "install_data.py").is_file():
            return c
    return None


def release_record(tools: Path) -> Path | None:
    for c in (tools.parent / "release.json",
              tools.parent / "provenance" / "data-releases" / DATA_RELEASE / "release.json"):
        if c.is_file():
            return c
    return None


class DataDownload:
    """Runs Skyshot's own verified downloader (SHA-256 of every archive and file) in a thread."""

    def __init__(self, tools: Path, preset: str, parent: Path | None = None):
        self.tools = tools
        self.preset = preset
        self.parent = parent or default_index_dir()
        self.dest = self.parent / f"skyshot-{preset}-{DATA_RELEASE}"
        self.cache = self.parent / "download-cache"
        self.progress = ""
        self.error = ""
        self.done = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="skyshot-data", daemon=True)
        self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _progress(self, name, have, total) -> None:
        self.progress = f"{name}: {have / 1e6:.0f} of {total / 1e6:.0f} MB ({have * 100 / max(total, 1):.0f} %)"

    def _run(self) -> None:
        try:
            release = release_record(self.tools)
            if release is None:
                raise RuntimeError("the data release record (release.json) is missing")
            if self.dest.exists():
                raise RuntimeError(f"{self.dest} already exists: choose it as the star data folder, "
                                   "or remove it to download again")
            self.parent.mkdir(parents=True, exist_ok=True)
            sys.path.insert(0, str(self.tools))
            try:
                fetch = importlib.import_module("fetch_data")
                fetch.fetch_and_install(release, self.cache, self.dest, self.preset, ENGINE_VERSION,
                                        progress=self._progress)
            finally:
                if str(self.tools) in sys.path:
                    sys.path.remove(str(self.tools))
            self.progress = f"Installed in {self.dest}"
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.error = str(e) or type(e).__name__
        finally:
            self.done = True
