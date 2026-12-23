import json
import os
import socket
import threading
import time

import pytest

from opencollimator.companion.phd2 import Phd2Client, Phd2Error


class FakePhd2:
    """Minimal PHD2 event server: initial events, set_paused / get_app_state, guide steps."""

    def __init__(self, state="Guiding"):
        self.state = state
        self.calls = []
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.conn = None
        threading.Thread(target=self._serve, daemon=True).start()

    def send(self, obj):
        self.conn.sendall((json.dumps(obj) + "\r\n").encode())

    def _serve(self):
        self.conn, _ = self.srv.accept()
        self.send({"Event": "Version", "PHDVersion": "2.6.13", "Inst": 1})
        self.send({"Event": "AppState", "State": self.state, "Inst": 1})
        buf = b""
        while True:
            try:
                chunk = self.conn.recv(4096)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                req = json.loads(line)
                self.calls.append((req["method"], req.get("params")))
                if req["method"] == "get_app_state":
                    self.send({"jsonrpc": "2.0", "result": self.state, "id": req["id"]})
                elif req["method"] == "set_paused":
                    self.state = "Paused" if req["params"][0] else "Guiding"
                    if req["params"][0]:
                        self.send({"Event": "Paused"})
                    self.send({"jsonrpc": "2.0", "result": 0, "id": req["id"]})
                else:
                    self.send({"jsonrpc": "2.0", "error": {"code": 1, "message": "unknown"}, "id": req["id"]})

    def close(self):
        for s in (self.conn, self.srv):
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass


def _client(fake):
    c = Phd2Client("127.0.0.1", log=lambda *_: None)
    c.port = fake.port
    return c


def test_pause_resume_only_our_own_pause():
    fake = FakePhd2("Guiding")
    c = _client(fake)
    assert "Guiding" in c.connect()
    assert c.version == "2.6.13" and c.guiding
    assert c.pause("Auto-centre") and c.we_paused
    assert ("set_paused", [True]) in fake.calls
    assert c.resume() and not c.we_paused
    assert ("set_paused", [False]) in fake.calls
    assert not c.resume()  # nothing of ours to resume
    c.disconnect()
    fake.close()


def test_no_pause_when_not_guiding_and_user_pause_kept():
    fake = FakePhd2("Looping")
    c = _client(fake)
    c.connect()
    assert not c.pause() and not c.we_paused
    fake.send({"Event": "Paused"})  # the user paused in PHD2
    time.sleep(0.1)
    assert c.state == "Paused"
    c.disconnect()  # must not resume a pause it did not make
    assert ("set_paused", [False]) not in fake.calls
    fake.close()


def test_guide_steps_and_errors():
    fake = FakePhd2("Guiding")
    c = _client(fake)
    c.connect()
    for dx, dy in ((0.3, 0.4), (0.3, 0.4)):
        fake.send({"Event": "GuideStep", "dx": dx, "dy": dy})
    time.sleep(0.1)
    assert c.guide_rms_px() == pytest.approx(0.5)
    with pytest.raises(Phd2Error, match="unknown"):
        c.call("no_such_method")
    c.disconnect()
    fake.close()


def test_connect_refused_explains():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    c = Phd2Client("127.0.0.1")
    c.port = port
    with pytest.raises(Phd2Error, match="Enable Server"):
        c.connect(timeout=1)


def test_window_pauses_phd2_for_autocentre(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    from opencollimator.config import Settings
    from opencollimator.ui.main_window import MainWindow

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    fake = FakePhd2("Guiding")
    w = MainWindow(Settings())
    w.settings.phd2_host = "127.0.0.1"
    w.settings.phd2_instance = fake.port - 4400 + 1
    w.act_phd2.setChecked(True)
    assert w.phd2 is not None and w.phd2.guiding
    w.phd2_pause("Auto-centre")
    assert w.phd2.we_paused
    w._mode_changed(False)  # Auto-centre off: guiding resumes
    assert not w.phd2.we_paused and ("set_paused", [False]) in fake.calls
    assert w.status_dict()["phd2"]["state"]
    w.act_phd2.setChecked(False)
    assert w.phd2 is None and not w.settings.phd2
    w.close()
    fake.close()
