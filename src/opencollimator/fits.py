"""Minimal FITS image writer (no external dependency)."""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

import numpy as np


def _card(key: str, value, comment: str = "") -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, (int, np.integer)):
        v = f"{int(value):>20}"
    elif isinstance(value, float):
        v = f"{value:>20.10G}"
    else:
        v = "'" + str(value).replace("'", "''").ljust(8) + "'"
    s = f"{key:<8}= {v}"
    if comment:
        s += f" / {comment}"
    return s[:80].ljust(80).encode("ascii")


def write_fits(path: str | Path, img: np.ndarray, header: dict | None = None) -> None:
    a = np.asarray(img)
    if a.dtype == np.uint8:
        data, bitpix, bzero = a, 8, None
    elif a.dtype == np.uint16:
        data, bitpix, bzero = (a.astype(np.int32) - 32768).astype(">i2"), 16, 32768
    else:
        data, bitpix, bzero = a.astype(">f4"), -32, None
    cards = [_card("SIMPLE", True), _card("BITPIX", bitpix), _card("NAXIS", 2),
             _card("NAXIS1", a.shape[1]), _card("NAXIS2", a.shape[0])]
    if bzero is not None:
        cards += [_card("BZERO", bzero), _card("BSCALE", 1)]
    cards.append(_card("DATE-OBS", _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")))
    cards.append(_card("CREATOR", "OpenCollimator"))
    for k, v in (header or {}).items():
        cards.append(_card(k.upper()[:8], v))
    cards.append(b"END".ljust(80))
    hdr = b"".join(cards)
    hdr += b" " * (-len(hdr) % 2880)
    raw = np.ascontiguousarray(data).tobytes()
    raw += b"\0" * (-len(raw) % 2880)
    Path(path).write_bytes(hdr + raw)


def read_fits(path: str | Path) -> tuple[np.ndarray, dict]:
    """Read the primary image of a FITS file (2-D or the first plane of 3-D)."""
    raw = Path(path).read_bytes()
    header: dict = {}
    pos = 0
    while True:
        block = raw[pos:pos + 2880]
        if len(block) < 2880:
            raise ValueError("Truncated FITS header")
        pos += 2880
        done = False
        for i in range(0, 2880, 80):
            card = block[i:i + 80].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                done = True
                break
            if card[8:10] == "= ":
                val = card[10:].split("/")[0].strip()
                if val.startswith("'"):
                    val = card[10:].strip()[1:].split("'")[0].strip()
                else:
                    try:
                        val = int(val)
                    except ValueError:
                        try:
                            val = float(val)
                        except ValueError:
                            val = {"T": True, "F": False}.get(val, val)
                header[key] = val
        if done:
            break
    bitpix = int(header["BITPIX"])
    naxis = int(header.get("NAXIS", 0))
    if naxis < 2:
        raise ValueError("FITS file has no image")
    w, h = int(header["NAXIS1"]), int(header["NAXIS2"])
    dtype = {8: "u1", 16: ">i2", 32: ">i4", -32: ">f4", -64: ">f8"}[bitpix]
    n = w * h
    a = np.frombuffer(raw, dtype=dtype, count=n, offset=pos).reshape(h, w)
    bzero = float(header.get("BZERO", 0))
    bscale = float(header.get("BSCALE", 1))
    if bitpix == 16 and bzero == 32768 and bscale == 1:
        a = (a.astype(np.int32) + 32768).astype(np.uint16)
    elif bzero or bscale != 1:
        a = a.astype(np.float32) * bscale + bzero
    else:
        a = a.astype(a.dtype.newbyteorder("="))
    return a, header
