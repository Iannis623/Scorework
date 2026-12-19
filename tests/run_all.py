"""Run Scorework checks in isolation. No user sessions or downloads are needed."""

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = Path.home() / ".local/share/scorework"
# Be explicit about dependencies. Every new test belongs to the core suite
# unless it deliberately uses real installed files.
ASSET_TESTS = {
    "test_model_install_ui": "Studio words and a CMUdict cache fixture",
    "test_mixer": "TimGM6mb",
    "test_performance": "FluidR3 and the note singer",
    "test_sheet_ui": "TimGM6mb",
    "test_vocals": "CMUdict",
    "test_word_ui": "Studio words and its playback assets",
}


def run():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--suite",
        choices=["core", "assets", "all"],
        default="core",
        help="Default: core. The other suites also need local model files.",
    )
    cli.add_argument(
        "--worker",
        type=Path,
        default=APP / "env/bin/python",
        help="Path to a prepared Python environment's interpreter",
    )
    cli.add_argument("--qt-python", type=Path, default=Path("/usr/bin/python3"))
    cli.add_argument("--list", action="store_true", help="List selected tests without running them")
    cli.add_argument("names", nargs="*", help="Optional test stems, for example test_sheet")
    args = cli.parse_args()
    scripts = sorted((ROOT / "tests").glob("test_*.py"))
    if args.names:
        unknown = set(args.names) - {s.stem for s in scripts}
        if unknown:
            cli.error("Unknown tests: " + ", ".join(sorted(unknown)))
        scripts = [s for s in scripts if s.stem in args.names]
    files = [
        s
        for s in scripts
        if args.suite == "all" or (s.stem in ASSET_TESTS) == (args.suite == "assets")
    ]
    if not files or (args.names and len(files) != len(scripts)):
        cli.error("That selection is outside this suite. Try --suite all.")
    if args.list:
        for s in files:
            print(s.name, ASSET_TESTS.get(s.stem, "synthetic"))
        return 0
    worker = args.worker.expanduser().absolute()  # Resolving it would lose the virtualenv.
    ui = args.qt_python.expanduser().absolute()
    if not worker.is_file() or not os.access(worker, os.X_OK):
        cli.error(
            "Worker unavailable. Run ./install --test or pass --worker /path/to/venv/bin/python."
        )
    if any(s.stem.endswith("_ui") for s in files) and (
        not ui.is_file()
        or subprocess.run(
            [str(ui), "-I", "-B", "-c", "import PyQt6.QtWidgets, PyQt6.QtTest"],
            check=False,
            capture_output=True,
        ).returncode
    ):
        cli.error("Offscreen tests need system PyQt6. See docs/INSTALL.md.")
    if not shutil.which("ffmpeg"):
        cli.error("FFmpeg is missing. See docs/INSTALL.md.")
    if any(s.stem == "test_source_guard" for s in files) and not shutil.which("git"):
        cli.error("Install Git for the source checks. See CONTRIBUTING.md.")
    with tempfile.TemporaryDirectory(prefix="scorework-tests-") as tmp:
        base = Path(tmp)
        local = base / ".local/share/scorework"
        local.mkdir(parents=True)
        (local / "env/bin").mkdir(parents=True)
        # Some widgets launch the worker at its normal location. A forwarding
        # executable preserves the original interpreter's own virtualenv.
        launcher = local / "env/bin/python"
        launcher.write_text("#!/bin/sh\nexec " + shlex.quote(str(worker)) + ' "$@"\n')
        launcher.chmod(0o700)
        # Verovio ships the Bravura music font with the Python package.
        # The desktop loads it from the worker environment without importing it.
        libs = worker.parent.parent / "lib"
        if (
            worker.parent.name == "bin"
            and (worker.parent.parent / "pyvenv.cfg").is_file()
            and libs.is_dir()
        ):
            (local / "env/lib").symlink_to(libs, target_is_directory=True)
        # A regular desktop worker keeps Pyphen in its own song-libs folder.
        # The lightweight CI interpreter includes it in site-packages already.
        song_libs = worker.parent.parent.parent / "song-libs"
        if song_libs.is_dir() and worker.parent.name == "bin":
            (local / "song-libs").symlink_to(song_libs, target_is_directory=True)
        if args.suite != "core":
            if not (APP / "models").is_dir():
                cli.error(
                    "The assets suite requires installed models. Use --suite core on a clean machine."
                )
            (local / "models").symlink_to(APP / "models", target_is_directory=True)
            if not (local / "song-libs").exists() and (APP / "song-libs").is_dir():
                (local / "song-libs").symlink_to(APP / "song-libs", target_is_directory=True)
        env = dict(
            os.environ,
            HOME=tmp,
            XDG_CONFIG_HOME=str(base / "config"),
            XDG_DATA_HOME=str(base / ".local/share"),
            XDG_CACHE_HOME=str(base / "cache"),
            TORCH_HOME=str(base / "torch"),
            HF_HOME=str(base / "huggingface"),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            QT_QPA_PLATFORM="offscreen",
            SDL_AUDIODRIVER="dummy",
            OMP_NUM_THREADS="4",
            OPENBLAS_NUM_THREADS="1",
            NUMBA_CACHE_DIR=str(base / "numba"),
        )
        for key in ("PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        failures = []
        print(f"Scorework · {args.suite} suite · {len(files)} test files", flush=True)
        for script in files:
            print("Running", script.name, flush=True)
            python = [str(ui), "-I"] if script.stem.endswith("_ui") else [str(worker)]
            try:
                subprocess.run(
                    python + ["-B", "-u", str(script)], check=True, cwd=ROOT, env=env, timeout=240
                )
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
                print(exc, file=sys.stderr, flush=True)
                failures.append(script.name)
    if failures:
        sys.exit(f"Failed {len(failures)} of {len(files)} · " + ", ".join(failures))
    print("Passed", len(files), "test files")
    return 0


if __name__ == "__main__":
    sys.exit(run())
