"""Work alongside PHD2 through its event server (JSON-RPC over TCP, port 4400 + instance - 1).

When OpenCollimator moves the mount itself (Auto-centre pulses, Find a star slews), PHD2 would fight it
or lose its guide star. So while OpenCollimator moves the mount, PHD2's guiding is paused, and it is
resumed when OpenCollimator is done. Only what OpenCollimator paused is resumed: a pause the user made
in PHD2 is left alone. PHD2's guide steps are also kept, so the status can show its guiding error.

Protocol: https://github.com/OpenPHDGuiding/phd2/wiki/EventMonitoring
"""
from __future__ import annotations

import json
import math
import socket
import threading
import time
from collections import deque
from collections.abc import Callable

# AppState that each event implies (from the PHD2 documentation)
EVENT_STATE = {"GuideStep": "Guiding", "Paused": "Paused", "StartCalibration": "Calibrating",
               "LoopingExposures": "Looping", "LoopingExposuresStopped": "Stopped", "StarLost": "LostLock"}


class Phd2Error(RuntimeError):
    pass


class Phd2Client:
    def __init__(self, host: str = "127.0.0.1", instance: int = 1, log: Callable[[str], None] = print):
        self.host = host
        self.port = 4400 + max(1, instance) - 1
        self.log = log
        self.state = "Unknown"
        self.version = ""
        self.steps: deque = deque(maxlen=120)  # recent GuideStep events
        self.we_paused = False
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._id = 0
        self._replies: dict[int, dict] = {}
        self._reply_cv = threading.Condition()
        self._reader: threading.Thread | None = None

    # --- connection ------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self, timeout: float = 3.0) -> str:
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=timeout)
        except OSError as e:
            raise Phd2Error(f"PHD2 is not answering on {self.host}:{self.port}: start PHD2 and enable "
                            "Tools > Enable Server") from e
        self._sock.settimeout(None)
        self._reader = threading.Thread(target=self._read_loop, name="phd2", daemon=True)
        self._reader.start()
        try:
            self.state = str(self.call("get_app_state"))
        except Phd2Error:
            pass
        return f"PHD2 {self.version} ({self.state})".replace("  ", " ")

    def disconnect(self) -> None:
        if self.we_paused:
            try:
                self.resume()
            except Phd2Error:
                pass
        s, self._sock = self._sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        self.state = "Unknown"

    def _read_loop(self) -> None:
        buf = b""
        sock = self._sock
        try:
            while sock is not None:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        try:
                            self._handle(json.loads(line))
                        except ValueError:
                            continue
        except OSError:
            pass
        finally:
            if self._sock is sock:
                self._sock = None
                self.state = "Unknown"
                self.log("PHD2: connection closed")
            with self._reply_cv:
                self._reply_cv.notify_all()

    def _handle(self, msg: dict) -> None:
        if "jsonrpc" in msg and "id" in msg:
            with self._reply_cv:
                self._replies[msg["id"]] = msg
                self._reply_cv.notify_all()
            return
        ev = msg.get("Event")
        if ev == "Version":
            self.version = str(msg.get("PHDVersion", ""))
        elif ev == "AppState":
            self.state = str(msg.get("State", self.state))
        elif ev == "Resumed":
            self.state = "Guiding"
        elif ev in EVENT_STATE:
            self.state = EVENT_STATE[ev]
        if ev == "GuideStep":
            self.steps.append((time.monotonic(), float(msg.get("dx", 0.0)), float(msg.get("dy", 0.0))))

    # --- RPC -------------------------------------------------------------
    def call(self, method: str, params=None, timeout: float = 5.0):
        if self._sock is None:
            raise Phd2Error("PHD2 is not connected")
        with self._lock:
            self._id += 1
            rid = self._id
        req = {"method": method, "id": rid}
        if params is not None:
            req["params"] = params
        try:
            self._sock.sendall((json.dumps(req) + "\r\n").encode())
        except OSError as e:
            raise Phd2Error(f"PHD2: {e}") from e
        end = time.monotonic() + timeout
        with self._reply_cv:
            while rid not in self._replies:
                left = end - time.monotonic()
                if left <= 0 or self._sock is None:
                    raise Phd2Error(f"PHD2 did not answer {method}")
                self._reply_cv.wait(left)
            reply = self._replies.pop(rid)
        if "error" in reply:
            err = reply["error"]
            raise Phd2Error(f"PHD2 {method}: {err.get('message', err) if isinstance(err, dict) else err}")
        return reply.get("result")

    # --- what OpenCollimator needs ----------------------------------------
    @property
    def guiding(self) -> bool:
        return self.state in ("Guiding", "LostLock", "Calibrating")

    def pause(self, reason: str = "") -> bool:
        """Pause PHD2's guide output while OpenCollimator moves the mount. True when it paused."""
        if not self.connected or not self.guiding:
            return False
        self.call("set_paused", [True])  # exposures keep looping, only guide pulses stop
        self.we_paused = True
        self.state = "Paused"
        self.log(f"PHD2: guiding paused{' (' + reason + ')' if reason else ''}")
        return True

    def resume(self) -> bool:
        """Resume only a pause that OpenCollimator made."""
        if not self.connected or not self.we_paused:
            return False
        self.call("set_paused", [False])
        self.we_paused = False
        self.log("PHD2: guiding resumed")
        return True

    def guide_rms_px(self, window_s: float = 30.0) -> float | None:
        now = time.monotonic()
        recent = [(dx, dy) for t, dx, dy in self.steps if now - t <= window_s]
        if not recent:
            return None
        return math.sqrt(sum(dx * dx + dy * dy for dx, dy in recent) / len(recent))
