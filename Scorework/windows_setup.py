"""Build a relocatable Windows x64 runtime from verified archives.

No system Python, compiler, package manager or post-install scripts are used.
The installer runs from a separate Python so an in-use worker is never patched.
"""

import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

import platform_support as host
import worker_setup as worker

MANIFEST = worker.LOCKS / "windows.json"
LOCK = json.loads(MANIFEST.read_text(encoding="utf-8"))
SOURCE_PACKAGES = {
    "duet-score": ("src/duet/", "duet/"),
    "openai-whisper": ("whisper/", "whisper/"),
    "antlr4-python3-runtime": ("src/antlr4/", "antlr4/"),
}


def _verified(item, offline, cache=None):
    """Use a read-only import cache if supplied. Repair only our own download cache."""
    digest, size = item["sha256"], item["bytes"]
    home = worker.cache_dir()
    for folder in ([cache, home] if cache else [home]):
        path = folder / digest
        if path.is_file() and not path.is_symlink():
            if path.stat().st_size == size and worker.digest(path) == digest:
                return path
            if offline or folder != home:
                raise ValueError(f"Bad cached download for {item['file']}: {path}")
    if offline:
        raise RuntimeError(f"Offline source missing for {item['file']}. Expected {digest} in cache.")
    home.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        blob = Path(tmp) / "download"
        worker.download(item["url"], blob, digest, size)
        blob.replace(home / digest)
    return home / digest


def _write(base, name, stream):
    """Write regular files only, below a newly created, private staging directory."""
    path = PurePosixPath(name)
    if (
        not path.parts or path.anchor or ".." in path.parts or "\\" in name or ":" in name
        or any(p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in path.parts)
    ):
        raise ValueError(f"Invalid Windows archive path {name!r}")
    out = base.joinpath(*path.parts)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("xb") as dest:
        shutil.copyfileobj(stream, dest, length=1024 * 1024)


def _zip(path, dest, mapping=None):
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist() if mapping is None else map(archive.getinfo, mapping):
            name = info.filename
            if info.is_dir():
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"Unexpected link in {name}")
            if mapping is not None:
                name = mapping[name]
            elif name.startswith("torch/lib/") and name.endswith(".lib"):
                # Import libraries for building C++ extensions alone account
                # for over 2 GiB. CPU inference loads the DLLs, never the .lib files.
                continue
            elif name.split("/", 1)[0].endswith(".data"):
                # Only importable modules are needed. Do not install console
                # scripts or write data outside the private package directory.
                _, category, relative = name.split("/", 2)
                if category not in ("purelib", "platlib"):
                    continue
                name = relative
            with archive.open(info) as source:
                _write(dest, name, source)


def _tar(path, dest, package=None):
    with tarfile.open(path, "r|gz") as archive:
        for info in archive:
            if info.isdir():
                continue
            if not info.isfile():
                raise ValueError(f"Unexpected link or device in {info.name}")
            root, _, name = info.name.partition("/")
            if not package:
                if root != "python":
                    raise ValueError("Unexpected Python archive")
                if name.startswith(("Lib/site-packages/", "Scripts/")) or name.endswith(".pyc"):
                    continue
            else:
                prefix, target = SOURCE_PACKAGES[package]
                if name.startswith(prefix):
                    name = target + name[len(prefix):]
                elif name.startswith(("LICENSE", "COPYING", "THIRD_PARTY_NOTICES")):
                    name = "notices/" + package + "/" + name
                else:
                    continue
            with archive.extractfile(info) as source:
                _write(dest, name, source)


def packages(group, dest, offline, cache=None):
    items = LOCK[group]
    for i, item in enumerate(items, start=1):
        print(f"  {i}/{len(items)} · {item['file']}", flush=True)
        path = _verified(item, offline, cache)
        if "source" in item:
            _tar(path, dest, item["source"])
        elif "zip" in item or item["file"].endswith(".whl"):
            _zip(path, dest, item.get("zip"))
        else:
            raise ValueError("Unsupported Windows archive")


def prepare(root, *, offline=False, tests=False, rebuild=False, cache=None, finish=None):
    if sys.maxsize < 2**32 or sys.version_info[:2] != (3, 11) or not host.WINDOWS:
        raise RuntimeError("Run Install.cmd with Windows x64.")
    root.mkdir(exist_ok=True, parents=True)
    python = host.interpreter(root)
    with tempfile.TemporaryDirectory(dir=root, prefix=".worker-") as tmp:
        stage = Path(tmp)
        updates = []
        if python.is_file() and not rebuild:
            worker.compatible(python)
            print("Using the existing Windows worker.", flush=True)
        else:
            if not rebuild and (root / "env").exists():
                raise FileExistsError("Incomplete worker. Run Install.cmd --rebuild-worker.")
            env = stage / "env"
            print("Preparing the private Windows runtime…", flush=True)
            _tar(_verified(LOCK["python"], offline, cache), env)
            packages("tools", env, offline, cache)
            site = host.site_packages(stage)
            packages("worker", site, offline, cache)
            # Qt bundles MSVCP 14.26. ONNX Runtime needs the mutex ABI from
            # 14.40 or newer. Use the pinned scikit-learn wheel's 14.51 DLL
            # in both search locations, regardless of which module loads first.
            qt = site / "PyQt6/Qt6/bin"
            shutil.copyfile(site / "sklearn/.libs/msvcp140.dll", qt / "msvcp140.dll")
            for dll in qt.glob("msvcp140*.dll"):
                shutil.copyfile(dll, env / dll.name)
            (env / "scorework.sha256").write_text(worker.digest(MANIFEST), encoding="ascii")
            worker.compatible(host.interpreter(stage))
            updates.append("env")
        if rebuild or not (root / "song-libs").exists():
            packages("song", stage / "song-libs", offline, cache)
            updates.append("song-libs")
        worker._publish(root, stage, updates, finish)
    return python


def read_soundbank(path, read_tar, mapping):
    """Read the zstd-compressed tar inside a pinned ar archive, never execute a package."""
    # On a fresh install this process is running the bootstrap Python.
    sys.path.insert(0, str(host.site_packages(host.app_dir())))
    try:
        import zstandard
    finally:
        sys.path.pop(0)
    with path.open("rb") as src:
        if src.read(8) != b"!<arch>\n":
            raise ValueError("Invalid sound bank package")
        while header := src.read(60):
            if len(header) != 60 or header[58:] != b"\x60\n":
                raise ValueError("Invalid sound bank package header")
            length = int(header[48:58].strip())
            if length < 0 or length > path.stat().st_size - src.tell():
                raise ValueError("Invalid sound bank package length")
            if header[:16].rstrip(b" /") == b"data.tar.zst":
                with zstandard.ZstdDecompressor().stream_reader(src) as stream:
                    with tarfile.open(fileobj=stream, mode="r|") as archive:
                        read_tar(archive, mapping)
                return
            src.seek(length + length % 2, os.SEEK_CUR)
    raise ValueError("Missing compressed sound bank data")


def shortcut(root, output):
    """Create one per-user Start shortcut. Leave custom entries untouched."""
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    menu = Path(os.environ.get("APPDATA", root)) / "Microsoft/Windows/Start Menu/Programs"
    link = menu / "Scorework.lnk"
    if link.exists() or link.is_symlink():
        return
    try:
        menu.mkdir(exist_ok=True, parents=True)
        if not powershell.is_file():
            raise OSError("Windows PowerShell is unavailable")
        icon = root / "scorework.ico"
        script = (
            "import sys; from PyQt6.QtGui import QImageReader; from PyQt6.QtCore import QSize; "
            "reader=QImageReader(sys.argv[1]); reader.setScaledSize(QSize(256,256)); "
            "assert reader.read().save(sys.argv[2], 'ICO')"
        )
        subprocess.run(
            [host.interpreter(root), "-I", "-B", "-c", script, root / "app/scorework.svg", icon],
            check=True, timeout=30, capture_output=True,
        )
        # Never put path text into PowerShell source. Environment strings
        # preserve apostrophes, spaces and non-ASCII profile names.
        env = dict(os.environ, SW_LINK=str(link), SW_ICON=str(icon), SW_WORK=str(root),
                   SW_TARGET=str(root / "env/pythonw.exe"),
                   SW_ARGS=f'-I -B -X utf8 "{root / "app/scorework"}"')
        command = (
            "$ErrorActionPreference='Stop'; "
            "$shell=New-Object -ComObject WScript.Shell; "
            "$s=$shell.CreateShortcut($env:SW_LINK); "
            "$s.TargetPath=$env:SW_TARGET; $s.Arguments=$env:SW_ARGS; "
            "$s.WorkingDirectory=$env:SW_WORK; $s.IconLocation=$env:SW_ICON; $s.Save()"
        )
        subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
            env=env, check=True, timeout=30, capture_output=True,
        )
        if not link.is_file():
            raise OSError("Shortcut not written")
    except (OSError, subprocess.SubprocessError):
        # A restricted PowerShell session can still use a normal Qt shell
        # link to the installed launcher. Do not edit any existing link.
        if link.exists() or link.is_symlink():
            return
        simple = (
            "import sys; from PyQt6.QtCore import QFile; "
            "sys.exit(0 if QFile.link(sys.argv[1], sys.argv[2]) else 1)"
        )
        try:
            subprocess.run(
                [host.interpreter(root), "-I", "-B", "-c", simple,
                 (root / "Scorework.cmd").as_posix(), link.as_posix()],
                check=True, timeout=30, capture_output=True,
            )
        except (OSError, subprocess.SubprocessError):
            output("Could not add a Start shortcut. Use Scorework.cmd to start the app.")


def test_environment(source, offline, cache):
    """Keep the Windows tests, including their shortcut, out of the user's profile."""
    profile = worker.cache_dir() / ("qa-" + worker.digest(MANIFEST)[:12])
    root = profile / "Scorework"
    with worker.lock(root):
        python = prepare(root, offline=offline, tests=True, cache=cache)
    args = [python, "-I", "-B", "-X", "utf8", source / "tests/windows_smoke.py"]
    if offline:
        args.append("--offline")
    if cache:
        args.extend(["--cache", cache.absolute()])
    with tempfile.TemporaryDirectory(dir=profile) as tmp:
        env = dict(
            os.environ, LOCALAPPDATA=str(profile), APPDATA=str(profile / "roaming"),
            USERPROFILE=tmp, HOME=tmp, TEMP=tmp, TMP=tmp, TMPDIR=tmp, HF_HUB_OFFLINE="1",
            HF_HOME=str(profile / "hf"), TORCH_HOME=str(profile / "torch"),
            NUMBA_CACHE_DIR=str(profile / "numba"), MPLCONFIGDIR=str(profile / "mpl"),
            OMP_NUM_THREADS="4", OPENBLAS_NUM_THREADS="1", TRANSFORMERS_OFFLINE="1",
            QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy",
        )
        return subprocess.call(args, env=env, cwd=source)
