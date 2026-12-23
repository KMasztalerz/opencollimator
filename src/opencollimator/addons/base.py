"""Component description shared by all optional drivers."""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings


def user_driver_dir() -> Path:
    """Per-user folder for downloaded drivers (no admin rights needed)."""
    return Settings.path().parent / "drivers"


@dataclass
class Status:
    installed: bool
    detail: str = ""


@dataclass
class Component:
    id: str
    name: str
    purpose: str  # one line: what it is for
    platforms: tuple[str, ...] = ("win32", "darwin", "linux")
    #: how it is installed: "download" (we fetch and unpack it into the user folder),
    #: "installer" (we fetch the vendor's installer and start it), "manual" (we only explain and link),
    #: "file" (the user downloads it from the vendor, e.g. behind a sign-in; we take it from the file they got)
    kind: str = "download"
    publisher: str = ""
    licence: str = ""
    licence_url: str = ""
    homepage: str = ""  # vendor page for "I'll install it myself"
    hosts: tuple[str, ...] = ()  # official download hosts (redirects must stay on these)
    notes: list[str] = field(default_factory=list)
    manual_steps: list[str] = field(default_factory=list)

    # -- overridden by subclasses
    def supported(self) -> bool:
        return sys.platform in self.platforms or (sys.platform.startswith("linux") and "linux" in self.platforms)

    def status(self) -> Status:
        return Status(False)

    def download_url(self) -> str | None:
        """Address of the file to fetch (may ask the vendor's server)."""
        return None

    def install(self, progress: Callable[[int, int], None], cancelled: Callable[[], bool],
                log: Callable[[str], None]) -> str:
        """Download and install. Returns a short result line. Runs on a worker thread."""
        raise NotImplementedError

    def use_existing(self, path: Path) -> str:
        """Point the app at a copy the user already has. Returns a result line."""
        raise NotImplementedError

    def downloaded(self) -> Path | None:
        """kind "file": the user's finished download, if it is in their Downloads folder."""
        return None

    @property
    def accepts_file(self) -> bool:
        return type(self).use_existing is not Component.use_existing

    # -- helpers
    def folder(self) -> Path:
        return user_driver_dir() / self.id

    def write_receipt(self, **info) -> None:
        """Remember where a download came from (shown in Menu > Drivers)."""
        self.folder().mkdir(parents=True, exist_ok=True)
        info["installed_at"] = time.strftime("%Y-%m-%d %H:%M")
        (self.folder() / "SOURCE.json").write_text(json.dumps(info, indent=2))

    def receipt(self) -> dict:
        try:
            return json.loads((self.folder() / "SOURCE.json").read_text())
        except (OSError, ValueError):
            return {}


_REGISTRY: dict[str, Component] = {}


def register(c: Component) -> Component:
    _REGISTRY[c.id] = c
    return c


def all_components(only_supported: bool = True) -> list[Component]:
    from . import catalogue  # noqa: F401  (fills the registry)

    return [c for c in _REGISTRY.values() if c.supported() or not only_supported]


def get(cid: str) -> Component:
    from . import catalogue  # noqa: F401

    return _REGISTRY[cid]
