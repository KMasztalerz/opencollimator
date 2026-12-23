"""OpenCollimator Motor Protocol (OCMP) v1: plain text over serial or TCP.

A tiny line-based protocol so anyone can build a motorised collimator with an
Arduino, ESP32, Raspberry Pi Pico or similar. Every command is one line ending
in ``\\n``; every reply is one line starting with ``OK`` or ``ERR``.

    HELLO            -> OK OCMP 1 <naxes> <name...>
    MOVE <axis> <n>  -> OK            relative move, axis from 0, n signed steps
    MOVING           -> OK <0|1>
    POS              -> OK <p0> <p1> ...   (step counters since power-up)
    STOP             -> OK            stop all motors immediately
    ENABLE <0|1>     -> OK            power the drivers on or off (optional)

See docs/MOTOR_PROTOCOL.md and firmware/ for a reference implementation.
"""
from __future__ import annotations

import socket
import threading

from .base import Collimator, CollimatorError


class TextProtocolCollimator(Collimator):
    driver_name = "OCMP serial/TCP"

    def __init__(self, port: str, baud: int = 115200, timeout: float = 2.0):
        super().__init__()
        self.port, self.baud, self.timeout = port, baud, timeout
        self._io = None
        self._buf = b""
        self._lock = threading.Lock()

    def connect(self) -> str:
        if ":" in self.port and not self.port.upper().startswith("COM"):
            host, p = self.port.rsplit(":", 1)
            s = socket.create_connection((host, int(p)), timeout=self.timeout)
            s.settimeout(self.timeout)
            self._io = ("tcp", s)
        else:
            try:
                import serial  # type: ignore
            except ImportError as e:
                raise CollimatorError("Install 'pyserial' for serial motor controllers") from e
            ser = serial.Serial(self.port, self.baud, timeout=self.timeout)
            self._io = ("serial", ser)
            import time
            time.sleep(2.0)  # many Arduinos reset when the port opens
            ser.reset_input_buffer()
        parts = self.cmd("HELLO").split()
        if len(parts) < 3 or parts[0] != "OCMP":
            raise CollimatorError(f"Unexpected reply to HELLO: {' '.join(parts)}")
        n = int(parts[2])
        name = " ".join(parts[3:]) or "OCMP controller"
        self.axes = [f"Motor {i + 1}" for i in range(n)]
        return f"{name} ({n} motors)"

    def _readline(self) -> str:
        kind, io = self._io
        while b"\n" not in self._buf:
            chunk = io.recv(256) if kind == "tcp" else io.read(io.in_waiting or 1)
            if not chunk:
                raise CollimatorError("Motor controller did not answer")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode("ascii", "replace").strip()

    def cmd(self, text: str) -> str:
        if self._io is None:
            raise CollimatorError("Not connected")
        kind, io = self._io
        with self._lock:
            data = (text + "\n").encode("ascii")
            try:
                io.sendall(data) if kind == "tcp" else io.write(data)
                reply = self._readline()
            except (TimeoutError, OSError) as e:
                raise CollimatorError(f"Motor controller: {e}") from e
        if reply.startswith("ERR"):
            raise CollimatorError(f"Motor controller: {reply[3:].strip() or 'error'}")
        if not reply.startswith("OK"):
            raise CollimatorError(f"Motor controller: unexpected reply {reply!r}")
        return reply[2:].strip()

    def disconnect(self) -> None:
        if self._io:
            try:
                self.cmd("STOP")
            except Exception:  # noqa: BLE001
                pass
            try:
                self._io[1].close()
            except Exception:  # noqa: BLE001
                pass
        self._io = None

    def _move(self, axis: int, steps: int) -> None:
        self.cmd(f"MOVE {axis} {steps}")

    def is_moving(self) -> bool:
        return self.cmd("MOVING").strip() == "1"

    def positions(self) -> list[int]:
        return [int(v) for v in self.cmd("POS").split()]

    def abort(self) -> None:
        self.cmd("STOP")
