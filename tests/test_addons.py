import io
import os
import tarfile
import zipfile

import pytest

from opencollimator.addons.catalogue import pick_zwo_library
from opencollimator.addons.download import DownloadError, _host_ok, fetch, safe_write, walk_archive


def _tar_bytes(files: dict[str, bytes]) -> bytes:
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w:bz2") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return bio.getvalue()


def _sdk_zip(tmp_path):
    inner = _tar_bytes({
        "ASI_linux_mac_SDK/lib/x64/libASICamera2.so.1.41": b"linux-x64",
        "ASI_linux_mac_SDK/lib/armv8/libASICamera2.so.1.41": b"linux-arm64",
        "ASI_linux_mac_SDK/lib/armv7/libASICamera2.so.1.41": b"linux-armv7",
        "ASI_linux_mac_SDK/lib/mac/libASICamera2.dylib.1.42": b"mac",
        "ASI_linux_mac_SDK/lib/mac_arm64/libASICamera2.dylib.1.42": b"mac-brew",
        "ASI_linux_mac_SDK/lib/._mac": b"junk",
        "ASI_linux_mac_SDK/lib/asi.rules": b"rules",
    })
    p = tmp_path / "sdk.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("ASI_Windows_SDK/ASI SDK/lib/x64/ASICamera2.dll", b"win-x64")
        z.writestr("ASI_Windows_SDK/ASI SDK/lib/x86/ASICamera2.dll", b"win-x86")
        z.writestr("ASI_linux_mac_SDK_V1.41.tar.bz2", inner)
        z.writestr("ASISDK_ANDROID.zip", b"not even a zip")  # skipped, never opened
    return p


def test_walk_nested_archive_and_pick(tmp_path):
    p = _sdk_zip(tmp_path)
    members = {m.path: m.data for m in walk_archive(p, skip=lambda n: "android" in n.lower())}
    paths = list(members)
    assert any("!/" in x for x in paths)  # found inside the nested tar
    cases = {("linux", "x64"): b"linux-x64", ("linux", "arm64"): b"linux-arm64", ("linux", "armv7"): b"linux-armv7",
             ("win32", "x64"): b"win-x64", ("win32", "x86"): b"win-x86",
             ("darwin", "arm64"): b"mac", ("darwin", "x64"): b"mac"}
    for (plat, arch), want in cases.items():
        assert members[pick_zwo_library(paths, plat, arch)] == want, (plat, arch)
    # no build for this CPU: refuse rather than install the wrong one
    assert pick_zwo_library([x for x in paths if "armv7" not in x], "linux", "armv7") is None


def test_zwo_install_from_archive(tmp_path, monkeypatch):
    from opencollimator.addons import catalogue
    from opencollimator.config import Settings

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "cfg" / "settings.json"))
    monkeypatch.setattr(catalogue, "_arch", lambda: "x64")
    monkeypatch.setattr(catalogue.sys, "platform", "linux")
    c = catalogue.ZwoSdk(id="zwo-sdk", name="ZWO", purpose="")
    lib = c._install_from_archive(_sdk_zip(tmp_path), lambda s: None)
    assert open(lib, "rb").read() == b"linux-x64"
    assert (tmp_path / "cfg" / "drivers" / "zwo-sdk" / "asi.rules").exists()


def test_safe_write_rejects_escape(tmp_path):
    out = safe_write(tmp_path / "d", "../../evil.so", b"x")
    assert out.parent == (tmp_path / "d").resolve()  # folders stripped, stays inside
    with pytest.raises(DownloadError):
        safe_write(tmp_path / "d", "..", b"x")


def test_only_official_https_hosts():
    hosts = ("zwoastro.com",)
    assert _host_ok("https://dl.zwoastro.com/x", hosts)
    assert _host_ok("https://e.zwoastro.com/a.zip", hosts)
    assert not _host_ok("http://dl.zwoastro.com/x", hosts)
    assert not _host_ok("https://zwoastro.com.evil.net/x", hosts)
    assert not _host_ok("https://evilzwoastro.com/x", hosts)


class _Resp:
    def __init__(self, status, headers=None, body=b""):
        self.status_code, self.headers, self.body = status, headers or {}, body

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]

    def close(self):
        pass


class _Session:
    def __init__(self, routes):
        self.routes = routes

    def get(self, url, **kw):
        return self.routes[url]


def test_fetch_follows_allowed_redirect_and_hashes(tmp_path):
    import hashlib

    body = b"abc" * 1000
    s = _Session({"https://dl.zwoastro.com/software?x": _Resp(302, {"location": "https://e.zwoastro.com/f.zip"}),
                  "https://e.zwoastro.com/f.zip": _Resp(200, {"content-length": str(len(body))}, body)})
    seen = []
    got = fetch("https://dl.zwoastro.com/software?x", ("zwoastro.com",), tmp_path, lambda n, t: seen.append(n),
                session=s)
    assert got.path.name == "f.zip" and got.size == len(body)
    assert got.sha256 == hashlib.sha256(body).hexdigest() and seen[-1] == len(body)


def test_fetch_refuses_redirect_elsewhere(tmp_path):
    s = _Session({"https://dl.zwoastro.com/a": _Resp(302, {"location": "https://mirror.example.com/f.zip"})})
    with pytest.raises(DownloadError):
        fetch("https://dl.zwoastro.com/a", ("zwoastro.com",), tmp_path, session=s)
    assert not list(tmp_path.iterdir())


def test_drivers_dialog_and_prompt(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from opencollimator.addons import Component, all_components
    from opencollimator.config import Settings
    from opencollimator.ui.addons import AddonDialog, DriversDialog

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "settings.json"))
    assert {c.id for c in all_components(only_supported=False)} >= {"zwo-sdk", "ascom-platform", "indi"}
    d = DriversDialog(log=lambda s: None)
    assert d.grid.count() >= 3
    d.close()
    c = Component(id="x", name="Test driver", purpose="For tests", kind="download", licence="MIT",
                  licence_url="https://example.org", hosts=())
    p = AddonDialog(c, "Needed for tests", log=lambda s: None)
    assert not p.btn_go.isEnabled()  # nothing downloads before the licence box is ticked
    p.chk.setChecked(True)
    assert p.btn_go.isEnabled()
    p.probe.wait(5000)
    p.close()


# ------------------------------------------------------------------ macOS library fixes
def _macho_fat(*cpus: int) -> bytes:
    import struct

    head = b"\xca\xfe\xba\xbe" + struct.pack(">I", len(cpus))
    for c in cpus:
        head += struct.pack(">IIIII", c, 0, 0, 0, 0)
    return head + b"\0" * 64


def test_macho_archs_and_libusb_relink():
    from opencollimator.addons.catalogue import macho_archs, relink_libusb

    assert macho_archs(_macho_fat(7, 0x01000007)) == {"i386", "x86_64"}
    assert macho_archs(b"\xcf\xfa\xed\xfe" + (0x0100000C).to_bytes(4, "little") + b"\0" * 8) == {"arm64"}
    assert macho_archs(b"not a library") == set()
    old = b"\0\0/opt/homebrew/opt/libusb/lib/libusb-1.0.0.dylib\0\0rest"
    new = relink_libusb(old)
    assert len(new) == len(old) and b"@loader_path/libusb-1.0.0.dylib\0" in new and b"homebrew" not in new
    assert new.endswith(b"rest")


def test_zwo_mac_arm64_takes_arm64_build(tmp_path, monkeypatch):
    from opencollimator.addons import catalogue
    from opencollimator.config import Settings

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "cfg" / "settings.json"))
    monkeypatch.setattr(catalogue, "_arch", lambda: "arm64")
    monkeypatch.setattr(catalogue.sys, "platform", "darwin")
    usb = tmp_path / "libusb-1.0.0.dylib"
    usb.write_bytes(b"usb")
    monkeypatch.setattr(catalogue, "libusb_for_mac", lambda: usb)
    signed = []
    monkeypatch.setattr(catalogue, "adhoc_sign", lambda p: signed.append(p))
    intel = _macho_fat(7, 0x01000007) + b"intel"
    arm = b"\xcf\xfa\xed\xfe" + (0x0100000C).to_bytes(4, "little") + b"\0" * 8 + \
        b"/opt/homebrew/lib/libusb-1.0.0.dylib\0arm"
    inner = _tar_bytes({"SDK/lib/mac/libASICamera2.dylib.1.42": intel,
                        "SDK/lib/mac_arm64/libASICamera2.dylib.1.42": arm})
    z = tmp_path / "sdk.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("ASI_linux_mac_SDK_V1.42.tar.bz2", inner)
    c = catalogue.ZwoSdk(id="zwo-sdk", name="ZWO", purpose="")
    lib = c._install_from_archive(z, lambda s: None)
    data = open(lib, "rb").read()
    assert data.endswith(b"arm") and b"@loader_path/libusb-1.0.0.dylib" in data
    assert signed and (tmp_path / "cfg" / "drivers" / "zwo-sdk" / "libusb-1.0.0.dylib").exists()


# ------------------------------------------------------------------ download resume
class _Broken(_Resp):
    def __init__(self, status, headers, body, cut):
        super().__init__(status, headers, body)
        self.cut = cut

    def iter_content(self, n):
        yield self.body[:self.cut]
        raise ConnectionError("stalled")


class _RangeSession:
    def __init__(self, body, cut, honour_range=True):
        self.body, self.cut, self.honour = body, cut, honour_range
        self.calls = []

    def get(self, url, headers=None, **kw):
        self.calls.append(dict(headers or {}))
        rng = (headers or {}).get("Range")
        if not self.calls[:-1]:
            return _Broken(200, {"content-length": str(len(self.body))}, self.body, self.cut)
        if rng and self.honour:
            start = int(rng.split("=")[1].rstrip("-"))
            return _Resp(206, {"content-length": str(len(self.body) - start)}, self.body[start:])
        return _Resp(200, {"content-length": str(len(self.body))}, self.body)


@pytest.mark.parametrize("honour", [True, False])
def test_fetch_resumes_after_stall(tmp_path, honour):
    import hashlib

    body = bytes(range(256)) * 400
    s = _RangeSession(body, 12345, honour)
    got = fetch("https://e.zwoastro.com/f.zip", ("zwoastro.com",), tmp_path, session=s, wait_s=0)
    assert got.path.read_bytes() == body and got.sha256 == hashlib.sha256(body).hexdigest()
    assert s.calls[1].get("Range") == "bytes=12345-"


# ------------------------------------------------------------------ Altair SDK
def _altair_zip(tmp_path, name="altaircamsdk_20260531_60.31589.20260531.zip"):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("inc/altaircam.h", b"header")
        z.writestr("win/x64/altaircam.dll", b"win-x64")
        z.writestr("win/x86/altaircam.dll", b"win-x86")
        z.writestr("win/arm64/altaircam.dll", b"win-arm64")
        z.writestr("winrt/x64/altaircam.dll", b"uwp")
        z.writestr("mac/libaltaircam.dylib", b"mac")
        z.writestr("linux/x64/libaltaircam.so", b"linux-x64")
        z.writestr("linux/arm64/libaltaircam.so", b"linux-arm64")
        z.writestr("linux/armhf/libaltaircam.so", b"linux-armhf")
        z.writestr("linux/udev/99-altaircam.rules", b"rules")
        z.writestr("android/arm64-v8a/libaltaircam.so", b"android")
    return p


def test_altair_pick_and_install(tmp_path, monkeypatch):
    from opencollimator.addons import catalogue
    from opencollimator.config import Settings

    p = _altair_zip(tmp_path)
    members = {m.path: m.data for m in walk_archive(p)}
    paths = list(members)
    cases = {("linux", "x64"): b"linux-x64", ("linux", "arm64"): b"linux-arm64", ("linux", "armv7"): b"linux-armhf",
             ("win32", "x64"): b"win-x64", ("win32", "x86"): b"win-x86", ("win32", "arm64"): b"win-arm64",
             ("darwin", "arm64"): b"mac"}
    for (plat, arch), want in cases.items():
        assert members[catalogue.pick_vendor_library(paths, "altaircam", plat, arch)] == want, (plat, arch)

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "cfg" / "settings.json"))
    monkeypatch.setattr(catalogue, "_arch", lambda: "x64")
    monkeypatch.setattr(catalogue.sys, "platform", "linux")
    from opencollimator.drivers.camera import touptek

    monkeypatch.setattr(touptek.sys, "platform", "linux")
    c = catalogue.AltairSdk(id="altair-sdk", name="Altair camera SDK", purpose="", kind="file")
    msg = c.use_existing(p)
    lib = tmp_path / "cfg" / "drivers" / "altair-sdk" / "libaltaircam.so"
    assert "ready" in msg and lib.read_bytes() == b"linux-x64"
    assert (lib.parent / "99-altaircam.rules").exists()
    assert touptek.find_library() == lib
    # the finished download is found in the Downloads folder
    dl = tmp_path / "Downloads"
    dl.mkdir()
    monkeypatch.setattr(catalogue, "downloads_folder", lambda: dl)
    assert c.downloaded() is None
    (dl / "altaircamsdk_x.zip.crdownload").write_bytes(b"partial")
    assert c.downloaded() is None
    _altair_zip(dl, "altaircamsdk_x.zip")
    assert c.downloaded().name == "altaircamsdk_x.zip"


def test_file_dialog_picks_up_download(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from opencollimator.addons import Component
    from opencollimator.ui.addons import AddonDialog

    got = []

    class C(Component):
        def downloaded(self):
            return target if target.exists() else None

        def use_existing(self, path):
            got.append(path)
            return "ready"

    target = tmp_path / "sdk.zip"
    c = C(id="t", name="Test SDK", purpose="", kind="file", publisher="Vendor", manual_steps=["a", "b"])
    d = AddonDialog(c, "needed", log=lambda s: None)
    assert d.btn_go.text() == "Open Vendor website" and d.btn_self.text() == "Choose downloaded file..."
    d._check_downloads()
    target.write_bytes(b"zip")
    d._check_downloads()  # first sight: wait for the size to hold still
    assert not got
    d._check_downloads()
    assert got == [target] and d.installed


def test_altair_auto_download_checks_checksum(tmp_path, monkeypatch):
    import hashlib

    from opencollimator.addons import catalogue
    from opencollimator.addons.download import Fetched
    from opencollimator.config import Settings

    monkeypatch.setattr(Settings, "path", staticmethod(lambda: tmp_path / "cfg" / "settings.json"))
    monkeypatch.setattr(catalogue, "_arch", lambda: "arm64")
    monkeypatch.setattr(catalogue.sys, "platform", "darwin")
    from opencollimator.drivers.camera import touptek

    monkeypatch.setattr(touptek.sys, "platform", "darwin")
    body = b"fake universal library"
    urls = []

    def fake_fetch(url, hosts, dest, progress=None, cancelled=None, **kw):
        urls.append((url, hosts))
        p = dest / "libaltaircam.bin"
        p.write_bytes(body)
        return Fetched(p, url, len(body), hashlib.sha256(body).hexdigest())

    monkeypatch.setattr(catalogue, "fetch", fake_fetch)
    c = catalogue.AltairSdk(id="altair-sdk", name="Altair camera SDK", purpose="", hosts=("raw.githubusercontent.com",))
    assert c.download_url().endswith(f"{catalogue.INDI_3RDPARTY_COMMIT}/libaltaircam/mac/libaltaircam.bin")
    with pytest.raises(DownloadError):  # wrong checksum: nothing installed
        c.install(lambda n, t: None, lambda: False, lambda s: None)
    lib = tmp_path / "cfg" / "drivers" / "altair-sdk" / "libaltaircam.dylib"
    assert not lib.exists()
    monkeypatch.setitem(catalogue.ALTAIR_INDI_BUILDS, ("darwin", "arm64"), ("mac", hashlib.sha256(body).hexdigest()))
    msg = c.install(lambda n, t: None, lambda: False, lambda s: None)
    assert "ready" in msg and lib.read_bytes() == body
    assert "Attribution 3.0" in (lib.parent / "LICENCE.txt").read_text()
    assert urls[0][0].startswith("https://raw.githubusercontent.com/indilib/indi-3rdparty/")
    monkeypatch.setattr(catalogue.sys, "platform", "win32")
    monkeypatch.setattr(catalogue, "_arch", lambda: "x64")
    assert c.download_url() is None  # Windows: the user brings Altair's zip
