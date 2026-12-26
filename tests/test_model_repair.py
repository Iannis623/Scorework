"""Offline repair with tiny data, no network and no live model files."""

from contextlib import contextmanager
import errno
import hashlib
import io
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "Scorework"))
import model_store as store
import worker_setup
import setup_cli


@contextmanager
def fails(*exceptions):
    try:
        yield
    except exceptions:
        return
    raise AssertionError("This operation should have failed")


def test_repair(base):
    local, cache = base / "app", base / "cache"
    cache.mkdir()
    contents = {
        "performance/Example/weights.bin": b"small model",
        "performance/Example/config.json": b"metadata",
    }
    files = {name: [len(data), hashlib.sha256(data).hexdigest()] for name, data in contents.items()}
    for name, data in contents.items():
        (cache / files[name][1]).write_bytes(data)
    fake = dict(files=files, title="Example", requires=[], sources=[
        dict(file=name, url="https://example.invalid/data", bytes=n, sha256=sha)
        for name, (n, sha) in files.items()
    ])
    more = dict(title="Consumer", requires=["test"], sources=[], files={})
    with patch.dict(store.CATALOG, {"test": fake, "dependent": more}), \
            patch.object(worker_setup, "download", side_effect=AssertionError), \
            patch.object(setup_cli, "ROOT", local):
        def repair():
            return store.repair(local, "test", offline=True, cache=cache)

        with fails(RuntimeError):
            repair()
        store.install(local, "test", offline=True, cache=cache)
        assert not repair() and store.ready(local, "dependent")
        model, config = (local / "models" / path for path in contents)
        note = model.parent / "notes.txt"
        note.write_text("custom")
        original = model.read_bytes()
        damaged = b"x" * len(original)
        model.write_bytes(damaged)
        result = store.inspect_pack(local, "test", hashes=True)
        store.remember_verification(local, "test", result["issues"], persist=True)
        assert not store.ready(local, "dependent")
        # A newer catalog can legitimately expect a different same-size digest.
        with patch.dict(files, {next(iter(files)): (len(damaged), hashlib.sha256(damaged).hexdigest())}):
            assert store.ready(local, "dependent")
        verify = setup_cli.parse(["--verify", "test"], False)
        with worker_setup.lock(local), fails(RuntimeError):
            setup_cli.run(verify, False)
        with patch.object(worker_setup, "lock", side_effect=OSError(errno.EROFS, "read-only")), \
                patch.object(store, "remember_verification") as checked:
            assert setup_cli.run(verify, False) == 1
            assert checked.call_args.kwargs == {"persist": False}
        with patch.object(worker_setup, "lock", side_effect=OSError(errno.EIO, "disk error")), \
                fails(OSError):
            setup_cli.run(verify, False)
        cached = cache / files[next(iter(files))][1]
        cached.write_bytes(b"bad")
        with fails(ValueError):
            repair()
        assert model.read_bytes() == damaged and not (local / "repair-backups").exists()
        cached.write_bytes(original)
        # A healthy sibling must not be downloaded or rewritten.
        (cache / files["performance/Example/config.json"][1]).unlink()
        untouched = store._identity(config.stat())
        args = setup_cli.parse(
            ["--repair", "test", "--offline", "--cache", str(cache), "--wait-to-apply"], False
        )
        with patch.object(sys, "stdin", io.StringIO("")), fails(RuntimeError):
            setup_cli.run(args, False)
        assert model.read_bytes() == damaged and not (local / "repair-backups").exists()
        with patch.object(sys, "stdin", io.StringIO("apply\n")):
            assert setup_cli.run(args, False) == 0
        assert model.read_bytes() == original and store._identity(config.stat()) == untouched
        backup, = (local / "repair-backups").glob("test-*/models/performance/Example/weights.bin")
        assert backup.read_bytes() == damaged and note.read_text() == "custom"
        assert not store._failures(local, "test") and store.ready(local, "dependent")
        model.unlink()
        assert repair() is None and model.read_bytes() == original
        # A failure during activation rolls back even if another pack needs it.
        real_place = store._place

        def fail_activation(source, destination, names):
            if destination == local and ".incoming-" in str(source):
                raise OSError("file busy")
            real_place(source, destination, names)

        model.write_bytes(damaged)
        with patch.object(store, "_place", side_effect=fail_activation), fails(OSError):
            repair()
        assert model.read_bytes() == damaged and not store.ready(local, "dependent")
        store._bad_files.clear()
        assert not store.ready(local, "dependent")
        # A locked second file must not lose verification of a first file
        # that was moved to the backup and then rolled back.
        metadata = config.read_bytes()
        broken_config = b"!" * len(metadata)
        config.write_bytes(broken_config)
        (cache / files["performance/Example/config.json"][1]).write_bytes(metadata)
        real_rename = Path.rename

        def busy_weight(src, dest):
            if src == model:
                raise PermissionError("locked")
            return real_rename(src, dest)

        with patch.object(Path, "rename", busy_weight), fails(PermissionError):
            repair()
        assert config.read_bytes() == broken_config and model.read_bytes() == damaged
        store._bad_files.clear()
        assert len(store.inspect_pack(local, "test")["issues"]) == 2
        config.write_bytes(metadata)
        model.write_bytes(b"broken")
        receipt = local / "receipts/test.json"
        receipt.unlink()
        backup = repair()
        assert (backup / "models/performance/Example/weights.bin").read_bytes() == b"broken"
        assert not receipt.exists() and store.ready(local, "test")
        assert note.read_text() == "custom"
        # Refuse to follow redirected destinations or alter files changed mid-download.
        model.unlink()
        try:
            model.symlink_to(note)
        except OSError:
            pass
        else:
            with fails(ValueError):
                repair()
            assert note.read_text() == "custom"
            model.unlink()
        stage = store._stage

        def changed(*args, **kwargs):
            stage(*args, **kwargs)
            model.write_bytes(b"new local version")

        with patch.object(store, "_stage", side_effect=changed), fails(RuntimeError):
            repair()
        assert model.read_bytes() == b"new local version"
        assert not list((local / "models").glob(".incoming-*"))
        with patch.object(store, "location", return_value=base / "external"), fails(RuntimeError):
            repair()


def test_libraries(local):
    folder = "performance/Runner"
    model = folder + "/voice.bin"
    entry = folder + "/packages/test/__init__.py"
    aux = folder + "/packages/test/support.py"
    value = b"example"
    fake = dict(files={model: (len(value), hashlib.sha256(value).hexdigest())},
                title="Runner", requires=[], installer="example", directory=folder, sources=[])
    bad_stage = False

    def provider(root, key, stage, offline, cache):
        assert offline
        (stage / entry).parent.mkdir(parents=True)
        (stage / model).write_bytes(value)
        (stage / entry).write_bytes(b"" if bad_stage else b"import helper")
        (stage / aux).write_bytes(b"# current")

    with patch.dict(store.CATALOG, {"test": fake}), patch.dict(store.EXTRA, {"test": [entry]}), \
            patch.object(store, "_provider", side_effect=provider):
        store.install(local, "test", offline=True)
        base = local / "models"
        receipt = local / "receipts/test.json"
        previous = receipt.read_bytes()
        stamp = store._identity((base / model).stat())
        (base / entry).write_bytes(b"")
        (base / aux).write_bytes(b"# local")
        assert not store.ready(local, "test")
        bad_stage = True
        with fails(ValueError):
            store.repair(local, "test", offline=True)
        assert (base / aux).read_bytes() == b"# local" and receipt.read_bytes() == previous
        bad_stage = False
        backup = store.repair(local, "test", offline=True)
        assert store.ready(local, "test") and store._identity((base / model).stat()) == stamp
        assert (base / aux).read_bytes() == b"# current"
        assert (backup / "models" / aux).read_bytes() == b"# local"
        assert (backup / "receipts/test.json").read_bytes() == previous
        record = store.read_receipt(receipt, "test")
        assert record["libraries"] == store.library_stamp(base, store.library_files(base, "test"))
        generated = (base / aux).parent / "__pycache__/support.pyc"
        generated.parent.mkdir()
        generated.write_bytes(b"automatically created")
        assert not store.inspect_pack(local, "test", hashes=True)["issues"]
        signature = store.fingerprint(local, "test")
        (base / aux).write_bytes(b"# changed")
        problems = store.inspect_pack(local, "test", hashes=True)["issues"]
        assert problems == [store._RUNTIME]
        store.remember_verification(local, "test", problems, persist=True)
        store._bad_files.clear()
        with patch.object(store, "library_files", side_effect=AssertionError):
            assert not store.ready(local, "test")
            assert signature != store.fingerprint(local, "test")
        backup = store.repair(local, "test", offline=True)
        assert not store._failures(local, "test") and store.ready(local, "test")
        assert (backup / "models" / aux).read_bytes() == b"# changed"
        assert not store.inspect_pack(local, "test", hashes=True)["issues"]
        assert (base / aux).read_bytes() == b"# current"
        assert store._identity((base / model).stat()) == stamp

        # A Python import can leave bytecode. A healthy pack must still
        # restore without activating or deleting these extra local files.
        generated.parent.mkdir()
        generated.write_bytes(b"local bytecode")
        archive = store.retire(local, "test")
        saved = archive / generated.relative_to(base)
        (archive / aux).write_bytes(b"# changed")
        with fails(ValueError):
            store.restore(local, "test")
        assert saved.exists() and not receipt.exists()
        (archive / aux).write_bytes(b"# current")
        place = store._place

        def busy(src, dst, names):
            if dst == base:
                raise PermissionError("locked")
            place(src, dst, names)

        with patch.object(store, "_place", side_effect=busy), fails(PermissionError):
            store.restore(local, "test")
        assert saved.read_bytes() == b"local bytecode" and not receipt.exists()
        store.restore(local, "test")
        assert not generated.exists() and not store.inspect_pack(local, "test", hashes=True)["issues"]
        assert [p.read_bytes() for p in archive.rglob("*.pyc")] == [b"local bytecode"]
        assert store.saved_pack(local, "test") is None


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        test_repair(Path(work))
        test_libraries(Path(work) / "runtime")
    print("Verified repair, dependencies, backups, rollback, private paths and older installs passed")
