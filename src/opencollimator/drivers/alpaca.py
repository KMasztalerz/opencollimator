"""Minimal ASCOM Alpaca (HTTP) client shared by the camera and mount drivers.

Alpaca is the network version of ASCOM. It works on Windows, Linux and macOS,
and is served by ASCOM Remote, NINA, INDIGO, the ASCOM Alpaca simulators and
many native device servers (ZWO ASIAIR is not one; ZWO's own Alpaca driver is).
"""
from __future__ import annotations

import itertools
import json
import socket
import struct

import numpy as np

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

DISCOVERY_PORT = 32227
DISCOVERY_MSG = b"alpacadiscovery1"

_client_id = 4242
_txn = itertools.count(1)

# ImageBytes element type codes
_DTYPES = {1: "<i2", 2: "<i4", 3: "<f8", 4: "<f4", 6: "u1", 7: "<i8", 8: "<u2", 9: "<u4", 10: "<u8"}


class AlpacaError(RuntimeError):
    pass


def discover(timeout: float = 1.5) -> list[tuple[str, int]]:
    """Broadcast the Alpaca discovery message and return (host, port) of servers that answer."""
    found: set[tuple[str, int]] = set()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(timeout)
    try:
        for addr in ("255.255.255.255", "127.0.0.1"):
            try:
                s.sendto(DISCOVERY_MSG, (addr, DISCOVERY_PORT))
            except OSError:
                pass
        while True:
            try:
                data, (host, _) = s.recvfrom(1024)
            except (TimeoutError, OSError):
                break
            try:
                found.add((host, int(json.loads(data)["AlpacaPort"])))
            except (ValueError, KeyError):
                continue
    finally:
        s.close()
    return sorted(found)


class AlpacaDevice:
    def __init__(self, address: str, device_type: str, number: int = 0, timeout: float = 10.0):
        if requests is None:
            raise AlpacaError("The 'requests' package is required for Alpaca")
        if "://" not in address:
            address = "http://" + address
        self.base = f"{address.rstrip('/')}/api/v1/{device_type}/{number}"
        self.root = address.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    def _check(self, r) -> object:
        r.raise_for_status()
        d = r.json()
        if d.get("ErrorNumber", 0):
            raise AlpacaError(f"{d.get('ErrorNumber')}: {d.get('ErrorMessage')}")
        return d.get("Value")

    def get(self, name: str, **params):
        params.update(ClientID=_client_id, ClientTransactionID=next(_txn))
        return self._check(self.session.get(f"{self.base}/{name}", params=params, timeout=self.timeout))

    def put(self, name: str, **data):
        data.update(ClientID=_client_id, ClientTransactionID=next(_txn))
        return self._check(self.session.put(f"{self.base}/{name}", data=data, timeout=self.timeout))

    def configured_devices(self) -> list[dict]:
        r = self.session.get(f"{self.root}/management/v1/configureddevices", timeout=self.timeout)
        return self._check(r) or []

    def image_array(self) -> np.ndarray:
        """Download the last image, preferring the fast binary ImageBytes protocol."""
        params = dict(ClientID=_client_id, ClientTransactionID=next(_txn))
        r = self.session.get(f"{self.base}/imagearray", params=params, timeout=max(self.timeout, 30),
                             headers={"Accept": "application/imagebytes"})
        r.raise_for_status()
        if r.headers.get("Content-Type", "").startswith("application/imagebytes"):
            return parse_imagebytes(r.content)
        d = r.json()
        if d.get("ErrorNumber", 0):
            raise AlpacaError(d.get("ErrorMessage"))
        a = np.asarray(d["Value"])
        return a.transpose(1, 0, *range(2, a.ndim))  # Alpaca arrays are [x][y]


def parse_imagebytes(buf: bytes) -> np.ndarray:
    (ver, err, _ctid, _stid, start, _img_type, tx_type, rank, d1, d2, d3) = struct.unpack_from("<11i", buf, 0)
    if err:
        raise AlpacaError(buf[start:].decode("utf-8", "replace"))
    dtype = _DTYPES.get(tx_type)
    if dtype is None:
        raise AlpacaError(f"Unsupported ImageBytes element type {tx_type}")
    shape = (d1, d2) if rank == 2 else (d1, d2, d3)
    a = np.frombuffer(buf, dtype=dtype, offset=start, count=int(np.prod(shape))).reshape(shape)
    return a.transpose(1, 0, *range(2, a.ndim))
