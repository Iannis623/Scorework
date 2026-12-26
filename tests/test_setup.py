"""Fresh setup, model verification, cancellation, private folders and updates."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Scorework"))
import model_store as store
import requirements_check as check
import worker_setup as worker


@contextmanager
def raises(error):
    try:
        yield
    except error:
        return
    raise AssertionError(f"Expected {error}")


def cli(home, *args, status=0):
    env = dict(os.environ, HOME=str(home), XDG_CACHE_HOME=str(home / ".cache"))
    p = subprocess.run(
        [ROOT / "install", *args], env=env, text=True, check=False, capture_output=True, timeout=30
    )
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    assert "Traceback" not in p.stderr
    return p.stdout


def test_catalog():
    with (
        patch.object(check.platform, "libc_ver", return_value=("glibc", "2.37")),
        patch.object(check.ctypes, "CDLL", side_effect=OSError),
    ):
        assert set(check.song_issues()) == {"glibc", "libstdc++"}
    with (
        patch.object(check.platform, "libc_ver", return_value=("glibc", "2.38")),
        patch.object(check.ctypes, "CDLL"),
    ):
        assert not check.song_issues()
    known = set()
    for key in store.plan(store.CATALOG):
        spec = store.CATALOG[key]
        assert spec["terms"].startswith("https://")
        assert set(spec["requires"]) <= known
        assert store.plan([key, key]).count(key) == 1
        for source in spec["sources"]:
            assert source["url"].startswith("https://")
            assert re.fullmatch("[a-f0-9]{64}", source["sha256"])
            assert source["bytes"] > 0
            assert len(set(source) & {"tar", "zip", "file", "deb"}) == 1
        for path, (size, sha) in spec["files"].items():
            assert re.fullmatch("[0-9a-f]{64}", sha) and size >= 0
            assert sum(Path(path).is_relative_to(target) for target in store.roots(key)) == 1
            for other in known:
                assert not any(Path(path).is_relative_to(p) for p in store.roots(other))
        if "installer" in spec:
            assert (ROOT / spec["installer"]).is_file()
        known.add(key)
    assert "rvc" in store.plan(["rvc"]) and "nishiren" not in store.plan(["rvc"])
    with raises(ValueError):
        store.plan(["../untrusted"])
    with patch.dict(store.CATALOG, {"cycle": {"requires": ["cycle"]}}), raises(ValueError):
        store.plan(["cycle"])
    for name in ("test", "worker", "song", "soul"):
        lock = (worker.LOCKS / (name + ".txt")).read_text().splitlines()
        assert all(re.search(r" --hash=sha256:[0-9a-f]{64}$", l) for l in lock)
        if name == "test":
            assert not any(
                l.startswith(("transkun", "demucs", "duet-score", "basic-pitch", "openai-whisper"))
                for l in lock
            )


def test_cli(base):
    home = base / "Fresh Home"
    home.mkdir()
    cli(home, "--models", "unknown", status=1)
    cli(home, "--models", "studio,piano", "--dry-run")
    assert not (home / ".local").exists()
    data = json.loads(cli(home, "--doctor", "--json", status=1))
    assert data["worker"] and not any(m["state"] == "ready" for m in data["models"].values())
    assert "Setup needed" in check.summary(data)
    assert check.needs({"mode": "Piano", "reuse": "x"}, data) == []
    assert check.needs({"mode": "Stems"}, data) == ["stems"]
    assert "stems" in check.needs({"mode": "Resing", "prepare_tracks": True, "singer": "rvc_lite"}, data)
    assert "stems" not in check.needs({"mode": "Resing", "singer": "studio"}, data)
    assert {"stems", "studio"} <= set(check.needs({"mode": "PrepareVocals"}, data))
    assert {"lyrics", "studio"} <= set(check.needs(
        dict(mode="Generate", lyrics=True, full_stereo=True, for_vocals=True), data))
    stereo = {"mode": "Song", "full_stereo": True, "lyrics": True}
    assert check.needs(stereo, data) == ["stems", "band"]
    assert {"song", "rvc", "lyrics"} <= set(check.recommended(stereo, data))
    assert check.recommended({"mode": "Song", "stem": "vocals"}, data) == []
    assert check.recommended({"mode": "Song", "song_timing": True}, data) == ["stems"]
    assert {"turbo", "reader"} <= set(check.recommended(dict(stereo, double_check=True), data))
    assert not {"turbo", "reader"} & set(check.recommended(dict(stereo, double_check=False), data))
    edit = dict(mode="LyricEdit", singer="word_studio", cuts=[{"guide": "notes"}])
    assert "guide" not in check.needs(edit, data)
    assert "guide" not in check.needs(dict(edit, cuts=[dict(guide="hold")]), data)
    edit.update(match_tone=True, check_words=True, cuts=[{"guide": "phrase"}])
    assert {"tone", "guide", "turbo", "studio"} <= set(check.needs(edit, data))
    assert check.recommended({"mode": "Instrument", "companion": True}, data) == [
        "playback",
        "song",
    ]
    render = {"mode": "Generate", "lyrics": False}
    assert check.needs(render, data, has_stems=True) == ["band"]
    assert check.needs(render, data) == ["stems", "band"]
    assert "nishiren" in check.needs({"mode": "LyricEdit", "singer": "clear"}, data)
    assert "studio" in check.needs({"mode": "LyricEdit", "singer": "word_studio"}, data)
    assert "nishiren" not in check.needs({"mode": "Resing", "singer": "rvc_full"}, data)
    assert "song" in check.needs({"mode": "Song"}, data)
    assert not check.needs({"mode": "Instrument"}, data)
    assert not (home / ".local").exists()
    cli(home, "--offline", status=1)
    assert not (home / ".local/bin/scorework").exists()
    cli(home, "--app-only")
    root = home / ".local/share/scorework"
    application = root / "app"
    launcher = home / ".local/bin/scorework"
    assert launcher.samefile(application / "scorework") and os.access(launcher, os.X_OK)
    assert not (root / "models").exists()
    entry = (home / ".local/share/applications/scorework.desktop").read_text()
    assert f'Exec="{launcher}" %F' in entry
    assert (application / "setup/vocal-tools/install_vocal_tools.py").is_file()
    assert (application / "setup/phrase-voice/LICENSE-STABILITY").is_file()
    assert (application / "rvc_core/LICENSE").is_file()
    for path in ("LICENSE", "THIRD_PARTY.md", "docs/INSTALL.md"):
        assert (application / Path(path).name).read_bytes() == (ROOT / path).read_bytes()
    # Test the installed, standalone model command from a fresh home.
    manager = home / ".local/bin/scorework-models"
    assert manager.samefile(application / "setup_cli.py") and os.access(manager, os.X_OK)
    listing = subprocess.check_output(
        [manager, "--list", "--json"], env=dict(os.environ, HOME=str(home)), cwd=home
    )
    assert set(json.loads(listing)["models"]) == set(store.CATALOG)
    cli(home, "--app-only")
    assert not (root / "backups").exists()
    (application / "engine.py").write_text("# local edit")
    cli(home, "--app-only")
    assert next((root / "backups").glob("*/app/engine.py")).read_text() == "# local edit"
    assert (application / "engine.py").read_bytes() == (ROOT / "Scorework/engine.py").read_bytes()
    with worker.lock(root), raises(RuntimeError), worker.lock(root):
        pass
    other = base / "custom"
    (other / ".local/bin").mkdir(parents=True)
    custom = other / ".local/bin/scorework"
    custom.write_text("custom command")
    cli(other, "--app-only", status=1)
    assert custom.read_text() == "custom command"
    assert not (other / ".local/share/scorework/app").exists()


def test_pack(base):
    data = b"synthetic test data"
    sha = hashlib.sha256(data).hexdigest()
    filename = "performance/Test/voice.bin"
    cache = base / "cache"
    cache.mkdir()
    (cache / sha).write_bytes(data)
    fake = {
        "files": {filename: [len(data), sha]},
        "title": "Test",
        "requires": [],
        "sources": [
            {
                "url": "https://example.invalid/stub",
                "file": filename,
                "bytes": len(data),
                "sha256": sha,
            }
        ],
    }
    root = base / "managed"
    with patch.dict(store.CATALOG, {"test": fake}), patch.object(worker, "download") as fetch:
        store.install(root, "test", offline=True, cache=cache)
        store.install(root, "test", offline=True, cache=cache)
        assert not fetch.called
        assert store.inspect_pack(root, "test", hashes=True)["state"] == "ready"
        original = root / "models" / filename
        original.write_bytes(b"X" * len(data))
        result = store.inspect_pack(root, "test", hashes=True)
        assert result["state"] == "incomplete"
        before = store.fingerprint(root, "test")
        store.remember_verification(root, "test", result["issues"], persist=True)
        assert not store.ready(root, "test")
        # A fresh worker must also decline this same-size damaged model.
        store._bad_files.clear()
        assert store.inspect_pack(root, "test")["state"] == "incomplete"
        assert store.fingerprint(root, "test") != before
        with patch.dict(store.CATALOG, {"feature": dict(fake, requires=["test"], files={})}):
            assert not store.ready(root, "feature")
            old = store.fingerprint(root, "feature")
            original.write_bytes(data)
            assert store.ready(root, "feature")
            assert store.fingerprint(root, "feature") != old
        store.remember_verification(root, "test", [], persist=True)
        assert not store._failures(root, "test")
        with patch.dict(store.EXTRA, {"test": ["runtime/adapter.py"]}):
            assert not store.ready(root, "test")
            runtime = root / "models/runtime/adapter.py"
            runtime.parent.mkdir()
            runtime.write_text("# local runtime")
            assert store.ready(root, "test")
        assert store.inspect_pack(root, "test")["state"] == "ready"
        original.write_bytes(b"x")
        with raises(FileExistsError):
            store.install(root, "test", offline=True, cache=cache)
        assert original.read_bytes() == b"x"
        archive = store.retire(root, "test")
        assert (archive / filename).read_bytes() == b"x"
        assert not original.exists()
        with raises(ValueError):
            store.restore(root, "test")
        assert not original.exists() and (archive / filename).exists()
        (archive / filename).write_bytes(data)
        store.restore(root, "test")
        assert not fetch.called and original.read_bytes() == data
        assert store.saved_pack(root, "test") is None
        archive = store.retire(root, "test")
        original.parent.mkdir(exist_ok=True, parents=True)
        original.write_bytes(b"custom file")
        with raises(FileExistsError):
            store.restore(root, "test")
        assert original.read_bytes() == b"custom file" and (archive / filename).read_bytes() == data
        original.parent.rename(base / "custom-copy")
        (cache / sha).write_bytes(b"bad")
        with raises(ValueError):
            store.install(root, "test", offline=True, cache=cache)
        assert not original.exists() and not list((root / "models").glob(".incoming-*"))
        with raises(RuntimeError):
            store.install(root, "test", offline=True)
        with raises(RuntimeError):
            store.retire(root, "test")
        with (
            patch.object(worker, "download", side_effect=KeyboardInterrupt),
            raises(KeyboardInterrupt),
        ):
            store.install(root, "test")
        assert not original.exists() and not list((root / "models").glob(".incoming-*"))
    with raises(ValueError):
        store.safe(base, "../escape")
    with raises(ValueError):
        store.safe(base, "/untrusted")
    (base / "link").symlink_to(base)
    with raises(ValueError):
        store.safe(base, "link/example")


def test_rollback(base):
    root = base / "worker"
    stage = root / ".staged"
    (stage / "env").mkdir(parents=True)
    (stage / "env/new").touch()
    for folder in ("env", "song-libs"):
        (root / folder).mkdir()
        (root / folder / "old").touch()
    # The second folder is missing from the stage after the first was published.
    with raises(FileNotFoundError):
        worker._publish(root, stage, ["env", "song-libs"])
    assert (root / "env/old").exists() and (root / "song-libs/old").exists()
    assert (stage / "env/new").exists() and not (root / "env/new").exists()


def test_unpack(base):
    spec = {"files": {"file.txt": [3, ""]}}
    for kind in ("tar", "zip"):
        stage = base / kind
        stage.mkdir()
        file = stage / "input"
        if kind == "zip":
            with zipfile.ZipFile(file, "w") as z:
                z.writestr("safe", "abc")
                z.writestr("../escaped", "bad")
        else:
            with tarfile.open(file, "w") as t:
                f = tarfile.TarInfo("safe")
                f.size = 3
                t.addfile(f, io.BytesIO(b"abc"))
                link = tarfile.TarInfo("../escaped")
                link.type = tarfile.SYMTYPE
                link.linkname = "/etc/passwd"
                t.addfile(link)
        store.unpack(file, {kind: {"safe": "file.txt"}}, spec, stage)
        assert (stage / "file.txt").read_text() == "abc"
        assert not (base / "escaped").exists()
        with raises(ValueError):
            store.unpack(file, {kind: {"safe": "../escaped"}}, spec, stage)
    source, dest = base / "a", base / "b"
    source.mkdir()
    dest.mkdir()
    (source / "first").write_text("ok")
    (dest / "second").write_text("other")
    with raises(FileExistsError):
        store._place(source, dest, ["first", "second"])
    assert (source / "first").read_text() == "ok" and (dest / "second").read_text() == "other"


if __name__ == "__main__":
    test_catalog()
    with tempfile.TemporaryDirectory() as tmp:
        for case in (test_cli, test_pack, test_unpack, test_rollback):
            case(Path(tmp))
    print(
        "Clean and offline setup, updates, inventory, archive checks, recovery and cancellation passed"
    )
