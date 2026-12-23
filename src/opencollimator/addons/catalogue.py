"""The optional drivers OpenCollimator knows how to set up."""
from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from .base import Component, Status, register
from .download import DownloadError, fetch, walk_archive, safe_write

ZWO_HOSTS = ("zwoastro.com",)  # dl.zwoastro.com redirects to e.zwoastro.com
GITHUB_HOSTS = ("github.com", "api.github.com", "githubusercontent.com")


def _arch() -> str:
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "x64"
    if m in ("arm64", "aarch64"):
        return "arm64"
    if m.startswith("armv7") or m == "armv6l":
        return "armv7"
    return "x86"


# ------------------------------------------------------------------ ZWO SDK
# ZWO publishes one "ASI_Camera_SDK.zip" (about 115 MB) holding the Windows zip, the Linux/macOS tar and an
# Android zip (which we skip). dl.zwoastro.com redirects through api.zwoastro.com to e.zwoastro.com.
ZWO_SDK_URL = "https://dl.zwoastro.com/software?app=DeveloperCameraSdk&platform=windows86&region=Overseas"

_ZWO_ARCH_HINTS = {
    "x64": ("x64", "x86_64", "amd64"),
    "x86": ("x86", "i386", "win32"),
    "arm64": ("armv8", "arm64", "aarch64"),
    "armv7": ("armv7", "armhf"),
}


def zwo_library_name() -> str:
    return {"win32": "ASICamera2.dll", "darwin": "libASICamera2.dylib"}.get(sys.platform, "libASICamera2.so")


def pick_zwo_library(paths: list[str], plat: str | None = None, arch: str | None = None) -> str | None:
    """Choose the library build for this computer from the paths found in the SDK archive."""
    plat = plat or ("linux" if sys.platform.startswith("linux") else sys.platform)
    arch = arch or _arch()
    want = {"win32": ".dll", "darwin": ".dylib", "linux": ".so"}[plat]

    def is_lib(p: str) -> bool:
        low = p.replace("\\", "/").lower()
        b = Path(low).name
        if "android" in low or b.startswith("._"):
            return False
        if plat == "linux":
            return b.startswith("libasicamera2.so")
        if plat == "darwin":
            return b.startswith("libasicamera2.dylib")
        return b == "asicamera2.dll"

    libs = [p for p in paths if is_lib(p)]
    if plat == "win32":
        libs = [p for p in libs if want in p.lower()]
    if not libs:
        return None
    if plat == "darwin":
        # lib/mac is a universal (Intel + Apple Silicon) build that loads libusb from its own folder;
        # lib/mac_arm64 expects Homebrew's libusb, so it is only a fallback.
        universal = [p for p in libs if Path(p.replace("!/", "/")).parent.name.lower() == "mac"]
        return (universal or sorted(libs, key=len))[0]
    hints = _ZWO_ARCH_HINTS.get(arch, ())
    others = [h for a, hs in _ZWO_ARCH_HINTS.items() if a != arch for h in hs]

    def score(p: str) -> tuple[int, int]:
        parts = [s.lower() for s in p.replace("\\", "/").replace("!/", "/").split("/")]
        mine = any(s in hints for s in parts)
        theirs = any(s in others for s in parts)
        return (0 if mine else 2 if theirs else 1, -len(p))

    best = sorted(libs, key=score)[0]
    return best if score(best)[0] < 2 else None


_CPU = {7: "i386", 0x01000007: "x86_64", 12: "arm", 0x0100000C: "arm64"}


def macho_archs(data: bytes) -> set[str]:
    """CPU architectures inside a macOS library (thin or universal), from its Mach-O header."""
    import struct

    if len(data) < 8:
        return set()
    magic = data[:4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):  # universal: big-endian table
        n = struct.unpack(">I", data[4:8])[0]
        step = 20 if magic.endswith(b"\xbe") else 32
        out = set()
        for k in range(min(n, 16)):
            off = 8 + k * step
            if off + 4 > len(data):
                break
            out.add(_CPU.get(struct.unpack(">I", data[off:off + 4])[0], "other"))
        return out
    if magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):  # thin, little-endian
        return {_CPU.get(struct.unpack("<I", data[4:8])[0], "other")}
    return set()


def mac_arch() -> str:
    return "arm64" if _arch() == "arm64" else "x86_64"


def relink_libusb(data: bytes) -> bytes:
    """Point a library's absolute libusb reference (e.g. Homebrew's) at the copy next to it.

    The new path is shorter, so it fits in the same load command (padded with zeros). The change breaks
    the library's signature, so the caller signs it again (ad hoc) after writing it.
    """
    import re

    new = b"@loader_path/libusb-1.0.0.dylib"

    def sub(m):
        old = m.group(0)
        return new + b"\0" * (len(old) - len(new)) if len(old) >= len(new) else old

    return re.sub(rb"/[\x21-\x7e]*?/libusb-1\.0(?:\.0)?\.dylib", sub, data)


def adhoc_sign(path: Path) -> None:
    """Re-sign a changed library ad hoc so Apple silicon Macs load it (codesign ships with macOS)."""
    if sys.platform != "darwin":
        return
    r = subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(path)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise DownloadError(f"Could not sign {path.name}: {r.stderr.strip()}")


def libusb_for_mac() -> Path | None:
    """libusb (LGPL-2.1) ships with OpenCollimator on macOS through the 'libusb' Python package."""
    import importlib.util

    spec = importlib.util.find_spec("libusb")
    if spec is None or not spec.submodule_search_locations:
        return None
    arch = "arm64" if _arch() == "arm64" else "x86_64"
    for base in spec.submodule_search_locations:
        p = Path(base) / "_platform" / "macos" / arch / "libusb-1.0.dylib"
        if p.is_file():
            return p
    return None


class ZwoSdk(Component):
    def status(self) -> Status:
        from ..drivers.camera import zwo

        p = zwo.find_library()
        return Status(True, str(p)) if p else Status(False, "Not found")

    def download_url(self) -> str | None:
        return ZWO_SDK_URL

    def _install_from_archive(self, archive: Path, log) -> str:
        found: dict[str, bytes] = {}
        extras: dict[str, bytes] = {}
        for m in walk_archive(archive, skip=lambda n: "android" in n.lower()):
            low = m.path.lower()
            name = Path(low.replace("!/", "/")).name
            # real files can carry a version (libASICamera2.dylib.1.42); the plain names are symlinks
            if "asicamera2" in name and (name.endswith(".dll") or ".dylib" in name or ".so" in name):
                found[m.path] = m.data
            elif name == "asi.rules" or name.startswith("licen"):
                extras[m.path] = m.data
        if sys.platform == "darwin":
            # keep only builds that run on this Mac (ZWO's lib/mac has no arm64 build in some versions)
            found = {p: d for p, d in found.items() if mac_arch() in macho_archs(d)} or found
        pick = pick_zwo_library(list(found))
        if pick is None:
            raise DownloadError("This download has no ZWO library for your computer "
                                f"({sys.platform}, {_arch()}). Use 'I'll install it myself'.")
        dest = self.folder()
        data = found[pick]
        if sys.platform == "darwin":
            data = relink_libusb(data)
        out = safe_write(dest, zwo_library_name(), data)
        for p, extra in extras.items():
            safe_write(dest, Path(p.replace("!/", "/")).name, extra)
        if sys.platform == "darwin":
            usb = libusb_for_mac()
            if usb is None:
                raise DownloadError("libusb is missing from this OpenCollimator install; reinstall the app")
            safe_write(dest, "libusb-1.0.0.dylib", usb.read_bytes())
            if data is not found[pick] and data != found[pick]:
                adhoc_sign(out)
        log(f"ZWO SDK: installed {Path(pick.replace('!/', '/')).name} from {pick}")
        return str(out)

    def install(self, progress, cancelled, log) -> str:
        url = self.download_url()
        with tempfile.TemporaryDirectory() as tmp:
            got = fetch(url, self.hosts, Path(tmp), progress, cancelled)
            log(f"Downloaded {got.size / 1e6:.1f} MB from {got.url} (SHA-256 {got.sha256})")
            lib = self._install_from_archive(got.path, log)
        self.write_receipt(source=got.url, sha256=got.sha256, size=got.size, library=lib)
        from ..drivers.camera import zwo

        zwo.reset()
        msg = "ZWO camera support is ready."
        if sys.platform.startswith("linux") and not Path("/etc/udev/rules.d/99-asi.rules").exists():
            msg += " For use without root, also set up 'ZWO USB permissions' in Menu > Drivers."
        return msg

    def use_existing(self, path: Path) -> str:
        if path.suffix.lower() in (".zip", ".tar", ".gz", ".bz2", ".tgz", ".xz"):
            lib = self._install_from_archive(path, lambda s: None)
        else:
            lib = str(safe_write(self.folder(), zwo_library_name(), path.read_bytes()))
        self.write_receipt(source=str(path), library=lib)
        from ..drivers.camera import zwo

        zwo.reset()
        return "ZWO camera support is ready."


register(ZwoSdk(
    id="zwo-sdk", name="ZWO camera SDK",
    purpose="Lets OpenCollimator drive ZWO ASI cameras directly, in fast video mode.",
    kind="download", publisher="ZWO (Suzhou ZWO Co.)",
    licence="MIT licence (ZWO's license.txt, kept next to the library)",
    licence_url="https://metadata.ftp-master.debian.org/changelogs/non-free/liba/libasi/stable_copyright",
    homepage="https://www.zwoastro.com/software/", hosts=ZWO_HOSTS,
    notes=["About 115 MB: ZWO ships every platform in one file. Only the library for this computer is kept.",
           "Stored in your user folder, no administrator rights needed.",
           "Windows also needs ZWO's USB camera driver (offered next)."],
))


# ------------------------------------------------------------------ Altair SDK
# macOS and Linux: the INDI project publishes Altair's library (libaltaircam/<arch>/libaltaircam.bin) on
# GitHub, under the licence Altair gave it: Creative Commons Attribution 3.0 (debian/libaltaircam/copyright,
# "Copyright 2018 Altair Astro Limited"). We download it from a pinned commit and check its SHA-256.
# Windows (not in INDI): Altair's own SDK zip is on altairastro.help behind a free sign-in, so the user
# downloads it and the app takes the library from the zip (or finds it in Downloads by itself).
ALTAIR_SDK_PAGE = "https://www.altairastro.help/download-category/software/"
INDI_3RDPARTY_COMMIT = "b462a5504781e60d3fa496774d49700344d1522a"  # libaltaircam 60.33015 (2026-10-24)
ALTAIR_INDI_BUILDS = {  # (platform, arch) -> (folder, sha256)
    ("darwin", "x64"): ("mac", "a0e0ecacc7d82a160e71a03129d738317e7c91dbb4fc7f6ec69b11795693d6ab"),
    ("darwin", "arm64"): ("mac", "a0e0ecacc7d82a160e71a03129d738317e7c91dbb4fc7f6ec69b11795693d6ab"),
    ("linux", "x64"): ("x64", "8bb8258cef75dd60dbf657df35ff5f3b083b23f2a361a2db1fe1b776f0f5e2b8"),
    ("linux", "arm64"): ("arm64", "547d211313ae058cc470ebeeb8db4d35718979f931a04becb522dbc23b67f44d"),
    ("linux", "armv7"): ("armhf", "e5ba38beb9cc817864938a7eb8c2480895dde6440ada56af0b3f2e364bfc5f0a"),
}
ALTAIR_LICENCE_URL = ("https://github.com/indilib/indi-3rdparty/blob/"
                      f"{INDI_3RDPARTY_COMMIT}/debian/libaltaircam/copyright")


def _plat() -> str:
    return "linux" if sys.platform.startswith("linux") else sys.platform

_ARCH_HINTS = {
    "x64": ("x64", "x86_64", "amd64"),
    "x86": ("x86", "i386", "win32"),
    "arm64": ("arm64", "aarch64", "armv8"),
    "armv7": ("armhf", "armv7", "armel"),
}


def pick_vendor_library(paths: list[str], libname: str, plat: str | None = None,
                        arch: str | None = None) -> str | None:
    """Choose the build of a vendor library (e.g. 'altaircam') for this computer from archive paths."""
    plat = plat or ("linux" if sys.platform.startswith("linux") else sys.platform)
    arch = arch or _arch()
    names = {"win32": (f"{libname}.dll",), "darwin": (f"lib{libname}.dylib",),
             "linux": (f"lib{libname}.so",)}[plat]

    def norm(p: str) -> list[str]:
        return [s.lower() for s in p.replace("\\", "/").replace("!/", "/").split("/")]

    def is_lib(p: str) -> bool:
        parts = norm(p)
        b = parts[-1]
        if any(s in ("android", "winrt", "uwp", "__macosx") for s in parts) or b.startswith("._"):
            return False
        return any(b == n or b.startswith(n + ".") for n in names)

    libs = [p for p in paths if is_lib(p)]
    if not libs:
        return None
    if plat == "darwin":
        return sorted(libs, key=len)[0]  # Altair ships one universal (Intel + Apple silicon) build
    hints = _ARCH_HINTS.get(arch, ())
    others = [h for a, hs in _ARCH_HINTS.items() if a != arch for h in hs]

    def score(p: str) -> tuple[int, int]:
        parts = norm(p)[:-1]
        mine = any(s in hints for s in parts)
        theirs = any(s in others for s in parts)
        return (0 if mine else 2 if theirs else 1, len(p))

    best = sorted(libs, key=score)[0]
    return best if score(best)[0] < 2 else None


def downloads_folder() -> Path:
    return Path.home() / "Downloads"


def find_downloaded_sdk(pattern: str = "altaircamsdk*.zip", folder: Path | None = None) -> Path | None:
    """Newest finished SDK zip in the Downloads folder (browsers use other names while downloading)."""
    folder = folder or downloads_folder()
    try:
        found = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    return found[0] if found else None


class AltairSdk(Component):
    libname = "altaircam"
    zip_pattern = "altaircamsdk*.zip"

    def status(self) -> Status:
        from ..drivers.camera import touptek

        p = touptek.find_library(touptek.ALTAIR)
        return Status(True, str(p)) if p else Status(False, "Not found")

    def library_file(self) -> str:
        from ..drivers.camera import touptek

        return touptek.ALTAIR.library_name()

    def _install_from_archive(self, archive: Path) -> str:
        found: dict[str, bytes] = {}
        extras: dict[str, bytes] = {}
        for m in walk_archive(archive, skip=lambda n: "android" in n.lower()):
            name = Path(m.path.replace("!/", "/").replace("\\", "/")).name.lower()
            if self.libname in name and (name.endswith((".dll", ".dylib")) or ".so" in name):
                found[m.path] = m.data
            elif name.endswith(".rules") or name.startswith("licen"):
                extras[m.path] = m.data
        pick = pick_vendor_library(list(found), self.libname)
        if pick is None:
            raise DownloadError(f"This file has no {self.name} library for your computer "
                                f"({sys.platform}, {_arch()}). Choose Altair's camera SDK zip.")
        dest = self.folder()
        out = safe_write(dest, self.library_file(), found[pick])
        for p, data in extras.items():
            safe_write(dest, Path(p.replace("!/", "/").replace("\\", "/")).name, data)
        return str(out)

    def use_existing(self, path: Path) -> str:
        if path.suffix.lower() in (".zip", ".tar", ".gz", ".bz2", ".tgz", ".xz"):
            lib = self._install_from_archive(path)
        else:
            lib = str(safe_write(self.folder(), self.library_file(), path.read_bytes()))
        self.write_receipt(source=path.name, library=lib)
        from ..drivers.camera import touptek

        touptek.reset(touptek.ALTAIR)
        msg = "Altair camera support is ready. Choose your camera in the camera list."
        if sys.platform.startswith("linux"):
            msg += " If it is not listed, copy 99-altaircam.rules from the SDK to /etc/udev/rules.d."
        return msg

    def downloaded(self) -> Path | None:
        return find_downloaded_sdk(self.zip_pattern)

    # -- macOS / Linux: automatic download of the INDI copy
    def build(self) -> tuple[str, str] | None:
        return ALTAIR_INDI_BUILDS.get((_plat(), _arch()))

    def download_url(self) -> str | None:
        b = self.build()
        if b is None:
            return None
        return (f"https://raw.githubusercontent.com/indilib/indi-3rdparty/{INDI_3RDPARTY_COMMIT}/"
                f"libaltaircam/{b[0]}/libaltaircam.bin")

    def install(self, progress, cancelled, log) -> str:

        b, url = self.build(), self.download_url()
        if b is None or url is None:
            raise DownloadError(f"No Altair library is published for this computer ({_plat()}, {_arch()}).")
        with tempfile.TemporaryDirectory() as tmp:
            got = fetch(url, self.hosts, Path(tmp), progress, cancelled)
            if got.sha256 != b[1]:
                raise DownloadError("The downloaded Altair library is not the expected file (checksum differs); "
                                    "nothing was installed.")
            data = got.path.read_bytes()
        out = safe_write(self.folder(), self.library_file(), data)
        if _plat() == "linux":
            rules = ('SUBSYSTEM=="usb", ATTRS{idVendor}=="0547", MODE="0666"\n'
                     'SUBSYSTEM=="usb", ATTRS{idVendor}=="04b4", MODE="0666"\n'
                     'SUBSYSTEM=="usb", ATTRS{idVendor}=="16d0", MODE="0666"\n')
            safe_write(self.folder(), "99-altaircam.rules", rules.encode())
        safe_write(self.folder(), "LICENCE.txt",
                   b"Altair camera library, Copyright 2018 Altair Astro Limited.\n"
                   b"Licensed under Creative Commons Attribution 3.0 Unported, as published by the INDI project:\n"
                   + ALTAIR_LICENCE_URL.encode() + b"\n")
        log(f"Altair library: {got.size / 1e6:.1f} MB from {got.url} (SHA-256 {got.sha256})")
        self.write_receipt(source=got.url, sha256=got.sha256, size=got.size, library=str(out))
        from ..drivers.camera import touptek

        touptek.reset(touptek.ALTAIR)
        msg = "Altair camera support is ready. Choose your camera in the camera list."
        if _plat() == "linux" and not Path("/etc/udev/rules.d/99-altaircam.rules").exists():
            msg += (f" If it is not listed, copy {self.folder() / '99-altaircam.rules'} to /etc/udev/rules.d "
                    "and plug the camera in again.")
        return msg


_ALTAIR_AUTO = (_plat(), _arch()) in ALTAIR_INDI_BUILDS
register(AltairSdk(
    id="altair-sdk", name="Altair camera SDK",
    purpose="Lets OpenCollimator drive Altair cameras (Hypercam, GPCAM) directly, on Windows, macOS and Linux.",
    kind="download" if _ALTAIR_AUTO else "file", publisher="Altair Astro",
    licence=("Creative Commons Attribution 3.0 (Copyright Altair Astro Limited)" if _ALTAIR_AUTO
             else "Altair's own terms (no licence text is published with it)"),
    licence_url=ALTAIR_LICENCE_URL if _ALTAIR_AUTO else "",
    homepage=ALTAIR_SDK_PAGE, hosts=("raw.githubusercontent.com",),
    notes=(["Downloaded from the INDI project's GitHub, where Altair's library is published, "
            "and checked against a known checksum.",
            "About 9 MB on macOS (Intel and Apple silicon), 4-27 MB on Linux. Stored in your user folder.",
            "'I'll install it myself': choose Altair's own SDK zip from altairastro.help instead."]
           if _ALTAIR_AUTO else
           ["Altair asks you to sign in (a free account) before downloading, so OpenCollimator cannot "
            "fetch it for you.",
            "About 45 MB. Only the library for this computer is kept, in your user folder.",
            "You can also use Altair's ASCOM driver with 'ASCOM camera'."]),
    manual_steps=["Press 'Open Altair Astro website' and sign in (or register, it is free).",
                  "Download 'Altair Camera SDK' (a zip named altaircamsdk_...zip).",
                  "Come back here: OpenCollimator finds it in your Downloads folder by itself, "
                  "or press 'Choose downloaded file'."],
))


# ------------------------------------------------------------------ installers
def _run_installer(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]  # Windows asks for admin rights itself
    else:
        raise DownloadError("This installer is for Windows")


class WindowsInstaller(Component):
    url: str = ""

    def __init__(self, url: str = "", **kw):
        super().__init__(**kw)
        self.url = url

    def download_url(self) -> str | None:
        return self.url

    def install(self, progress, cancelled, log) -> str:
        dest = Path(tempfile.gettempdir()) / "OpenCollimator-installers"
        got = fetch(self.download_url(), self.hosts, dest, progress, cancelled)
        log(f"Downloaded {got.path.name}, {got.size / 1e6:.1f} MB from {got.url} (SHA-256 {got.sha256})")
        target = got.path
        if got.path.suffix.lower() == ".zip":
            exes = [m for m in walk_archive(got.path) if m.path.lower().endswith((".exe", ".msi"))]
            if not exes:
                raise DownloadError("No installer found in the download")
            target = safe_write(dest, exes[0].path, exes[0].data)
        self.write_receipt(source=got.url, sha256=got.sha256, size=got.size, installer=target.name)
        _run_installer(target)
        return f"{self.name}: the installer has started. Finish it, then restart OpenCollimator."


class ZwoWindowsDriver(WindowsInstaller):
    def status(self) -> Status:
        # The driver installs ZWO's USB filter; its uninstaller entry is the cheapest check.
        try:
            import winreg  # type: ignore

            for root in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                         r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        sub = winreg.EnumKey(k, i)
                        try:
                            with winreg.OpenKey(k, sub) as s:
                                name = str(winreg.QueryValueEx(s, "DisplayName")[0])
                        except OSError:
                            continue
                        if "zwo" in name.lower() and "driver" in name.lower():
                            return Status(True, name)
        except Exception:  # noqa: BLE001
            pass
        return Status(False, "Not found")


register(ZwoWindowsDriver(
    id="zwo-driver-win", name="ZWO USB camera driver",
    url="https://dl.zwoastro.com/software?app=AsiCameraDriver&platform=windows86&region=Overseas",
    purpose="Windows needs this once so it recognises ZWO cameras.",
    platforms=("win32",), kind="installer", publisher="ZWO",
    licence="ZWO's free driver, under ZWO's own terms", licence_url="https://www.zwoastro.com/software/",
    homepage="https://www.zwoastro.com/software/", hosts=ZWO_HOSTS,
    notes=["Runs ZWO's own installer; Windows will ask for administrator permission."],
))


class AscomPlatform(WindowsInstaller):
    def status(self) -> Status:
        try:
            import winreg  # type: ignore

            for path in (r"SOFTWARE\ASCOM\Platform", r"SOFTWARE\WOW6432Node\ASCOM\Platform"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
                        v = winreg.QueryValueEx(k, "Platform Version")[0]
                        return Status(True, f"Version {v}")
                except OSError:
                    continue
        except ImportError:
            pass
        return Status(False, "Not installed")

    def download_url(self) -> str | None:
        """Newest installer attached to the ASCOM Initiative's official GitHub release."""
        import requests

        r = requests.get("https://api.github.com/repos/ASCOMInitiative/ASCOMPlatform/releases/latest",
                         timeout=20, headers={"Accept": "application/vnd.github+json"})
        r.raise_for_status()
        assets = [a for a in r.json().get("assets", []) if a["name"].lower().endswith(".exe")]
        if not assets:
            raise DownloadError("The latest ASCOM release has no installer attached")
        assets.sort(key=lambda a: ("platform" not in a["name"].lower(), -a.get("size", 0)))
        return assets[0]["browser_download_url"]


register(AscomPlatform(
    id="ascom-platform", name="ASCOM Platform",
    purpose="Needed on Windows for ASCOM camera and mount drivers (the 'Choose...' window).",
    platforms=("win32",), kind="installer", publisher="ASCOM Initiative",
    licence="Free; ASCOM Platform licence", licence_url="https://ascom-standards.org/About/Index.htm",
    homepage="https://ascom-standards.org/Downloads/Index.htm", hosts=GITHUB_HOSTS,
    notes=["Downloaded from the ASCOM Initiative's official GitHub releases.",
           "After it, install the ASCOM driver for your camera or mount from its maker's website."],
))


# ------------------------------------------------------------------ Linux: ZWO USB permissions
class ZwoUdevRule(Component):
    TARGET = Path("/etc/udev/rules.d/99-asi.rules")
    RULE = ('ACTION=="add", ATTR{idVendor}=="03c3", RUN+="/bin/sh -c '
            "'/bin/echo 200 >/sys/module/usbcore/parameters/usbfs_memory_mb'\"\n"
            'SUBSYSTEMS=="usb", ATTR{idVendor}=="03c3", MODE="0666"\n')

    def status(self) -> Status:
        return Status(self.TARGET.exists(), str(self.TARGET) if self.TARGET.exists() else "Not set up")

    def install(self, progress, cancelled, log) -> str:
        if not shutil.which("pkexec"):
            raise DownloadError("pkexec is not available: copy the rule by hand (see 'I'll do it myself')")
        src = self.folder() / "asi.rules"
        rule = src.read_text() if src.exists() else self.RULE
        with tempfile.NamedTemporaryFile("w", suffix=".rules", delete=False) as f:
            f.write(rule)
        cmd = ["pkexec", "/bin/sh", "-c",
               f"install -m 0644 '{f.name}' '{self.TARGET}' && udevadm control --reload-rules && udevadm trigger"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        Path(f.name).unlink(missing_ok=True)
        if r.returncode != 0:
            raise DownloadError(r.stderr.strip() or "Permission was not granted")
        return "USB permissions set. Unplug the camera and plug it in again."


register(ZwoUdevRule(
    id="zwo-udev", name="ZWO USB permissions",
    purpose="Lets you use ZWO cameras on Linux without running as root.",
    platforms=("linux",), kind="system", publisher="ZWO rule file",
    licence="", homepage="https://www.zwoastro.com/software/",
    notes=["Your system asks for your password once, to add a rule to /etc/udev/rules.d."],
    manual_steps=["Copy asi.rules from the ZWO SDK to /etc/udev/rules.d/99-asi.rules",
                  "Unplug and replug the camera"],
))


# ------------------------------------------------------------------ INDI (explained, not installed)
class IndiServer(Component):
    def status(self) -> Status:
        if shutil.which("indiserver"):
            return Status(True, shutil.which("indiserver"))
        try:
            with socket.create_connection(("127.0.0.1", 7624), timeout=0.3):
                return Status(True, "INDI server running on this computer")
        except OSError:
            return Status(False, "Not found (only needed for INDI mounts)")


register(IndiServer(
    id="indi", name="INDI server",
    purpose="For INDI mounts (KStars/Ekos, StellarMate, Astroberry). Not needed for ASCOM, Alpaca or LX200.",
    platforms=("linux", "darwin"), kind="manual", publisher="INDI Library",
    licence="LGPL-2.1", licence_url="https://github.com/indilib/indi/blob/master/LICENSE",
    homepage="https://indilib.org/download.html",
    manual_steps=["Easiest: install KStars (it includes INDI), or use a StellarMate/Astroberry device.",
                  "Start your mount driver in Ekos, then choose INDI in OpenCollimator's mount list."],
))
