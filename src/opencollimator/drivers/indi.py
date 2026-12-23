"""Minimal INDI client (XML over TCP, default port 7624).

INDI is the device protocol of KStars/Ekos, INDIGO-compatible servers,
StellarMate and Astroberry, mostly on Linux and Raspberry Pi. This client
covers what OpenCollimator needs: reading properties, switching and setting
numbers. It runs one background thread that parses the server's XML stream.
"""
from __future__ import annotations

import socket
import threading
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr


class IndiError(RuntimeError):
    pass


class IndiClient:
    def __init__(self, address: str = "localhost:7624", timeout: float = 5.0):
        host, _, port = address.partition(":")
        self.host, self.port = host or "localhost", int(port or 7624)
        self.timeout = timeout
        self.props: dict[tuple[str, str], dict] = {}
        self.messages: list[str] = []
        self._sock: socket.socket | None = None
        self._cond = threading.Condition()
        self._stop = False

    def connect(self) -> None:
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.settimeout(None)
        threading.Thread(target=self._reader, daemon=True, name="indi-reader").start()
        self.send('<getProperties version="1.7"/>')

    def close(self) -> None:
        self._stop = True
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None

    def send(self, xml: str) -> None:
        if self._sock is None:
            raise IndiError("INDI server not connected")
        self._sock.sendall(xml.encode("utf-8"))

    # --- stream parsing -----------------------------------------------
    def _reader(self) -> None:
        parser = ET.XMLPullParser(events=("end",))
        parser.feed("<stream>")  # the INDI stream has no single root element
        depth_tags = {"defNumberVector", "defSwitchVector", "defTextVector", "defLightVector",
                      "setNumberVector", "setSwitchVector", "setTextVector", "setLightVector", "message",
                      "delProperty", "defBLOBVector", "setBLOBVector"}
        while not self._stop:
            try:
                data = self._sock.recv(65536)
            except OSError:
                break
            if not data:
                break
            try:
                parser.feed(data)
                for _, el in parser.read_events():
                    if el.tag in depth_tags:
                        self._handle(el)
                        el.clear()
            except ET.ParseError:
                parser = ET.XMLPullParser(events=("end",))
                parser.feed("<stream>")

    def _handle(self, el: ET.Element) -> None:
        dev, name = el.get("device", ""), el.get("name", "")
        with self._cond:
            if el.tag == "message":
                self.messages.append(f"{dev}: {el.get('message', '')}")
            elif el.tag == "delProperty":
                for k in [k for k in self.props if k[0] == dev and (not name or k[1] == name)]:
                    del self.props[k]
            else:
                kind = el.tag[3:].replace("Vector", "").lower()  # number, switch, text, light, blob
                p = self.props.setdefault((dev, name), {"type": kind, "values": {}})
                if el.get("state"):
                    p["state"] = el.get("state")
                for child in el:
                    v = (child.text or "").strip()
                    if kind == "number":
                        try:
                            v = float(v)
                        except ValueError:
                            pass
                    p["values"][child.get("name")] = v
            self._cond.notify_all()

    # --- helpers ------------------------------------------------------
    def wait_prop(self, device: str, name: str, timeout: float | None = None) -> dict:
        end = time.monotonic() + (timeout or self.timeout)
        with self._cond:
            while (device, name) not in self.props:
                left = end - time.monotonic()
                if left <= 0:
                    raise IndiError(f"INDI property {device}.{name} not found")
                self._cond.wait(left)
            return self.props[(device, name)]

    def devices(self) -> list[str]:
        with self._cond:
            return sorted({d for d, _ in self.props})

    def state(self, device: str, name: str) -> str:
        with self._cond:
            return self.props.get((device, name), {}).get("state", "Idle")

    def set_switch(self, device: str, name: str, on: list[str], off: list[str] = ()) -> None:
        items = "".join(f"<oneSwitch name={quoteattr(n)}>On</oneSwitch>" for n in on)
        items += "".join(f"<oneSwitch name={quoteattr(n)}>Off</oneSwitch>" for n in off)
        self.send(f"<newSwitchVector device={quoteattr(device)} name={quoteattr(name)}>{items}</newSwitchVector>")

    def set_number(self, device: str, name: str, values: dict[str, float]) -> None:
        items = "".join(f"<oneNumber name={quoteattr(k)}>{escape(repr(float(v)))}</oneNumber>"
                        for k, v in values.items())
        self.send(f"<newNumberVector device={quoteattr(device)} name={quoteattr(name)}>{items}</newNumberVector>")

    def connect_device(self, device: str) -> None:
        p = self.wait_prop(device, "CONNECTION")
        if p["values"].get("CONNECT") != "On":
            self.set_switch(device, "CONNECTION", ["CONNECT"], ["DISCONNECT"])
            end = time.monotonic() + self.timeout * 2
            while time.monotonic() < end:
                if self.props[(device, "CONNECTION")]["values"].get("CONNECT") == "On":
                    break
                time.sleep(0.05)
            else:
                raise IndiError(f"{device} did not connect")
