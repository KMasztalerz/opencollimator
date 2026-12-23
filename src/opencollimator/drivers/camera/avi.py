"""Reader for uncompressed AVI files, as written by astronomy capture programs.

SharpCap, FireCapture, Genika and most camera tools save uncompressed AVI
(8-bit mono 'Y800'/'GREY' or 24-bit BGR 'DIB'). OpenCV can read these too, but
its bundled FFmpeg crashes the whole process on some valid files (seen on a
24-bit BI_RGB file from 2009), and a crash cannot be caught. This reader parses
the RIFF structure itself, including OpenDML ('AVIX') files over 1 GB, and
gives the frames back bit for bit. Compressed files are left to OpenCV.
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

_MONO_FOURCC = {b"Y800", b"Y8  ", b"GREY", b"Y8\x00\x00"}


class UnsupportedAvi(ValueError):
    """The file is not an uncompressed AVI this reader understands (use OpenCV instead)."""


class AviReader:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._f = open(self.path, "rb")
        try:
            self._parse()
        except Exception:
            self._f.close()
            raise

    # -- parsing ---------------------------------------------------------
    def _parse(self) -> None:
        f = self._f
        size = f.seek(0, 2)
        f.seek(0)
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"AVI ":
            raise UnsupportedAvi("not an AVI file")
        self.fps = 25.0
        self.width = self.height = 0
        self._bmi: tuple | None = None
        self._palette: np.ndarray | None = None
        self._stream = None  # index of the first video stream
        self._frames: list[tuple[int, int]] = []  # (offset, size) of every frame of that stream
        pos = 0
        while pos + 12 <= size:  # top level: RIFF AVI, then RIFF AVIX for OpenDML files
            f.seek(pos)
            tag, length, form = struct.unpack("<4sI4s", f.read(12))
            if tag != b"RIFF":
                break
            self._walk(pos + 12, min(size, pos + 8 + length), form)
            pos += 8 + length + (length & 1)
        if self._bmi is None:
            raise UnsupportedAvi("no video stream")
        if not self._frames:
            raise UnsupportedAvi("no frames")

    def _walk(self, start: int, end: int, form: bytes) -> None:
        f = self._f
        pos = start
        stream = -1
        while pos + 8 <= end:
            f.seek(pos)
            cid, length = struct.unpack("<4sI", f.read(8))
            body = pos + 8
            if cid == b"LIST":
                kind = f.read(4)
                if kind == b"movi":
                    self._movi(body + 4, min(end, body + length))
                elif kind in (b"hdrl", b"strl", b"odml"):
                    if kind == b"strl":
                        stream += 1
                        self._strl(body + 4, min(end, body + length), stream)
                    else:
                        self._walk(body + 4, min(end, body + length), form)
            elif cid == b"avih" and length >= 4:
                us = struct.unpack("<I", f.read(4))[0]
                if us > 0:
                    self.fps = 1e6 / us
            pos = body + length + (length & 1)

    def _strl(self, start: int, end: int, index: int) -> None:
        f = self._f
        pos = start
        is_video = False
        while pos + 8 <= end:
            f.seek(pos)
            cid, length = struct.unpack("<4sI", f.read(8))
            if cid == b"strh" and length >= 28:
                h = f.read(min(length, 56))
                is_video = h[:4] == b"vids"
                scale, rate = struct.unpack("<II", h[20:28])
                if is_video and scale and rate and self._stream is None:
                    self.fps = rate / scale
            elif cid == b"strf" and is_video and self._stream is None and length >= 40:
                bmi = struct.unpack("<IiiHHIIiiII", f.read(40))
                self._stream = index
                self._bmi = bmi
                ncol = bmi[9] or (256 if bmi[4] == 8 else 0)
                if bmi[4] == 8 and length >= 40 + 4 * ncol and ncol:
                    pal = np.frombuffer(f.read(4 * ncol), np.uint8).reshape(-1, 4)[:, :3]
                    self._palette = pal
            pos += 8 + length + (length & 1)

    def _movi(self, start: int, end: int) -> None:
        if self._stream is None:
            raise UnsupportedAvi("frames come before the stream header")
        f = self._f
        want = (b"%02d" % self._stream)
        pos = start
        while pos + 8 <= end:
            f.seek(pos)
            cid, length = struct.unpack("<4sI", f.read(8))
            if cid == b"LIST":  # 'rec ' groups
                self._movi(pos + 12, min(end, pos + 8 + length))
            elif cid[:2] == want and cid[2:] in (b"db", b"dc") and length > 0:
                self._frames.append((pos + 8, length))
            pos += 8 + length + (length & 1)
        self._setup_format()

    def _setup_format(self) -> None:
        if self.width:
            return
        _size, w, h, _planes, bits, comp, _img, _xp, _yp, _used, _imp = self._bmi
        fourcc = struct.pack("<I", comp)
        self.width, self.top_down = w, h < 0
        self.height = abs(h)
        if comp == 0 and bits in (8, 24, 32):
            self.bits = bits
            self.stride = ((w * bits + 31) // 32) * 4
        elif fourcc in _MONO_FOURCC:
            self.bits = 8
            self.stride = w
            self.top_down = True  # these FourCCs are always stored top row first
        else:
            raise UnsupportedAvi(f"compressed AVI ({fourcc!r}, {bits} bit)")
        if self.bits == 8 and self._palette is not None:
            p = self._palette
            if np.array_equal(p[:, 0], p[:, 1]) and np.array_equal(p[:, 1], p[:, 2]) \
                    and np.array_equal(p[:, 0], np.arange(len(p), dtype=np.uint8)):
                self._palette = None  # identity grey palette: nothing to do
        # trust the frame size on disk over the rules: some writers pad mono rows to 4 bytes, some don't
        first = self._frames[0][1] if self._frames else 0
        if first and first % self.height == 0 and first // self.height >= (self.width * self.bits) // 8:
            self.stride = first // self.height
        self.frame_bytes = self.stride * self.height

    # -- reading ---------------------------------------------------------
    def __len__(self) -> int:
        return len(self._frames)

    def frame(self, i: int) -> np.ndarray:
        off, length = self._frames[i]
        if length < self.frame_bytes:
            raise EOFError(f"frame {i} is short")
        self._f.seek(off)
        buf = self._f.read(self.frame_bytes)
        if len(buf) < self.frame_bytes:
            raise EOFError
        rows = np.frombuffer(buf, np.uint8).reshape(self.height, self.stride)
        if self.bits == 8:
            a = rows[:, : self.width]
            if self._palette is not None:
                a = self._palette[a][:, :, ::-1]  # palette entries are BGRx; give RGB like the others
        else:
            n = self.bits // 8
            a = rows[:, : self.width * n].reshape(self.height, self.width, n)[:, :, 2::-1]  # BGR(x) -> RGB
        if not self.top_down:
            a = a[::-1]
        return np.ascontiguousarray(a)

    def close(self) -> None:
        self._f.close()
