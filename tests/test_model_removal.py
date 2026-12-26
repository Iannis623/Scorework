"""Use tiny, disposable packs to test offline model removal and reinstallation."""

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
import model_removal as removal
import model_store as store
import setup_cli


class ModelRemoval(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.root = self.base / "Scorework"
        self.bank = self.root / "models"
        self.receipt = self.root / "receipts/mini.json"
        self.cache = self.base / "offline"
        self.cache.mkdir()
        self.a, self.b = "performance/RVC/a.bin", "performance/RVC/b.bin"
        spec = {"files": {}, "sources": [], "title": "Small pack", "requires": []}
        for name in (self.a, self.b):
            data = name.encode("ascii")
            sha = hashlib.sha256(data).hexdigest()
            (self.cache / sha).write_bytes(data)
            spec["files"][name] = [len(data), sha]
            spec["sources"].append(dict(url="https://invalid.example/a", file=name,
                                        bytes=len(data), sha256=sha))
        for p in (patch.dict(store.CATALOG, mini=spec), patch.object(setup_cli, "ROOT", self.root),
                  patch.object(store.worker, "download", side_effect=AssertionError("network"))):
            p.start()
            self.addCleanup(p.stop)
        self.install()

    def install(self):
        store.install(self.root, "mini", offline=True, cache=self.cache, log=lambda _: None)

    def remove(self, **kw):
        removal.remove(self.root, "mini", log=lambda _: None, **kw)

    def test_isolation_and_reinstall(self):
        others = [self.bank / "performance/RVC/rmvpe.onnx", self.bank / "performance/RVC/mine.txt",
                  self.root / "env/python.exe", self.root / "Music/Session.json"]
        for p in others:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"keep")
        plan = removal.preview(self.root, "mini")
        self.assertEqual(plan.size, len(self.a) + len(self.b))
        self.remove(expected=plan.token)
        self.assertEqual(store.inspect_pack(self.root, "mini")["state"], "missing")
        self.assertFalse(self.receipt.exists())
        self.assertTrue(all(f.read_bytes() == b"keep" for f in others))
        self.assertFalse(list((self.root / "retired").iterdir()))
        self.install()
        self.assertEqual(store.inspect_pack(self.root, "mini", hashes=True)["state"], "ready")

    def test_confirm_cli_and_protect_dependents(self):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
            for args in (["--remove", "mini"], ["--remove", "mini", "--yes", "--dry-run"],
                         ["--yes"], ["--yes", "--remove", "mini", "--models", "piano"],
                         ["--remove", "complete", "--yes"]):
                with self.assertRaises(SystemExit):
                    setup_cli.parse(args, True)
            setup_cli.run(setup_cli.parse(["--remove", "mini", "--dry-run"], True), True)
            self.assertIn("Small pack", out.getvalue())
            self.assertTrue(self.receipt.is_file())
            dependent = dict(title="Other", requires=["mini"], files={"other/f": [4, ""]})
            path = self.bank / "other/f"
            path.parent.mkdir()
            path.write_bytes(b"also")
            with patch.dict(store.CATALOG, other=dependent):
                with self.assertRaisesRegex(RuntimeError, "Other"):
                    self.remove()
            self.assertTrue((self.bank / self.a).exists())
            setup_cli.run(setup_cli.parse(["--remove", "mini", "--yes"], True), True)
            self.assertFalse((self.bank / self.a).exists())
            self.assertEqual(path.read_bytes(), b"also")

    def test_saved_copy_is_independent(self):
        first = store.retire(self.root, "mini")
        (first / "my notes").write_bytes(b"keep")
        self.install()
        self.remove(saved=True)
        self.assertIsNone(store.saved_pack(self.root, "mini"))
        self.assertFalse((first / self.a).exists())
        self.assertEqual((first / "my notes").read_bytes(), b"keep")
        self.assertTrue((self.bank / self.a).exists())
        second = store.retire(self.root, "mini")
        self.install()
        self.remove()
        self.assertEqual(store.saved_pack(self.root, "mini"), second)
        store.restore(self.root, "mini")
        self.assertTrue((self.bank / self.b).exists())

    def test_release_respects_removal_but_repairs_missing_managed_pack(self):
        first_install = self.base / "new"
        self.assertTrue(setup_cli.include_playback(first_install))
        application = self.root / "app/scorework"
        application.parent.mkdir()
        application.touch()
        files = store.CATALOG["playback"]["files"]
        for name in files:
            (self.bank / name).write_bytes(b"small")
        receipt = self.root / "receipts/playback.json"
        receipt.write_text(json.dumps({"pack": "playback", "paths": store.roots("playback")}))
        self.assertTrue(setup_cli.include_playback(self.root))
        removal.remove(self.root, "playback", log=lambda _: None)
        self.assertFalse(setup_cli.include_playback(self.root))
        receipt.write_text(json.dumps({"pack": "playback", "paths": store.roots("playback")}))
        self.assertTrue(setup_cli.include_playback(self.root))

    def test_replaced_after_preview(self):
        plan = removal.preview(self.root, "mini")
        (self.bank / self.b).write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError, "changed"):
            self.remove(expected=plan.token)
        self.assertEqual((self.bank / self.b).read_bytes(), b"changed")
        saved = store.retire(self.root, "mini")
        plan = removal.preview(self.root, "mini", saved=True)
        moved = saved.rename(saved.with_name("mini-other"))
        with self.assertRaisesRegex(RuntimeError, "changed"):
            self.remove(saved=True, expected=plan.token)
        self.assertTrue((moved / self.a).exists())

    def test_stale_preview_and_unmanaged_pack(self):
        plan = removal.preview(self.root, "mini")
        self.receipt.unlink()
        with self.assertRaisesRegex(RuntimeError, "changed"):
            self.remove(expected=plan.token)
        b = self.bank / self.b
        b.write_bytes(b"?" * len(self.b))
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            self.remove()
        self.assertEqual((self.bank / self.a).read_text(), self.a)
        b.unlink()
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            self.remove()
        b.write_bytes(self.b.encode("ascii"))
        self.remove()
        self.assertFalse(b.exists())
        self.install()
        b.unlink()  # A managed, interrupted installation can also be cleaned up.
        self.remove()
        self.assertFalse(self.receipt.exists())

    def test_bad_receipt_and_external_installation(self):
        outside = self.base / "sheetsage2/models/sheetsage2-orig.gguf"
        outside.parent.mkdir(parents=True)
        outside.write_bytes(b"standalone")
        with self.assertRaisesRegex(RuntimeError, "standalone"):
            removal.remove(self.root, "song")
        self.receipt.write_text(json.dumps({"pack": "mini", "paths": ["../sheetsage2"]}))
        with self.assertRaises(ValueError):
            self.remove()
        self.assertEqual(outside.read_bytes(), b"standalone")
        self.assertTrue((self.bank / self.a).exists())

    @unittest.skipIf(os.name == "nt", "Symlinks require special privileges on Windows")
    def test_links_and_non_files_are_never_removed(self):
        target = self.base / "unrelated"
        target.write_bytes(b"valuable")
        other = self.bank / self.b
        other.unlink()
        other.symlink_to(target)
        with self.assertRaises(ValueError):
            self.remove()
        other.unlink()
        other.mkdir()
        with self.assertRaises(ValueError):
            self.remove()
        self.assertEqual(target.read_bytes(), b"valuable")
        self.assertTrue((self.bank / self.a).exists())
        other.rmdir()
        other.write_bytes(b"data")
        location = self.base / "held"
        self.bank.rename(location)
        self.bank.symlink_to(location, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.remove()
        self.assertTrue((location / self.b).exists())

    def test_move_failure_rolls_back(self):
        original = Path.rename
        for failure in (self.bank / self.b, self.receipt):
            def refuse(path, dest):
                if path == failure:
                    raise PermissionError("locked")
                return original(path, dest)

            with patch.object(Path, "rename", refuse), self.assertRaises(PermissionError):
                self.remove()
            self.assertTrue(self.receipt.is_file())
            self.assertEqual(store.inspect_pack(self.root, "mini", hashes=True)["state"], "ready")
            self.assertFalse(list((self.root / "retired").iterdir()))

    def test_missing_last_file_does_not_strand_a_pack(self):
        self.remove()
        spec = store.CATALOG["mini"]
        path = "mini/block/weights.bin"
        spec.update(files={path: spec["files"][self.a]},
                    sources=[dict(spec["sources"][0], file=path)])
        self.install()
        (self.bank / path).unlink()
        self.assertEqual(store.inspect_pack(self.root, "mini")["state"], "incomplete")
        self.remove()
        self.assertFalse((self.bank / "mini").exists())
        self.install()
        self.assertEqual(store.inspect_pack(self.root, "mini", hashes=True)["state"], "ready")

    def test_only_unchanged_private_libraries_are_deleted(self):
        self.remove()
        spec = store.CATALOG["mini"]
        folder = "performance/Local"
        path = folder + "/voice.bin"
        spec.update(directory=folder, installer="unused", files={path: spec["files"][self.a]},
                    sources=[dict(spec["sources"][0], file=path)])

        def provider(root, key, stage, offline, cache):
            lib = stage / folder / "packages"
            lib.mkdir(parents=True)
            (lib / "helper.py").write_bytes(b"installed")

        with patch.dict(store.EXTRA, mini=[]), patch.object(store, "_provider", provider):
            self.install()
            saved = store.retire(self.root, "mini")
            helper = saved / folder / "packages/helper.py"
            helper.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "libraries"):
                store.restore(self.root, "mini")
            helper.write_bytes(b"installed")
            store.restore(self.root, "mini")
            self.remove()
            self.assertFalse(any((self.root / "retired").iterdir()))
            self.assertFalse((self.bank / folder).exists())
            self.install()
            (self.bank / folder / "packages/helper.py").write_bytes(b"custom")
            self.remove()
            kept = list((self.root / "retired").rglob("helper.py"))
            self.assertEqual([p.read_bytes() for p in kept], [b"custom"])
            self.install()
            self.assertEqual(kept[0].read_bytes(), b"custom")


if __name__ == "__main__":
    unittest.main()
