"""Offline inventory and explicit, verified downloads for local Scorework models."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath

import platform_support as host
import worker_setup as worker

HERE = Path(__file__).resolve().parent


def catalog(windows):
    packs = json.loads((HERE / "setup/catalog.json").read_text(encoding="utf-8"))
    if windows:
        native = json.loads((HERE / "setup/windows-models.json").read_text(encoding="utf-8"))
        song = packs["song"]
        weights = [s for s in song["sources"] if "file" in s]
        song["sources"] = native["song"]["sources"] + weights
        song["files"] = {
            **native["song"]["files"],
            **{s["file"]: song["files"][s["file"]] for s in weights},
        }
        for key in ("reader", "speech"):
            pack = packs[key]
            pack["files"][pack["directory"] + "/installed.json"] = native[key]
        speech = packs["speech"]
        speech["files"][
            speech["directory"] + "/packages/qwen_tts/core/tokenizer_25hz/vq/speech_vq.py"
        ] = native["speech_vq"]
    return packs


CATALOG = catalog(host.WINDOWS)
WORKFLOWS = {
    "song-lyrics": (
        "Song with lyrics",
        "Transcribe melody and chords, separate instruments and align English lyrics on a recording.",
        ("song", "lyrics"),
    ),
    "reconstruct": (
        "Stereo reconstruction",
        (
            "Transcribe a song and generate a stereo performance. Includes a CHiAKi guide for RVC. "
            "The original mix is used for spectral matching."
        ),
        ("song", "lyrics", "band", "rvc"),
    ),
    "edit-words": (
        "Edit sung words",
        (
            "Re-sing words in a saved generated performance, balance the voice and compare the result. "
            "Start with Stereo reconstruction if you only have a recording."
        ),
        ("studio", "tone", "review"),
    ),
    "complete": (
        "All models",
        "Install every available pack, including optional voices and listening checks. "
        "Some packs have noncommercial terms. Allow at least 30 GiB for a fresh full setup.",
        tuple(CATALOG),
    ),
}

EXTRA = {
    "studio": [
        "performance/SoulX/lib/" + name + "/__init__.py"
        for name in ("transformers", "omegaconf", "tokenizers", "accelerate", "huggingface_hub")
    ] + ["performance/SoulX/lib/transformers/models/wavlm/modeling_wavlm.py"],
    "guide": [
        "performance/YingMusic-Singer-Plus/packages/" + name + "/__init__.py"
        for name in ("x_transformers", "torchdiffeq", "einx", "loguru", "frozendict")
    ] + ["performance/YingMusic-Singer-Plus/packages/x_transformers/x_transformers.py"],
    "reader": [
        "performance/Qwen3-ASR-1.7B-hf/packages/transformers/__init__.py",
        "performance/Qwen3-ASR-1.7B-hf/packages/transformers/models/qwen3_asr/processing_qwen3_asr.py",
        "performance/Qwen3-ASR-1.7B-hf/packages/tokenizers/__init__.py",
    ],
    "speech": [
        "performance/Qwen3-TTS-12Hz-0.6B-Base/packages/" + n + "/__init__.py"
        for n in ("qwen_tts", "transformers", "tokenizers", "accelerate", "huggingface_hub")
    ],
}
EXECUTABLE = {host.executable(name) for name in ("audiocpp_cli", "abc2midi", "abcm2ps")}
# A cheap presence check must not immediately overrule an explicit SHA-256
# failure in the desktop. Remember only failures, and only for unchanged files.
_bad_files = {}
_MISMATCH = "Checksum mismatch for "
_RUNTIME = "Supporting libraries differ from the installed copy. Verify after restoring them or choose Repair."


def size_text(n):
    if n < 1024**2:
        return f"{n / 1024:.0f} KiB"
    if n < 1024**3:
        return f"{n / 1024**2:.1f} MiB"
    return f"{n / 1024**3:.2f} GiB"


def installed_size(key):
    return sum(size for size, _ in CATALOG[key]["files"].values())


def plan(keys):
    """Expand shared dependencies once, in prerequisite order."""
    order, visiting = [], set()

    def visit(name):
        if name in order:
            return
        if name not in CATALOG:
            raise ValueError(f"Unknown pack '{name}'. Use --list to see the choices.")
        if name in visiting:
            raise ValueError("Cycle in model dependencies.")
        visiting.add(name)
        for dep in CATALOG[name]["requires"]:
            visit(dep)
        visiting.remove(name)
        order.append(name)

    for key in keys:
        if key in WORKFLOWS:
            for dep in WORKFLOWS[key][2]:
                visit(dep)
        else:
            visit(key)
    return order


def safe(base, name):
    """Confine all writes to the selected root, without following nested links."""
    path = Path(name)
    if (
        path.anchor or not path.parts or ".." in path.parts or "\\" in str(name)
        or ":" in str(name)
        or any(p.endswith((".", " ")) or PureWindowsPath(p).is_reserved() for p in path.parts)
    ):
        raise ValueError(f"Unsafe destination {name!r}")
    dest = base
    for part in path.parts:
        dest = dest / part
        if dest.is_symlink() or (host.WINDOWS and dest.exists()
                and dest.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"Refusing to write through a link: {dest}")
    return dest


def song_home(root):
    """New installs keep the engine here. Read a standalone installation in place."""
    managed = root / "models/sheetsage2"
    existing = root.parent / "sheetsage2"
    if not managed.exists() and (existing / "models/sheetsage2-orig.gguf").is_file():
        return existing
    return managed


def location(root, key):
    if key == "song":
        return song_home(root).parent
    return root / "models"


def _identity(status):
    return (status.st_dev, status.st_ino, status.st_size, status.st_ctime_ns, status.st_mtime_ns)


def _failures(root, key):
    """A negative cache only. A missing entry never implies a verified file."""
    try:
        path = safe(root, f"checks/{key}.json")
        if path.is_file() and path.stat().st_size <= 65536:
            data = json.loads(path.read_bytes())
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _runtime_id(root, key):
    """Negative checks expire when the library directory or its receipt is replaced."""
    try:
        folder = safe(root / "models", library_folder(key)).stat()
        receipt = safe(root, f"receipts/{key}.json").stat()
        return (folder.st_dev, folder.st_ino, *_identity(receipt))
    except (OSError, ValueError):
        return None


def _runtime_failed(root, key, failures):
    name = library_folder(key)
    if not name or (name not in failures and root / "models" / name not in _bad_files):
        return False
    current = _runtime_id(root, key)
    return bool(current and (failures.get(name) == list(current)
                             or _bad_files.get(root / "models" / name) == current))


def remember_verification(root, key, issues, *, persist=False):
    """Pass explicit verification failures to the desktop and offline workers.

    Record only the affected catalog paths, expected digests and file identity.
    A replacement or catalog update invalidates an old failure automatically.
    """
    failed = {}
    for name, (_, sha) in CATALOG[key]["files"].items():
        file = location(root, key) / name
        _bad_files.pop(file, None)
        if _MISMATCH + name in issues:
            try:
                _bad_files[file] = (sha, *_identity(file.stat()))
                failed[name] = list(_bad_files[file])
            except OSError:
                pass
    folder = library_folder(key)
    if folder:
        path = root / "models" / folder
        _bad_files.pop(path, None)
        if _RUNTIME in issues and (current := _runtime_id(root, key)):
            _bad_files[path] = current
            failed[folder] = list(current)
    if persist and (failed or _failures(root, key)):
        try:
            record = safe(root, f"checks/{key}.json")
            record.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=record.parent) as tmp:
                path = Path(tmp) / "check"
                path.write_text(json.dumps(failed), encoding="utf-8")
                path.replace(record)
        except (OSError, ValueError):
            # A read-only installation can still be verified.
            pass


def check_files(base, key, *, hashes=False, failed=None, only=None):
    found, problems = 0, []
    for name, (size, sha) in CATALOG[key]["files"].items():
        if only is not None and name not in only:
            continue
        f = base / name
        try:
            if not f.is_file():
                problems.append(f"Missing {name}")
                continue
            found += 1
            status = f.stat()
            if status.st_size != size:
                problems.append(f"Unexpected size for {name}")
            elif f.name in EXECUTABLE and not os.access(f, os.X_OK):
                problems.append(f"Cannot execute {name}")
            elif (hashes and worker.digest(f) != sha) or (
                not hashes and (_bad_files.get(f) == (sha, *_identity(status))
                                or failed and failed.get(name) == [sha, *_identity(status)])
            ):
                problems.append(_MISMATCH + name)
        except OSError as exc:
            problems.append(f"Cannot read {name} ({exc.strerror})")
    for item in EXTRA.get(key, ()):
        if only is not None and item not in only:
            continue
        try:
            if not (base / item).is_file() or not (base / item).stat().st_size:
                problems.append("Missing " + item)
        except OSError:
            problems.append("Cannot read " + item)
    return found, problems


def inspect_pack(root, key, *, hashes=False):
    base = location(root, key)
    failed = {} if hashes else _failures(root, key)
    found, errors = check_files(base, key, hashes=hashes, failed=failed)
    managed = base == root / "models" and (root / "receipts" / (key + ".json")).is_file()
    if managed and library_folder(key):
        if hashes:
            try:
                record = read_receipt(safe(root, f"receipts/{key}.json"), key)
                if _runtime_extras(base, key, record) is None:
                    errors.append(_RUNTIME)
            except (OSError, ValueError, RecursionError) as exc:
                errors.append(f"Could not verify the supporting libraries ({exc})")
        elif _runtime_failed(root, key, failed):
            errors.append(_RUNTIME)
    # A leftover receipt can still own private libraries or prevent a restore.
    # Keep cleanup reachable even if the last weight file has gone missing.
    state = "ready" if not errors else ("incomplete" if found or managed else "missing")
    return {
        "state": state,
        "issues": errors,
        "size": installed_size(key),
        "external": base != root / "models",
        "managed": managed,
    }


def inventory(root, *, hashes=False):
    items = {}
    for key in plan(CATALOG):
        item = items[key] = inspect_pack(root, key, hashes=hashes)
        deps = [k for k in CATALOG[key]["requires"] if items[k]["state"] != "ready"]
        if item["state"] == "ready" and deps:
            item["state"] = "blocked"
            item["issues"] = ["Requires " + CATALOG[k]["title"] for k in deps]
    return items


def ready(root, key):
    """Check one feature's local files and prerequisites without loading a model."""
    return all(inspect_pack(root, name)["state"] == "ready" for name in plan([key]))


def fingerprint(root, *keys):
    """Stamp the weights, tokenizer, runtime and known failures for cached inference."""
    digest = hashlib.sha256()
    for key in plan(keys):
        base = location(root, key)
        failed = _failures(root, key)
        if _runtime_failed(root, key, failed):
            digest.update(b"runtime check failed")
        for name in (*CATALOG[key]["files"], *EXTRA.get(key, ())):
            file = base / name
            try:
                identity = _identity(file.stat())
            except OSError:
                identity = None
            expected = CATALOG[key]["files"].get(name)
            fault = bool(identity and expected and (
                _bad_files.get(file) == (expected[1], *identity)
                or failed.get(name) == [expected[1], *identity]
            ))
            digest.update(repr((name, expected, identity, fault)).encode("utf-8"))
    return digest.hexdigest()


def _copy_member(source, stage, target, info, length):
    output = safe(stage, target)
    if info["files"][target][0] != length:
        raise ValueError(f"Unexpected archive size for {target}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as out:
        shutil.copyfileobj(source, out, length=1024 * 1024)
    if output.name in EXECUTABLE:
        output.chmod(0o755)


def unpack(file, source, info, stage):
    """Extract only the regular files named in a trusted, checked-in manifest."""
    if "file" in source:
        target = safe(stage, source["file"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(target)
        file.rename(target)
        return
    if "zip" in source:
        with zipfile.ZipFile(file) as z:
            for name, target in source["zip"].items():
                entry = z.getinfo(name)
                mode = entry.external_attr >> 16
                if entry.is_dir() or stat.S_ISLNK(mode):
                    raise ValueError("Unexpected ZIP link or directory.")
                with z.open(entry) as src:
                    _copy_member(src, stage, target, info, entry.file_size)
        return

    def read_tar(tar, mapping):
        seen = set()
        for item in tar:
            name = item.name.removeprefix("./")
            if name in mapping:
                if not item.isfile() or name in seen:
                    raise ValueError("Unexpected archive member: " + name)
                seen.add(name)
                with tar.extractfile(item) as src:
                    _copy_member(src, stage, mapping[name], info, item.size)
        if seen != set(mapping):
            raise ValueError("Files are missing from the downloaded archive.")

    if "deb" in source:
        if host.WINDOWS:
            import windows_setup

            return windows_setup.read_soundbank(file, read_tar, source["deb"])
        # Read data.tar only. No package scripts, elevation or system changes.
        with subprocess.Popen(
            ["dpkg-deb", "--fsys-tarfile", file], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL
        ) as proc:
            try:
                with tarfile.open(fileobj=proc.stdout, mode="r|") as t:
                    read_tar(t, source["deb"])
                while proc.stdout.read(1024 * 1024):
                    pass
            finally:
                proc.stdout.close()
            if proc.wait():
                raise RuntimeError("Could not read the sound or notation package.")
    else:
        with tarfile.open(file, mode="r|*") as t:
            read_tar(t, source["tar"])


def roots(key):
    """Keep package folders intact and separate files in shared folders."""
    targets = set()
    for filename in CATALOG[key]["files"]:
        path = Path(filename)
        if path.parts[0] != "performance":
            targets.add(path.parts[0])
        elif path.parts[1] == "RVC":
            targets.add(filename)
        else:
            targets.add(Path(*path.parts[:2]).as_posix())
    return sorted(targets)


def library_folder(key):
    """Only these pack-private directories contain files outside the catalog."""
    if key == "studio":
        return "performance/SoulX/lib"
    if key in EXTRA and CATALOG[key].get("directory"):
        return CATALOG[key]["directory"] + "/packages"
    return None


def library_files(base, key):
    """Enumerate regular helper files only, never descend through a link or junction."""
    folder = library_folder(key)
    if not folder:
        return []
    start = safe(base, folder)
    if not start.exists():
        return []
    files, pending = [], [start]
    while pending:
        for path in pending.pop().iterdir():
            status = path.lstat()
            if stat.S_ISLNK(status.st_mode) or (
                host.WINDOWS and status.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise ValueError(f"Unexpected link in the model libraries: {path}")
            if stat.S_ISDIR(status.st_mode):
                pending.append(path)
            elif stat.S_ISREG(status.st_mode):
                if path.relative_to(base).as_posix() not in CATALOG[key]["files"]:
                    files.append(path)
            else:
                raise ValueError(f"Unexpected file in the model libraries: {path}")
    return sorted(files, key=lambda p: p.relative_to(base).as_posix())


def _library_entry(base, path):
    return path.relative_to(base).as_posix().encode("utf-8") + b"\0" + worker.digest(path).encode("ascii")


def library_stamp(base, files):
    """Bind the receipt to the exact bundled libraries, without trusting a deletion list."""
    digest = hashlib.sha256()
    for path in files:
        digest.update(_library_entry(base, path))
    return digest.hexdigest()


def _runtime_extras(base, key, record):
    """Return local bytecode on a verified install, or None for changed libraries.

    Compare both stamps in one disk pass. Old receipts may include bytecode
    supplied by a package. Only exclude later additions if every other file
    still matches the receipt. Never activate those extra files on restore.
    """
    if not record or "libraries" not in record:
        return []
    full, original, extras = hashlib.sha256(), hashlib.sha256(), []
    for path in library_files(base, key):
        entry = _library_entry(base, path)
        full.update(entry)
        if path.suffix == ".pyc" and path.parent.name == "__pycache__":
            extras.append(path.relative_to(base).as_posix())
        else:
            original.update(entry)
    if full.hexdigest() == record["libraries"]:
        return []
    return extras if original.hexdigest() == record["libraries"] else None


def read_receipt(path, key):
    """Validate both the original receipt and the optional library fingerprint."""
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Missing or unreadable model receipt.")
    data = json.loads(path.read_text(encoding="utf-8"))
    expected = {"pack": key, "paths": roots(key)}
    if isinstance(data, dict) and library_folder(key) and "libraries" in data:
        stamp = data["libraries"]
        if isinstance(stamp, str) and len(stamp) == 64 and all(c in "0123456789abcdef" for c in stamp):
            expected["libraries"] = stamp
    if data != expected:
        raise ValueError("The pack layout has changed. Check its folder manually.")
    return data


def dependents(key, items):
    return [
        k for k, pack in CATALOG.items()
        if key in pack["requires"] and items[k]["state"] != "missing"
    ]


def _place(source, dest, names):
    moved = []
    try:
        for name in names:
            src, target = safe(source, name), safe(dest, name)
            if target.exists():
                raise FileExistsError(f"Existing files left untouched: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            src.rename(target)
            moved.append((src, target))
    except BaseException:
        for src, target in reversed(moved):
            target.rename(src)
        raise


def _provider(root, key, stage, offline, cache):
    pack = CATALOG[key]
    tool = HERE / "setup" / pack["installer"]
    if not tool.is_file():
        tool = HERE.parent / pack["installer"]
    base = stage / "performance"
    base.mkdir(exist_ok=True, parents=True)
    args = [host.interpreter(root), "-I", "-B", "-X", "utf8", tool, "--target", base]
    if key == "speech":
        args += ["--speech-only"]
    if cache:
        args += ["--cache", cache]
    elif offline:
        raise RuntimeError("This pack needs the offline downloads folder. Pass --cache.")
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL)


def _targets(source):
    if "file" in source:
        return (source["file"],)
    kind = next(k for k in ("zip", "tar", "deb") if k in source)
    return source[kind].values()


def _stage(root, key, tmp, stage, *, offline, cache, log, only=None):
    """Fetch and verify before exposing any new files to the audio worker."""
    pack = CATALOG[key]
    if "installer" in pack:
        _provider(root, key, stage, offline, cache)
    for source in pack["sources"]:
        if only is not None and only.isdisjoint(_targets(source)):
            continue
        url, length, sha = source["url"], source["bytes"], source["sha256"]
        blob = Path(tmp) / "input"
        name = url.split("/")[-1]
        log(f"{name} · {size_text(length)}")
        local = cache / sha if cache else None
        if local and local.is_file():
            if local.stat().st_size != length or worker.digest(local) != sha:
                raise ValueError(f"Bad cached file for {name}")
            shutil.copyfile(local, blob)
        elif offline:
            raise RuntimeError(f"Offline source missing for {name}. Expected {sha} in --cache.")
        else:
            worker.download(
                url,
                blob,
                sha,
                length,
                progress=lambda n, name=name, length=length: log(
                    f"{name} · {min(100, 100 * n // length)}%"
                ),
            )
        unpack(blob, source, pack, stage)
        blob.unlink(missing_ok=True)
    if "libraries" in pack and (only is None or only.intersection(EXTRA.get(key, ()))):
        worker.packages(
            root,
            offline,
            host.interpreter(root),
            pack["libraries"],
            stage / "performance/SoulX/lib",
            cache=cache,
        )
    log("Checking files…")
    _, errors = check_files(stage, key, hashes=True, only=only)
    if errors:
        raise ValueError("; ".join(errors[:3]))


def install(root, key, *, offline=False, cache=None, log=print):
    """Stage an entire pack on the same filesystem. Never overwrite user files."""
    pack = CATALOG[key]
    current = inspect_pack(root, key)
    if current["state"] == "ready":
        log(f"{pack['title']} already present")
        return
    model_root = safe(root, "models")
    model_root.mkdir(exist_ok=True, parents=True)
    targets = roots(key)
    for name in targets:
        dest = safe(model_root, name)
        if dest.exists():
            raise FileExistsError(f"Check the existing files at {dest}. No files were replaced.")
    space = installed_size(key) + max((s["bytes"] for s in pack["sources"]), default=0)
    if shutil.disk_usage(model_root).free < space:
        raise OSError("Allow at least " + size_text(space) + " free for this pack.")
    log(f"Preparing {pack['title']}…")
    with tempfile.TemporaryDirectory(dir=model_root, prefix=".incoming-") as tmp:
        stage = Path(tmp) / "pack"
        stage.mkdir()
        _stage(root, key, tmp, stage, offline=offline, cache=cache, log=log)
        receipt = safe(root, "receipts/" + key + ".json")
        receipt.parent.mkdir(parents=True, exist_ok=True)
        temp_receipt = Path(tmp) / "receipt.json"
        record = {"pack": key, "paths": targets}
        libraries = library_files(stage, key)
        if libraries:
            record["libraries"] = library_stamp(stage, libraries)
        temp_receipt.write_text(json.dumps(record, indent=2), encoding="utf-8")
        _place(stage, model_root, targets)
        try:
            temp_receipt.replace(receipt)
        except BaseException:
            _place(model_root, stage, targets)
            raise
    log(f"{pack['title']} installed and checked.")


def repair(root, key, *, offline=False, cache=None, log=print, before_apply=None):
    """Repair a local pack in place without uninstalling its dependents.

    Only catalog destinations and a pack's own runtime may be replaced. Save
    originals outside both models and retired. Never make an older installation
    eligible for managed removal by giving it a new receipt.
    """
    base = safe(root, "models")
    if location(root, key) != base:
        raise RuntimeError("Manage standalone installations in their own folder.")
    pack = CATALOG[key]
    receipt = safe(root, f"receipts/{key}.json")
    record = read_receipt(receipt, key) if receipt.exists() else None
    if not record and inspect_pack(root, key)["state"] == "missing":
        raise RuntimeError("This pack is missing. Choose Install first.")
    log(f"Checking {pack['title']}…")
    names = set(pack["files"]).union(EXTRA.get(key, ()))

    def snapshot():
        states = {}
        for name in sorted(names):
            file = safe(base, name)
            if file.exists():
                status = file.lstat()
                if not stat.S_ISREG(status.st_mode):
                    raise ValueError(f"Expected a regular model file at {file}")
                states[name] = _identity(status)
        if library_folder(key):
            states["runtime"] = {p: _identity(p.lstat()) for p in library_files(base, key)}
        states["receipt"] = _identity(receipt.stat()) if receipt.exists() else None
        return states

    before = snapshot()
    defects = {}
    for name in names:
        _, issues = check_files(base, key, hashes=True, only={name})
        if issues:
            defects[name] = issues
    if _runtime_extras(base, key, record) is None:
        # A private runtime is replaced as one set, even when its entry
        # points are intact and the damage is deeper in a package.
        defects.setdefault(EXTRA[key][0], []).append(_RUNTIME)
    if before != snapshot():
        raise RuntimeError("Files changed while checking this pack. Verify it again.")
    errors = [issue for messages in defects.values() for issue in messages]
    remember_verification(root, key, errors, persist=True)
    broken = set(defects)
    if not broken:
        log("All files verified. No changes needed.")
        return None

    # Runtime packages must be a coherent set. Preserve the entire old
    # private directory, including any local additions, in the backup.
    folder = library_folder(key)
    replace_runtime = folder and any(name.startswith(folder + "/") for name in broken)
    replacements = set(broken)
    if replace_runtime:
        members = {name for name in names if name.startswith(folder + "/")}
        broken.update(members)
        replacements.difference_update(members)
        replacements.add(folder)
    sources = [s for s in pack["sources"] if not broken.isdisjoint(_targets(s))]
    staged = set().union(*(_targets(s) for s in sources))
    required = sum(pack["files"][f][0] for f in staged)
    if "installer" in pack or replace_runtime:
        required = installed_size(key)
    required += max((s["bytes"] for s in sources), default=0)
    base.mkdir(exist_ok=True, parents=True)
    if shutil.disk_usage(base).free < required:
        raise OSError("Allow at least " + size_text(required) + " free for repair.")

    with tempfile.TemporaryDirectory(dir=base, prefix=".incoming-") as tmp:
        stage = Path(tmp) / "pack"
        models = stage / "models"
        models.mkdir(parents=True)
        _stage(root, key, tmp, models, offline=offline, cache=cache, log=log, only=broken)
        paths = ["models/" + name for name in sorted(replacements)]
        if replace_runtime and record:
            record["libraries"] = library_stamp(models, library_files(models, key))
            new_receipt = stage / "receipts" / receipt.name
            new_receipt.parent.mkdir()
            new_receipt.write_text(json.dumps(record, indent=2), encoding="utf-8")
            paths.append("receipts/" + receipt.name)
        if before_apply:
            before_apply()
        if before != snapshot():
            raise RuntimeError("The installed files changed during repair. Check the pack again.")
        # Preserve every existing target. Neither a failed download nor a
        # partial move should leave a previously installed pack unavailable.
        log("Applying verified replacements…")
        existing = [name for name in paths if safe(root, name).exists()]
        backup = None
        if existing:
            directory = safe(root, "repair-backups")
            directory.mkdir(exist_ok=True, mode=0o700)
            backup = Path(tempfile.mkdtemp(dir=directory, prefix=key + "-"))
            log("Keeping replaced files in " + str(backup))
        try:
            if backup:
                _place(root, backup, existing)
            try:
                _place(stage, root, paths)
            except BaseException:
                if backup:
                    _place(backup, root, existing)
                raise
        except BaseException:
            # Even a failed backup may move one file out and back, changing
            # its identity. Other workers still need the verification result.
            remember_verification(root, key, errors, persist=True)
            raise
    remember_verification(root, key, [], persist=True)
    log(f"Repaired and verified {pack['title']}.")
    return backup


def retire(root, key):
    """Move a managed pack aside. No deletes, shared-path removals or legacy installs."""
    receipt = safe(root, "receipts/" + key + ".json")
    if not receipt.is_file() or location(root, key) != root / "models":
        raise RuntimeError("Only packs installed by this manager can be moved.")
    read_receipt(receipt, key)
    used = [CATALOG[k]["title"] for k in dependents(key, inventory(root))]
    if used:
        raise RuntimeError("Needed by " + ", ".join(used))
    archive = safe(root, "retired")
    archive.mkdir(exist_ok=True)
    dest = Path(tempfile.mkdtemp(dir=archive, prefix=key + "-"))
    base = safe(root, "models")
    names = [name for name in roots(key) if safe(base, name).exists()]
    _place(base, dest, names)
    try:
        receipt.rename(dest / "receipt.json")
    except BaseException:
        _place(dest, base, names)
        raise
    return dest


def saved_pack(root, key):
    """Find the newest matching local receipt. Never follow links out of retired."""
    try:
        folder = safe(root, "retired")
    except (ValueError, OSError):
        return None
    if not folder.is_dir():
        return None
    matches = []
    for candidate in folder.glob(key + "-*"):
        try:
            if not safe(folder, candidate.name).is_dir():
                continue
            receipt = safe(candidate, "receipt.json")
            read_receipt(receipt, key)
            matches.append((candidate.stat().st_mtime_ns, candidate))
        except (ValueError, OSError):
            continue
    return max(matches)[1] if matches else None


def restore(root, key):
    """Recover a verified local copy and its receipt without any downloads."""
    source = saved_pack(root, key)
    if not source:
        raise RuntimeError("No matching saved pack found.")
    base = safe(root, "models")
    receipt = safe(root, "receipts/" + key + ".json")
    targets = roots(key)
    if receipt.exists() or any(safe(base, path).exists() for path in targets):
        raise FileExistsError("Existing pack left untouched. Check its folder first.")
    for name in [*CATALOG[key]["files"], *EXTRA.get(key, ())]:
        safe(source, name)
    _, issues = check_files(source, key, hashes=True)
    if issues:
        raise ValueError("Saved copy failed verification. " + "; ".join(issues[:3]))
    record = read_receipt(safe(source, "receipt.json"), key)
    extras = _runtime_extras(source, key, record)
    if extras is None:
        raise ValueError("The supporting libraries in this copy changed. Check the saved folder.")
    base.mkdir(exist_ok=True, parents=True)
    receipt.parent.mkdir(exist_ok=True, parents=True)
    if extras:
        # Preserve these locally generated files in the saved folder.
        cache = Path(tempfile.mkdtemp(dir=source, prefix="bytecode-"))
        _place(source, cache, extras)
    try:
        _place(source, base, targets)
        try:
            (source / "receipt.json").rename(receipt)
        except BaseException:
            _place(base, source, targets)
            raise
    except BaseException:
        if extras:
            _place(cache, source, extras)
        raise
    # Leave unrelated files and nonempty directories in retired.
    for parent in sorted(
        {p for name in targets for p in (source / name).parents if p.is_relative_to(source)},
        reverse=True,
    ):
        try:
            parent.rmdir()
        except OSError:
            pass
