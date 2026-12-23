"""Capture thread: owns the camera, grabs frames and hands the newest to the UI."""
from __future__ import annotations

import queue
import re
import threading
import time
import traceback
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QThread, Signal

from ..drivers.camera.base import Camera, CameraInfo


def friendly_error(e: BaseException) -> str:
    """One readable line instead of a library's raw exception text."""
    text = str(e).strip() or type(e).__name__
    if "Max retries exceeded" in text or "NewConnectionError" in text or "ConnectTimeout" in text \
            or isinstance(e, (ConnectionError, TimeoutError)):
        m = re.search(r"host='([^']+)', port=(\d+)", text)
        where = f" at {m.group(1)}:{m.group(2)}" if m else ""
        return f"No answer from the device{where}: check that it is on and the address is right"
    text = text.splitlines()[0]
    return text if len(text) <= 200 else text[:197] + "..."


class CaptureWorker(QThread):
    connected = Signal(object)  # CameraInfo
    failed = Signal(str)
    connect_failed = Signal(str)  # the camera could not be opened: nothing will be captured
    finished_source = Signal()  # end of a video file
    stopped = Signal()

    def __init__(self, factory: Callable[[], Camera], parent=None):
        super().__init__(parent)
        self.factory = factory
        self.camera: Camera | None = None
        self._cmds: queue.Queue = queue.Queue()
        self._running = threading.Event()
        self._running.set()  # set here, not in run(): a stop() before the thread starts must stick
        self._lock = threading.Lock()
        self._latest: tuple[np.ndarray, float] | None = None
        self.frames = 0
        self.fps = 0.0
        self._fps_t = time.monotonic()
        self._fps_n = 0
        self.recorder = None
        self.paused = False

    # --- called from the UI thread ----------------------------------------
    def command(self, name: str, *args) -> None:
        """Run a camera method on the capture thread (needed for COM drivers)."""
        self._cmds.put((name, args))

    def take_latest(self) -> tuple[np.ndarray, float] | None:
        with self._lock:
            f, self._latest = self._latest, None
        return f

    def stop(self) -> None:
        self._running.clear()

    # --- thread ------------------------------------------------------------
    def run(self) -> None:
        try:
            self.camera = self.factory()
            info: CameraInfo = self.camera.connect()
            self.camera.start()
        except Exception as e:  # noqa: BLE001
            self.connect_failed.emit(friendly_error(e))
            self.camera = None
            return
        if not self._running.is_set():  # stopped while connecting: let go of the camera quietly
            try:
                self.camera.stop()
                self.camera.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.stopped.emit()
            return
        self.connected.emit(info)
        try:
            while self._running.is_set():
                self._drain()
                if self.paused:
                    time.sleep(0.05)
                    continue
                f = self.camera.grab()
                if f is None:
                    if getattr(self.camera, "finished", False):
                        self.finished_source.emit()
                        self.paused = True
                    continue
                t = time.monotonic()
                with self._lock:
                    self._latest = (f, t)
                if self.recorder is not None:
                    try:
                        self.recorder.write(f)
                    except Exception:  # noqa: BLE001
                        self.recorder = None
                self.frames += 1
                self._fps_n += 1
                if t - self._fps_t >= 1.0:
                    self.fps = self._fps_n / (t - self._fps_t)
                    self._fps_t, self._fps_n = t, 0
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"Capture error: {e}\n{traceback.format_exc(limit=2)}")
        finally:
            try:
                self.camera.stop()
                self.camera.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.stopped.emit()

    def _drain(self) -> None:
        while True:
            try:
                name, args = self._cmds.get_nowait()
            except queue.Empty:
                return
            try:
                if name == "pause":
                    self.paused = bool(args[0])
                elif name == "restart":
                    rw = getattr(self.camera, "_rewind", None)
                    if rw:
                        rw()
                        self.camera.finished = False
                    self.paused = False
                else:
                    getattr(self.camera, name)(*args)
            except Exception as e:  # noqa: BLE001
                self.failed.emit(f"{name}: {e}")
