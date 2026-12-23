"""Reader and writer for the SER video format used by planetary cameras.

Format reference: "SER format description version 3" (Grischa Hahn, 2014).
Header is 178 bytes, little endian; frames follow as raw pixels; an optional
trailer holds one 64-bit timestamp per frame.
"""
from __future__ import annotations

import datetime as _dt
import struct
from pathlib import Path

import numpy as np

HEADER = struct.Struct("<14s7i40s40s40sqq")
MONO = 0
COLOR_IDS = {8: "BAYER_RGGB", 9: "BAYER_GRBG", 10: "BAYER_GBRG", 11: "BAYER_BGGR", 100: "RGB", 101: "BGR"}


def _ticks(t: _dt.datetime) -> int:
    """.NET ticks (100 ns since 0001-01-01)."""
    base = _dt.datetime(1, 1, 1, tzinfo=_dt.timezone.utc)
    return int((t - base).total_seconds() * 10_000_000)


class SerReader:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._f = open(self.path, "rb")
        (magic, self.lu_id, self.color_id, self.little_endian, self.width, self.height,
         self.depth, self.frame_count, _obs, _inst, _tel, _dt1, _dt2) = HEADER.unpack(self._f.read(HEADER.size))
        if not magic.startswith(b"LUCAM-RECORDER"):
            raise ValueError("Not a SER file")
        self.planes = 3 if self.color_id in (100, 101) else 1
        self.bytes_per_px = 1 if self.depth <= 8 else 2
        self.frame_bytes = self.width * self.height * self.planes * self.bytes_per_px

    def __len__(self) -> int:
        return self.frame_count

    def frame(self, i: int) -> np.ndarray:
        self._f.seek(HEADER.size + i * self.frame_bytes)
        buf = self._f.read(self.frame_bytes)
        if len(buf) < self.frame_bytes:
            raise EOFError
        if self.bytes_per_px == 1:
            a = np.frombuffer(buf, np.uint8)
        else:
            # The spec's LittleEndian flag is documented inverted by most writers;
            # real-world files are almost always little endian.
            a = np.frombuffer(buf, "<u2")
        shape = (self.height, self.width, self.planes) if self.planes > 1 else (self.height, self.width)
        return a.reshape(shape)

    def close(self) -> None:
        self._f.close()


class SerWriter:
    def __init__(self, path: str | Path, width: int, height: int, depth: int = 8, observer: str = "",
                 instrument: str = "", telescope: str = ""):
        self.path = Path(path)
        self.width, self.height, self.depth = width, height, depth
        self.count = 0
        self.stamps: list[int] = []
        self._f = open(self.path, "wb")
        self._f.write(b"\0" * HEADER.size)

    def write(self, frame: np.ndarray) -> None:
        a = np.asarray(frame)
        if a.shape[:2] != (self.height, self.width):
            raise ValueError("frame size changed during recording")
        a = a.astype(np.uint8 if self.depth <= 8 else "<u2", copy=False)
        self._f.write(a.tobytes())
        self.stamps.append(_ticks(_dt.datetime.now(_dt.timezone.utc)))
        self.count += 1

    def close(self) -> None:
        for s in self.stamps:
            self._f.write(struct.pack("<q", s))
        now = _ticks(_dt.datetime.now(_dt.timezone.utc))
        hdr = HEADER.pack(b"LUCAM-RECORDER", 0, MONO, 0, self.width, self.height, self.depth,
                          self.count, b"OpenCollimator".ljust(40, b"\0"), b"".ljust(40, b"\0"),
                          b"".ljust(40, b"\0"), now, now)
        self._f.seek(0)
        self._f.write(hdr)
        self._f.close()
