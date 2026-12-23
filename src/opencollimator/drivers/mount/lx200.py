"""LX200 protocol mount over serial or TCP (OnStep, OnStepX, Meade, many others).

Uses the ``:Mgdnnnn#`` pulse guide command (d = n/s/e/w, nnnn = ms),
``:Sr``/``:Sd``/``:MS#`` for GoTo (coordinates of the date) and ``:Q#`` to stop
all motion.
"""
from __future__ import annotations

import re
import socket
import threading
import time

from .base import Direction, Mount, MountError

_LETTER = {Direction.NORTH: "n", Direction.SOUTH: "s", Direction.EAST: "e", Direction.WEST: "w"}


class LX200Mount(Mount):
    driver_name = "LX200 / OnStep"

    def __init__(self, port: str, baud: int = 9600):
        """port: a serial port (COM3, /dev/ttyUSB0) or host:port for TCP (e.g. 192.168.0.1:9999)."""
        super().__init__()
        self.port = port
        self.baud = baud
        self._io = None
        self._lock = threading.Lock()

    def connect(self) -> str:
        if ":" in self.port and not self.port.upper().startswith("COM"):
            host, p = self.port.rsplit(":", 1)
            sock = socket.create_connection((host, int(p)), timeout=3)
            self._io = ("tcp", sock)
        else:
            try:
                import serial  # type: ignore
            except ImportError as e:
                raise MountError("Install 'pyserial' for serial mounts") from e
            self._io = ("serial", serial.Serial(self.port, self.baud, timeout=2))
        name = self._query(":GVP#") or "LX200 mount"
        return name

    def _send(self, cmd: str) -> None:
        kind, io = self._io or (None, None)
        if io is None:
            raise MountError("Mount not connected")
        with self._lock:
            if kind == "tcp":
                io.sendall(cmd.encode("ascii"))
            else:
                io.write(cmd.encode("ascii"))

    def _query_char(self, cmd: str) -> str:
        """Commands such as :Sr and :MS# answer one character without a closing #."""
        kind, io = self._io
        with self._lock:
            try:
                if kind == "tcp":
                    io.sendall(cmd.encode("ascii"))
                    data = io.recv(64)
                else:
                    io.write(cmd.encode("ascii"))
                    data = io.read(1)
                    if data and data not in (b"0", b"1"):
                        data += io.read_until(b"#")
            except (TimeoutError, OSError):
                return ""
        return data.decode("ascii", "replace")

    def _query(self, cmd: str) -> str:
        kind, io = self._io
        with self._lock:
            try:
                if kind == "tcp":
                    io.sendall(cmd.encode("ascii"))
                    data = io.recv(64)
                else:
                    io.write(cmd.encode("ascii"))
                    data = io.read_until(b"#")
            except (TimeoutError, OSError):
                return ""
        return data.decode("ascii", "replace").rstrip("#")

    def disconnect(self) -> None:
        if self._io:
            try:
                self._io[1].close()
            except Exception:  # noqa: BLE001
                pass
        self._io = None

    def _pulse(self, direction: Direction, ms: int) -> None:
        self._send(f":Mg{_LETTER[direction]}{int(ms):04d}#")

    def abort(self) -> None:
        self._send(":Q#")

    # --- hand-controller motion -------------------------------------------
    def can_move(self) -> bool:
        return True

    def move(self, direction: Direction, rate_sidereal: float) -> None:
        if self.blocked:
            raise MountError("Moves blocked by emergency stop")
        # LX200 rates: guide, centre, find, slew (the mount decides the actual speeds)
        rate = ":RG#" if rate_sidereal <= 1 else ":RC#" if rate_sidereal <= 8 else ":RM#" if rate_sidereal <= 64 \
            else ":RS#"
        self._send(rate)
        self._send(f":M{_LETTER[direction]}#")

    def stop_move(self) -> None:
        for d in "nsew":
            self._send(f":Q{d}#")

    # --- GoTo -------------------------------------------------------------
    def can_goto(self) -> bool:
        return True

    def _set_target(self, ra_deg: float, dec_deg: float) -> None:
        h = (ra_deg % 360.0) / 15.0
        hh, rem = int(h), (h - int(h)) * 60
        mm, ss = int(rem), round((rem - int(rem)) * 60)
        if ss == 60:
            mm, ss = mm + 1, 0
        if mm == 60:
            hh, mm = (hh + 1) % 24, 0
        sign = "-" if dec_deg < 0 else "+"
        d = abs(dec_deg)
        dd, rem = int(d), (d - int(d)) * 60
        dm, ds = int(rem), round((rem - int(rem)) * 60)
        if ds == 60:
            dm, ds = dm + 1, 0
        if dm == 60:
            dd, dm = dd + 1, 0
        if self._query_char(f":Sr{hh:02d}:{mm:02d}:{ss:02d}#")[:1] != "1":
            raise MountError("The mount refused the target RA")
        if self._query_char(f":Sd{sign}{dd:02d}*{dm:02d}:{ds:02d}#")[:1] != "1":
            raise MountError("The mount refused the target Dec")

    def slew_to(self, ra_deg: float, dec_deg: float) -> None:
        self._set_target(ra_deg, dec_deg)
        reply = self._query_char(":MS#")
        if reply[:1] != "0":
            raise MountError(f"The mount refused the slew: {reply[1:].strip('#') or 'below horizon or limits'}")
        self._slew_started = time.monotonic()

    _slew_started = 0.0

    def can_sync(self) -> bool:
        return True

    def sync_to(self, ra_deg: float, dec_deg: float) -> None:
        self._set_target(ra_deg, dec_deg)
        self._query(":CM#")  # replies with an object name or text, ending in #

    def is_slewing(self) -> bool:
        # :D# returns a bar string while slewing and an empty string when done
        if time.monotonic() - self._slew_started < 1.0:
            return True
        return bool(self._query(":D#").strip())

    @staticmethod
    def _parse_sexa(text: str) -> float | None:
        nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
        if not nums:
            return None
        v = nums[0] + (nums[1] / 60 if len(nums) > 1 else 0) + (nums[2] / 3600 if len(nums) > 2 else 0)
        return -v if text.strip().startswith("-") else v

    def position(self) -> tuple[float, float] | None:
        ra, dec = self._parse_sexa(self._query(":GR#")), self._parse_sexa(self._query(":GD#"))
        if ra is None or dec is None:
            return None
        return ra * 15.0, dec

    def site(self) -> tuple[float, float] | None:
        lat, lon = self._parse_sexa(self._query(":Gt#")), self._parse_sexa(self._query(":Gg#"))
        if lat is None or lon is None:
            return None
        # LX200 longitude is positive to the west
        return lat, (-lon + 180.0) % 360.0 - 180.0
