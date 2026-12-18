"""Manual, anonymous GitHub release checks and platform installer verification."""

import hashlib
import json
import platform
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import platform_support as host


VERSION = Path(__file__).with_name("version.txt").read_text(encoding="ascii").strip()
REPOSITORY = "Iannis623/Scorework"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_JSON = 1024 * 1024
MAX_INSTALLER = 32 * 1024 * 1024


def parts(version):
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", version):
        raise ValueError("Expected a regular Scorework release such as 0.1.0.")
    return tuple(map(int, version.split(".")))


def installer_name(version, windows):
    parts(version)
    suffix = "Windows-x64.exe" if windows else "Linux-x86_64.run"
    return f"Scorework-{version}-{suffix}"


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    size: int = 0
    sha256: str = ""

    @property
    def page(self):
        return f"{RELEASES}/tag/v{self.version}"

    @property
    def name(self):
        return installer_name(self.version, host.WINDOWS)

    @property
    def url(self):
        return f"{RELEASES}/download/v{self.version}/{self.name}"

    @property
    def newer(self):
        return parts(self.version) > parts(VERSION)


def parse(data):
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("GitHub did not return a published, regular Scorework release.")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("Missing version tag on the Scorework release.")
    version = tag[1:]
    parts(version)
    notes = data.get("body") or ""
    if not isinstance(notes, str) or not isinstance(data.get("assets"), list):
        raise ValueError("Invalid release details.")
    info = Release(version, notes[:12000])
    matches = [
        a for a in data["assets"] if isinstance(a, dict) and a.get("name") == info.name
    ]
    if not matches:
        return info
    asset = matches[0]
    size = asset.get("size")
    digest = asset.get("digest")
    if (
        len(matches) != 1
        or asset.get("state") != "uploaded"
        or asset.get("browser_download_url") != info.url
        or type(size) is not int or not 0 < size <= MAX_INSTALLER
        or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    ):
        raise ValueError("The installer details or GitHub SHA-256 are invalid. No update was installed.")
    return Release(version, info.notes, size, digest[7:])


class _Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if dest.scheme != "https" or dest.netloc not in {
            "github.com", "api.github.com", "release-assets.githubusercontent.com",
            "objects.githubusercontent.com", "github-releases.githubusercontent.com",
        }:
            raise ValueError("Unexpected GitHub download redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, accept):
    headers = {"Accept": accept, "User-Agent": f"Scorework/{VERSION}"}
    request = Request(url, headers=headers)
    try:
        return build_opener(_Redirects()).open(request, timeout=20)
    except HTTPError as exc:
        exc.close()
        if exc.code in (403, 429):
            raise RuntimeError("GitHub is limiting requests. Please try again later.") from None
        if exc.code == 404 and url == LATEST:
            raise RuntimeError("No public Scorework release is available yet.") from None
        raise RuntimeError(f"GitHub returned HTTP {exc.code}. Please try again later.") from None


def latest():
    with _open(LATEST, "application/vnd.github+json") as response:
        payload = response.read(MAX_JSON + 1)
    if len(payload) > MAX_JSON:
        raise ValueError("The GitHub release description is too large.")
    return parse(json.loads(payload))


def _check(info):
    if not info.newer:
        raise ValueError("This installer would reinstall or downgrade Scorework.")
    if not 0 < info.size <= MAX_INSTALLER or not re.fullmatch(r"[a-f0-9]{64}", info.sha256):
        raise ValueError("The installer is missing a size or checksum.")
    if platform.machine().lower() not in ("x86_64", "amd64") or platform.system() not in ("Windows", "Linux"):
        raise RuntimeError("Automatic setup requires an x64 Windows or Linux computer.")


def download(info, root, progress=lambda n: None, cancelled=lambda: False):
    """Use a fresh private directory and publish only complete, verified files."""
    _check(info)
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix="release-", dir=root))
    target = folder / info.name
    try:
        with _open(info.url, "application/octet-stream") as response, target.open("xb") as dest:
            count = 0
            digest = hashlib.sha256()
            while True:
                if cancelled():
                    raise InterruptedError("Update cancelled.")
                data = response.read(64 * 1024)
                if not data:
                    break
                count += len(data)
                if count > info.size:
                    raise ValueError("The installer is bigger than expected.")
                digest.update(data)
                dest.write(data)
                progress(count)
        if count != info.size or digest.hexdigest() != info.sha256:
            raise ValueError("The download failed SHA-256 verification. The current version is unchanged.")
        if cancelled():
            raise InterruptedError("Update cancelled.")
        return target
    except BaseException:
        target.unlink(missing_ok=True)
        folder.rmdir()
        raise


def command(info, path):
    """Verify again at handoff. No command, flags or filenames come from release notes."""
    _check(info)
    meta = path.lstat()
    if (
        path.name != info.name or not stat.S_ISREG(meta.st_mode) or meta.st_size != info.size
        or hashlib.sha256(path.read_bytes()).hexdigest() != info.sha256
    ):
        raise ValueError("The downloaded installer changed. Download it again.")
    if host.WINDOWS:
        return str(path), ["/UPDATE"]
    return "/usr/bin/python3", ["-I", "-B", str(path), "--update"]


@contextmanager
def desktop_lock(root, *, installing=False, timeout=15):
    """Permit several desktops but never replace a runtime used by an open desktop."""
    root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with (root / ".desktop.lock").open("a+b") as marker:
        while True:
            try:
                host.lock_file(marker, wait=False, shared=not installing)
                break
            except BlockingIOError:
                if not installing:
                    raise RuntimeError("Setup is in progress. Open Scorework again when it finishes.") from None
                if time.monotonic() >= deadline:
                    raise RuntimeError("Close all Scorework windows, then run setup again.") from None
                time.sleep(0.25)
        yield


def installed_version(root):
    path = root / "app/version.txt"
    return parts(path.read_text(encoding="ascii").strip()) if path.is_file() else (0, 0, 0)
