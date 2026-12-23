"""Local HTTP/JSON API so other programs can read OpenCollimator's measurements.

Off by default. When enabled it listens on 127.0.0.1 only (not reachable from
the network) and is read-only except for the explicit control endpoints.

GET  /api/v1/status       current measurements as JSON
GET  /api/v1/stack.png    the live stack image (8-bit PNG)
GET  /api/v1/frame.png    the latest frame, stretched (8-bit PNG)
POST /api/v1/reset_stack  clear the live stack
POST /api/v1/stop         same as the Stop button

Use it from scripts, NINA advanced sequencer "external script" steps, Node-RED,
a phone on the same computer, or anything that can make an HTTP request.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections.abc import Callable

import cv2
import numpy as np

DEFAULT_PORT = 8765


class CompanionAPI:
    def __init__(self, status: Callable[[], dict], images: Callable[[str], np.ndarray | None],
                 actions: dict[str, Callable[[], None]], port: int = DEFAULT_PORT, host: str = "127.0.0.1"):
        self.status, self.images, self.actions = status, images, actions
        self.host, self.port = host, port
        self._srv: ThreadingHTTPServer | None = None

    def start(self) -> None:
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # keep the console quiet
                pass

            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                path = self.path.split("?")[0].rstrip("/")
                if path in ("/api/v1/status", "/api/v1"):
                    try:
                        body = json.dumps(api.status(), allow_nan=False, default=str).encode()
                    except ValueError:
                        body = json.dumps(_clean(api.status()), default=str).encode()
                    self._send(200, body, "application/json")
                elif path in ("/api/v1/stack.png", "/api/v1/frame.png"):
                    img = api.images(path.rsplit("/", 1)[1][:-4])
                    if img is None:
                        self._send(404, b'{"error": "no image yet"}', "application/json")
                        return
                    ok, png = cv2.imencode(".png", img)
                    self._send(200, png.tobytes(), "image/png")
                else:
                    self._send(404, b'{"error": "unknown endpoint"}', "application/json")

            def do_POST(self):  # noqa: N802
                name = self.path.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
                fn = api.actions.get(name)
                if fn is None:
                    self._send(404, b'{"error": "unknown action"}', "application/json")
                    return
                fn()
                self._send(200, b'{"ok": true}', "application/json")

        self._srv = ThreadingHTTPServer((self.host, self.port), Handler)
        threading.Thread(target=self._srv.serve_forever, daemon=True, name="companion-api").start()

    def stop(self) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

    @property
    def running(self) -> bool:
        return self._srv is not None


def _clean(o):
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o
