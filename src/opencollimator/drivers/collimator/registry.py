"""Driver registry with plug-in support.

Built-in drivers are listed here. Third-party packages (for example a vendor's
motorised collimation kit) can add their own without changing OpenCollimator,
by declaring a Python entry point in their ``pyproject.toml``::

    [project.entry-points."opencollimator.collimators"]
    acme-tilt = "acme_opencollimator:AcmeCollimator"

The class must subclass :class:`opencollimator.drivers.collimator.base.Collimator`
and accept a single string argument (the connection string the user types:
a port, an address or a device id). The same mechanism exists for cameras
(``opencollimator.cameras``) and mounts (``opencollimator.mounts``).
"""
from __future__ import annotations

from importlib.metadata import entry_points


def plugins(group: str) -> dict[str, type]:
    found = {}
    try:
        eps = entry_points(group=group)
    except TypeError:  # Python < 3.10 style
        eps = entry_points().get(group, [])
    for ep in eps:
        try:
            found[ep.name] = ep.load()
        except Exception:  # noqa: BLE001 - a broken plug-in must not stop the app
            continue
    return found


def collimator_drivers() -> dict[str, str]:
    """Name -> description of the connection string, for the UI."""
    out = {
        "Simulator": "",
        "OCMP serial/TCP (DIY Arduino/ESP32)": "Serial port (COM5, /dev/ttyACM0) or host:port",
        "Alpaca focusers": "server host:port, then device numbers, e.g. 127.0.0.1:11111 0,1,2",
        "INDI focusers": "INDI server host:port, then device names, e.g. localhost:7624 Focuser A,Focuser B,Focuser C",
    }
    import sys
    if sys.platform == "win32":
        out["ASCOM focusers"] = "ProgIDs separated by commas (leave empty to use the Chooser)"
    for name in plugins("opencollimator.collimators"):
        out[f"Plug-in: {name}"] = "Connection string (see the plug-in's documentation)"
    return out


def make_collimator(name: str, arg: str):
    from .focuser import FocuserCollimator
    from .simulator import SimulatorCollimator
    from .textproto import TextProtocolCollimator

    arg = arg.strip()
    if name == "Simulator":
        return SimulatorCollimator()
    if name.startswith("OCMP"):
        return TextProtocolCollimator(arg)
    if name == "Alpaca focusers":
        addr, _, ids = arg.partition(" ")
        return FocuserCollimator("alpaca", [int(i) for i in ids.replace(" ", "").split(",") if i], addr)
    if name == "ASCOM focusers":
        ids = [i.strip() for i in arg.split(",") if i.strip()]
        if not ids:
            from ..camera.ascom import choose
            ids = [p for p in (choose("Focuser") for _ in range(3)) if p]
        return FocuserCollimator("ascom", ids)
    if name == "INDI focusers":
        from .indi import IndiFocuserCollimator
        addr, _, names = arg.partition(" ")
        return IndiFocuserCollimator(addr, [n.strip() for n in names.split(",") if n.strip()])
    if name.startswith("Plug-in: "):
        cls = plugins("opencollimator.collimators")[name[len("Plug-in: "):]]
        return cls(arg)
    raise ValueError(name)
