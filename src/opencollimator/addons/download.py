"""Careful downloads for optional drivers.

* HTTPS only, and every redirect must stay on the hosts the component lists.
* Size limit, progress callback, cancel flag, SHA-256 of what was fetched.
* Archive extraction never writes outside the target folder and looks inside nested archives
  (vendor SDKs often ship a zip that holds a tar per platform).
"""
from __future__ import annotations

import hashlib
import io
import tarfile
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse

MAX_BYTES = 400 * 1024 * 1024
NESTED = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz", ".tar.xz")


class DownloadError(Exception):
    pass


@dataclass
class Fetched:
    path: Path
    url: str  # final address after redirects
    size: int
    sha256: str


def _host_ok(url: str, hosts: tuple[str, ...]) -> bool:
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        return False
    h = u.hostname.lower()
    return any(h == a or h.endswith("." + a) for a in hosts)


def _session():
    import requests

    s = requests.Session()
    s.headers["User-Agent"] = "OpenCollimator driver setup"
    return s


def resolve(url: str, hosts: tuple[str, ...], session=None, max_hops: int = 6, headers: dict | None = None):
    """Follow redirects by hand, checking each hop. Returns (final_url, response) of a streamed GET."""
    s = session or _session()
    for _ in range(max_hops):
        if not _host_ok(url, hosts):
            raise DownloadError(f"Refusing to download from {urlparse(url).hostname or url}: "
                                f"not an official source for this driver")
        r = s.get(url, stream=True, allow_redirects=False, timeout=30, headers=headers or {})
        if r.status_code in (301, 302, 303, 307, 308) and "location" in r.headers:
            url = urljoin(url, r.headers["location"])
            r.close()
            continue
        if r.status_code not in (200, 206):
            r.close()
            raise DownloadError(f"Server answered {r.status_code}")
        return url, r
    raise DownloadError("Too many redirects")


def probe_size(url: str, hosts: tuple[str, ...]) -> int | None:
    """Size in bytes, or None if the server does not say."""
    try:
        _, r = resolve(url, hosts)
    except Exception:  # noqa: BLE001
        return None
    try:
        n = int(r.headers.get("content-length", 0))
        return n or None
    finally:
        r.close()


def _network_error(e: BaseException) -> bool:
    try:
        import requests
    except ImportError:  # pragma: no cover
        return isinstance(e, OSError)
    return isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                          requests.exceptions.ChunkedEncodingError, OSError))


def fetch(url: str, hosts: tuple[str, ...], dest_dir: Path,
          progress: Callable[[int, int], None] | None = None,
          cancelled: Callable[[], bool] | None = None, session=None, max_bytes: int = MAX_BYTES,
          retries: int = 6, wait_s: float = 2.0) -> Fetched:
    """Download with resume: when the connection stalls or drops, ask again for the rest (HTTP Range)."""
    import time

    s = session or _session()
    final, r = resolve(url, hosts, s)
    total = int(r.headers.get("content-length", 0) or 0)
    if total > max_bytes:
        r.close()
        raise DownloadError("Download is larger than expected")
    name = PurePosixPath(urlparse(final).path).name or "download.bin"
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / name
    h = hashlib.sha256()
    n = 0
    failures = 0
    f = open(out, "wb")
    try:
        while True:
            try:
                for chunk in r.iter_content(256 * 1024):
                    if cancelled and cancelled():
                        raise DownloadError("Cancelled")
                    n += len(chunk)
                    if n > max_bytes:
                        raise DownloadError("Download is larger than expected")
                    f.write(chunk)
                    h.update(chunk)
                    if progress:
                        progress(n, total)
                r.close()
                if total and n < total:
                    raise ConnectionError(f"connection closed at {n} of {total} bytes")
                break
            except DownloadError:
                raise
            except Exception as e:  # noqa: BLE001
                r.close()
                if not _network_error(e):
                    raise
                failures += 1
                if failures > retries:
                    raise DownloadError(f"The download kept stopping ({e}). Try again later.") from e
                time.sleep(wait_s * failures)
                # ask for the rest; a server that ignores Range sends everything again
                final2, r = resolve(final, hosts, s, headers={"Range": f"bytes={n}-"})
                if r.status_code != 206:
                    f.seek(0)
                    f.truncate()
                    h = hashlib.sha256()
                    n = 0
                    total = int(r.headers.get("content-length", 0) or total)
    except BaseException:
        f.close()
        r.close()
        out.unlink(missing_ok=True)
        raise
    f.close()
    return Fetched(out, final, n, h.hexdigest())


# ------------------------------------------------------------------ archives
@dataclass
class Member:
    path: str  # path inside the archive, nested archives joined with "!/"
    data: bytes


def _is_nested(name: str) -> bool:
    n = name.lower()
    return any(n.endswith(x) for x in NESTED)


def walk_archive(path_or_bytes, label: str = "", depth: int = 0,
                 want: Callable[[str], bool] = lambda p: True, skip: Callable[[str], bool] = lambda p: False):
    """Yield Members for regular files inside zip/tar archives, descending into nested archives."""
    if depth > 3:
        return
    raw = path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes()
    bio = io.BytesIO(raw)
    if zipfile.is_zipfile(bio):
        with zipfile.ZipFile(bio) as z:
            for info in z.infolist():
                if info.is_dir() or (info.external_attr >> 16) & 0o170000 == 0o120000:  # folders, symlinks
                    continue
                p = f"{label}{info.filename}"
                if _is_nested(info.filename):
                    if not skip(info.filename):
                        yield from walk_archive(z.read(info), p + "!/", depth + 1, want, skip)
                elif want(p):
                    yield Member(p, z.read(info))
        return
    bio.seek(0)
    try:
        t = tarfile.open(fileobj=bio, mode="r:*")
    except tarfile.TarError:
        return
    with t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            p = f"{label}{m.name}"
            f = t.extractfile(m)
            if f is None:
                continue
            if _is_nested(m.name):
                if not skip(m.name):
                    yield from walk_archive(f.read(), p + "!/", depth + 1, want, skip)
            elif want(p):
                yield Member(p, f.read())


def safe_write(folder: Path, name: str, data: bytes) -> Path:
    """Write ``data`` as ``folder/name`` where name is a plain file name (no folders)."""
    base = PurePosixPath(name.replace("\\", "/")).name
    if not base or base in (".", ".."):
        raise DownloadError(f"Bad file name in archive: {name!r}")
    folder.mkdir(parents=True, exist_ok=True)
    out = (folder / base).resolve()
    if out.parent != folder.resolve():
        raise DownloadError(f"Bad file name in archive: {name!r}")
    tmp = tempfile.NamedTemporaryFile(dir=folder, delete=False)
    with tmp:
        tmp.write(data)
    Path(tmp.name).chmod(0o644)
    Path(tmp.name).replace(out)
    return out
