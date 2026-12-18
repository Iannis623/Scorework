"""Release selection, integrity, desktop lifetime and rollback without a network."""

import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
import model_store
import platform_support as host
import releases
import worker_setup


def reject(fn, *args):
    try:
        fn(*args)
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError(f"Unexpectedly accepted {fn.__name__}")


def metadata(version, data):
    name = releases.installer_name(version, host.WINDOWS)
    return {
        "draft": False, "prerelease": False, "tag_name": "v" + version, "body": "Release notes",
        "assets": [{
            "name": name, "state": "uploaded", "size": len(data),
            "browser_download_url": f"{releases.RELEASES}/download/v{version}/{name}",
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }],
    }


def check_platform(root, windows):
    data = b"example for sha verification" * 8000
    release = metadata("9.10.2", data)
    asset = release["assets"][0]
    assert ("Windows-x64.exe" if windows else "Linux-x86_64.run") in asset["name"]
    assert releases.parts("0.10.0") > releases.parts("0.9.9")
    for value in ("", "01.1.1", "1.0", "1.0.0-beta", "1.2.3/../1", "v1.2.3", False, "1.2.3\n"):
        reject(releases.parts, value)
    for change in (
        {"draft": True}, {"prerelease": True}, {"tag_name": "dev"}, {"body": [1]},
        {"assets": [asset, asset]}, {"assets": {}}, {"tag_name": "v9.10.2+nightly"},
    ):
        reject(releases.parse, {**release, **change})
    for key, value in (
        ("browser_download_url", "https://example.net/other"), ("digest", None),
        ("digest", "sha256:123"), ("state", "open"), ("size", -1), ("size", True),
        ("size", releases.MAX_INSTALLER + 1),
    ):
        reject(releases.parse, {**release, "assets": [{**asset, key: value}]})
    assert not releases.parse({**release, "assets": []}).sha256
    for url in ("http://github.com/download", "https://github.com.invalid/",
                "https://user@github.com/", "file:///tmp/other"):
        reject(releases._Redirects().redirect_request, None, None, 302, "", None, url)
    with patch.object(releases, "_open", return_value=io.BytesIO(json.dumps(release).encode())) as opened:
        info = releases.latest()
        assert opened.call_args.args[0] == releases.LATEST
        assert info.newer and info.size == len(data) and info.url == asset["browser_download_url"]
    with patch.object(releases, "_open", return_value=io.BytesIO(b"x" * (releases.MAX_JSON + 1))):
        reject(releases.latest)
    with patch.object(releases, "_open") as session:
        for version in (releases.VERSION, "0.0.0"):
            reject(releases.download, releases.parse(metadata(version, data)), root)
        reject(releases.download, releases.parse({**release, "assets": []}), root)
        session.assert_not_called()
    for payload in (data[:-1], data + b"x", b"x" * len(data)):
        with patch.object(releases, "_open", return_value=io.BytesIO(payload)):
            reject(releases.download, info, root)
            assert not list(root.iterdir())
    with patch.object(releases, "_open", return_value=io.BytesIO(data)):
        reject(releases.download, info, root, lambda count: None, lambda: True)
        assert not list(root.iterdir())
    counts = []
    with patch.object(releases, "_open", return_value=io.BytesIO(data)):
        path = releases.download(info, root, counts.append)
    program, arguments = releases.command(info, path)
    assert counts[-1] == len(data) and path.read_bytes() == data
    if windows:
        assert program == str(path) and arguments == ["/UPDATE"]
    else:
        assert program == "/usr/bin/python3" and arguments == ["-I", "-B", str(path), "--update"]
    path.write_bytes(b"x" * len(data))
    reject(releases.command, info, path)
    path.unlink()
    path.parent.rmdir()


def exclusive(root):
    with releases.desktop_lock(root, installing=True, timeout=0):
        pass


def desktop(root):
    with releases.desktop_lock(root):
        pass


def rollback(root):
    old = root / "env"
    stage = root / "staging"
    old.mkdir()
    (old / "marker").write_text("previous")
    (stage / "env").mkdir(parents=True)
    (stage / "env/marker").write_text("replacement")
    (stage / "song-libs").mkdir()

    def fail():
        assert (old / "marker").read_text() == "replacement"
        raise RuntimeError("Simulated post-install check failure")

    reject(worker_setup._publish, root, stage, ["env", "song-libs"], fail)
    assert (old / "marker").read_text() == "previous"
    assert (stage / "env/marker").read_text() == "replacement"
    assert not (root / "song-libs").exists()


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / "installation with spaces"
    for windows in (True, False):
        with patch.object(host, "WINDOWS", windows):
            check_platform(root, windows)
    with releases.desktop_lock(root), releases.desktop_lock(root):
        reject(exclusive, root)
    with releases.desktop_lock(root, installing=True):
        reject(desktop, root)
    exclusive(root)
    assert releases.installed_version(root) < releases.parts(releases.VERSION)
    rollback(root)
    complete = model_store.plan(["complete"])
    assert set(complete) == set(model_store.CATALOG) and len(complete) == len(model_store.CATALOG)

print("Release metadata, both installers, SHA-256, cancellation, desktop locks and runtime rollback passed")
