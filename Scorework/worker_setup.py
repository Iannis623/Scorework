"""Install a private Python worker without changing system or user packages."""

import fcntl
import hashlib
import os
import platform
import shutil
import subprocess
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCKS = HERE / "setup"
PYTHON = "3.11.18"
UV = "0.13.16"
WHEEL = (
    "https://files.pythonhosted.org/packages/3a/71/c0aa8794ab445f8581776920d3981e12dea1e4fb0ee08820fd293c9cf8b7/"
    "uv-0.13.16-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
)
WHEEL_SHA = "b2d4c03b032f94ccf6bce685225c963b0843ca66593e1644342ff7d66cab6dfb"
UV_SHA = "75587c10da0cdd29cf7e4a60866b724ef5d56fafb006b5158c13ee86964232fc"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for buf in iter(lambda: src.read(1024 * 1024), b""):
            h.update(buf)
    return h.hexdigest()


@contextmanager
def lock(root):
    root.mkdir(exist_ok=True, parents=True)
    with (root / ".setup.lock").open("a") as out:
        try:
            fcntl.flock(out, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another Scorework installation is already running.") from None
        yield


def download(url, dest, expected, size, *, progress=None):
    """Fetch one public, pinned file. Never use a user's curl configuration."""
    if not url.startswith("https://"):
        raise ValueError("Only HTTPS downloads are supported.")
    if not shutil.which("curl"):
        raise RuntimeError("Install curl and ca-certificates, then try again.")
    if size < 1:
        raise ValueError("Invalid download size.")
    args = [
        "curl",
        "-q",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--fail",
        "--silent",
        "--show-error",
        "--location",
        "--retry",
        "3",
        "--connect-timeout",
        "25",
        "--speed-limit",
        "1024",
        "--speed-time",
        "90",
        "--max-filesize",
        str(size),
        "--max-time",
        "7200",
        "--output",
        str(dest),
        url,
    ]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL) as job:
        try:
            while True:
                try:
                    code = job.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if progress and dest.exists():
                        progress(dest.stat().st_size)
        except BaseException:
            job.terminate()
            raise
    if code:
        raise RuntimeError(f"Download failed (curl {code}). Check your connection and try again.")
    if dest.stat().st_size != size or digest(dest) != expected:
        raise ValueError(f"Download failed verification: {url.split('/')[-1]}")


def cache_dir():
    return Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "scorework" / "setup"


def bootstrap(offline=False):
    """Trust only the pinned executable, including on repeat use."""
    cache = cache_dir()
    target = cache / f"uv-{UV}"
    if target.is_file() and not target.is_symlink() and digest(target) == UV_SHA:
        return target
    if offline:
        raise RuntimeError("Installer not cached. Run once online to prepare the worker.")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        wheel = Path(tmp) / "uv.whl"
        print(f"Getting uv {UV} from PyPI…", flush=True)
        download(WHEEL, wheel, WHEEL_SHA, 18304162)
        binary = Path(tmp) / "uv"
        with zipfile.ZipFile(wheel) as z:
            binary.write_bytes(z.read(f"uv-{UV}.data/scripts/uv"))
        if digest(binary) != UV_SHA:
            raise ValueError("Unexpected uv executable.")
        binary.chmod(0o755)
        binary.replace(target)
    return target


def uv(root, offline, *args):
    exe = bootstrap(offline)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("UV_", "PIP_"))
        and k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")
    }
    env.update(
        UV_PYTHON_INSTALL_DIR=str(root / "python"),
        UV_CACHE_DIR=str(cache_dir() / "packages"),
        UV_HTTP_TIMEOUT="180",
        UV_NO_PROGRESS="1",
        UV_NO_CONFIG="1",
        UV_CONCURRENT_DOWNLOADS="4",
    )
    if offline:
        env.update(UV_OFFLINE="1")
    subprocess.run([exe, *args], env=env, check=True, stdin=subprocess.DEVNULL)


def packages(root, offline, worker, lockfile, target=None):
    cmd = [
        "pip",
        "install",
        "--no-deps",
        "--require-hashes",
        "--python",
        worker,
        "--index-url",
        "https://pypi.org/simple",
        "-r",
        LOCKS / lockfile,
    ]
    if target:
        cmd.extend(["--target", target])
    uv(root, offline, *cmd)


def compatible(worker, *, tests=False):
    imports = "import mido, numpy, scipy, soundfile, onnxruntime, torch, safetensors"
    if not tests:
        imports += ", music21, verovio, tinysoundfont, duet, cairosvg, demucs, torchaudio, librosa"
    script = "import sys; assert sys.version_info[:2] == (3, 11); " + imports
    try:
        result = subprocess.run(
            [worker, "-I", "-B", "-c", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=100,
        )
        if result.returncode:
            fix = "" if tests else " Run ./install --rebuild-worker to repair it."
            raise RuntimeError(f"Worker check failed.{fix} {result.stderr.strip()[-450:]}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Cannot start the worker. {exc}") from exc


def _make_env(root, env, offline, tests):
    print(f"Preparing a private Python {PYTHON} worker…", flush=True)
    uv(root, offline, "python", "install", "--no-bin", PYTHON)
    uv(root, offline, "venv", "--relocatable", "--managed-python", "--python", PYTHON, env)
    packages(root, offline, env / "bin/python", "test.txt" if tests else "worker.txt")
    compatible(env / "bin/python", tests=tests)


def _publish(root, stage, names):
    backup = None
    moved, installed = [], []
    try:
        for name in names:
            target = root / name
            if target.is_symlink():
                raise RuntimeError(f"Existing link left intact: {target}")
            if target.exists():
                if backup is None:
                    folder = root / "backups"
                    if folder.is_symlink():
                        raise RuntimeError("The backups directory must not be a symlink.")
                    folder.mkdir(exist_ok=True)
                    backup = Path(tempfile.mkdtemp(dir=folder, prefix="worker-"))
                target.rename(backup / name)
                moved.append(name)
            (stage / name).rename(target)
            installed.append(name)
    except BaseException:
        for name in reversed(installed):
            (root / name).rename(stage / name)
        for name in reversed(moved):
            (backup / name).rename(root / name)
        raise
    if backup is not None:
        print(f"Previous worker saved at {backup}", flush=True)


def prepare(root, *, offline=False, tests=False, rebuild=False):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("These package hashes target Linux x86-64.")
    root.mkdir(exist_ok=True, parents=True)
    worker = root / "env/bin/python"
    with tempfile.TemporaryDirectory(dir=root, prefix=".worker-") as tmp:
        stage = Path(tmp)
        updates = []
        if worker.is_file() and not rebuild:
            compatible(worker, tests=tests)
            print("Using the existing worker.", flush=True)
            interpreter = worker
        else:
            if not rebuild and ((root / "env").exists() or (root / "env").is_symlink()):
                raise FileExistsError("Incomplete worker. Run ./install --rebuild-worker.")
            _make_env(root, stage / "env", offline, tests)
            interpreter = stage / "env/bin/python"
            updates.append("env")
        if not tests and (rebuild or not (root / "song-libs").exists()):
            packages(root, offline, interpreter, "song.txt", stage / "song-libs")
            updates.append("song-libs")
        _publish(root, stage, updates)
    return worker
