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
    ],
    "guide": [
        "performance/YingMusic-Singer-Plus/packages/" + name + "/__init__.py"
        for name in ("x_transformers", "torchdiffeq", "einx", "loguru", "frozendict")
    ],
    "reader": [
        "performance/Qwen3-ASR-1.7B-hf/packages/transformers/__init__.py",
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


def remember_verification(root, key, issues):
    """Keep the result of the separate verifier process for this desktop session."""
    for name in CATALOG[key]["files"]:
        file = location(root, key) / name
        _bad_files.pop(file, None)
        if _MISMATCH + name in issues:
            try:
                _bad_files[file] = _identity(file.stat())
            except OSError:
                pass


def check_files(base, key, *, hashes=False):
    found, problems = 0, []
    for name, (size, sha) in CATALOG[key]["files"].items():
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
                not hashes and _bad_files.get(f) == _identity(status)
            ):
                problems.append(_MISMATCH + name)
        except OSError as exc:
            problems.append(f"Cannot read {name} ({exc.strerror})")
    for item in EXTRA.get(key, ()):
        if not (base / item).is_file():
            problems.append("Missing " + item)
    return found, problems


def inspect_pack(root, key, *, hashes=False):
    base = location(root, key)
    found, errors = check_files(base, key, hashes=hashes)
    managed = base == root / "models" and (root / "receipts" / (key + ".json")).is_file()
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
    if key in EXTRA:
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


def library_stamp(base, files):
    """Bind the receipt to the exact bundled libraries, without trusting a deletion list."""
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(base).as_posix().encode("utf-8") + b"\0")
        digest.update(worker.digest(path).encode("ascii"))
    return digest.hexdigest()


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
        if "installer" in pack:
            _provider(root, key, stage, offline, cache)
        for source in pack["sources"]:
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
        if "libraries" in pack:
            worker.packages(
                root,
                offline,
                host.interpreter(root),
                pack["libraries"],
                stage / "performance/SoulX/lib",
                cache=cache,
            )
        log("Checking files…")
        _, errors = check_files(stage, key, hashes=True)
        if errors:
            raise ValueError("; ".join(errors[:3]))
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
    if "libraries" in record and library_stamp(source, library_files(source, key)) != record["libraries"]:
        raise ValueError("The supporting libraries in this copy changed. Check the saved folder.")
    base.mkdir(exist_ok=True, parents=True)
    receipt.parent.mkdir(exist_ok=True, parents=True)
    _place(source, base, targets)
    try:
        (source / "receipt.json").rename(receipt)
    except BaseException:
        _place(base, source, targets)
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
