"""Watch-folder source: analyse images that another program saves.

This is how OpenCollimator works alongside capture software that already owns
the camera (NINA, SharpCap, FireCapture, ASIStudio, KStars/Ekos, APT...).
Point the other program's output (or its "save every frame/snapshot" option)
at a folder, and OpenCollimator picks up each new FITS, TIFF, PNG or JPEG
as it appears. New SER files are replayed frame by frame.
"""
from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np

from ...fits import read_fits
from .base import Camera, CameraError, CameraInfo
from .ser import SerReader

IMAGE_EXT = {".fits", ".fit", ".fts", ".png", ".tif", ".tiff", ".jpg", ".jpeg", ".bmp"}


def load_image(path: Path) -> np.ndarray:
    if path.suffix.lower() in (".fits", ".fit", ".fts"):
        a, _ = read_fits(path)
        if a.dtype.kind == "f":
            lo, hi = float(np.min(a)), float(np.max(a))
            a = ((a - lo) / max(hi - lo, 1e-9) * 65535).astype(np.uint16)
        elif a.dtype not in (np.uint8, np.uint16):
            a = np.clip(a, 0, 65535).astype(np.uint16)
        return a
    a = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if a is None:
        raise CameraError(f"Cannot read {path.name}")
    if a.ndim == 3:
        a = cv2.cvtColor(a[:, :, :3], cv2.COLOR_BGR2GRAY)
    return a


class WatchFolderCamera(Camera):
    driver_name = "Watch folder"
    fixed_exposure = True

    def __init__(self, folder: str | Path, poll_s: float = 0.25, settle_s: float = 0.3):
        super().__init__()
        self.folder = Path(folder)
        self.poll_s = poll_s
        self.settle_s = settle_s  # wait until a file stops growing before reading it
        self._seen: set[Path] = set()
        self._ser: SerReader | None = None
        self._ser_i = 0
        self._info: CameraInfo | None = None
        self.current = ""

    def connect(self) -> CameraInfo:
        if not self.folder.is_dir():
            raise CameraError(f"Folder not found: {self.folder}")
        # ignore what is already there: only new files count
        self._seen = {p for p in self.folder.iterdir() if p.is_file()}
        self._info = CameraInfo(name=f"Watching {self.folder}", width=0, height=0, bits=16,
                                formats=["auto"])
        return self._info

    @property
    def info(self) -> CameraInfo:
        if self._info is None:
            raise CameraError("not connected")
        return self._info

    def disconnect(self) -> None:
        if self._ser:
            self._ser.close()
            self._ser = None

    def _newest(self) -> Path | None:
        now = time.time()
        fresh = []
        for p in self.folder.iterdir():
            if p in self._seen or not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext not in IMAGE_EXT and ext != ".ser":
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if ext != ".ser" and self.settle_s > 0 and now - st.st_mtime < self.settle_s:
                continue  # still being written (a file time can be slightly ahead of time.time() on Windows)
            fresh.append((st.st_mtime, p))
        if not fresh:
            return None
        fresh.sort()
        # skip a backlog: analyse only the newest, remember the rest as seen
        for _, p in fresh[:-1]:
            self._seen.add(p)
        return fresh[-1][1]

    def grab(self) -> np.ndarray | None:
        if self._ser is not None:
            if self._ser_i < len(self._ser):
                f = self._ser.frame(self._ser_i)
                self._ser_i += 1
                time.sleep(0.02)
                return f
            self._ser.close()
            self._ser = None
        p = self._newest()
        if p is None:
            time.sleep(self.poll_s)
            return None
        self._seen.add(p)
        self.current = p.name
        try:
            if p.suffix.lower() == ".ser":
                self._ser = SerReader(p)
                self._ser_i = 0
                return self.grab()
            a = load_image(p)
        except Exception:  # noqa: BLE001 - partial or foreign files are skipped
            self.note = f"Skipped {p.name}: not a readable image"
            return None
        bits = 8 if a.dtype == np.uint8 else 16
        self._info.width, self._info.height, self._info.bits = a.shape[1], a.shape[0], bits
        return a
