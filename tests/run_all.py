"""Run regression tests from an extracted Scorework source archive."""

from pathlib import Path
import os, subprocess, sys

home = Path.home() / ".local/share/scorework"
tests = Path(__file__).parent
env = dict(
    os.environ,
    PYTHONDONTWRITEBYTECODE="1",
    HF_HUB_OFFLINE="1",
    TRANSFORMERS_OFFLINE="1",
    QT_QPA_PLATFORM="offscreen",
    SDL_AUDIODRIVER="dummy",
    OMP_NUM_THREADS="4",
    OPENBLAS_NUM_THREADS="1",
)
env.pop("PYTHONPATH", None)
failures = []
files = sorted(tests.glob("test_*.py"))
for script in files:
    print("Running", script.name, flush=True)
    python = (
        ["/usr/bin/python3", "-I"]
        if script.stem.endswith("_ui")
        else [str(home / "env/bin/python")]
    )
    try:
        subprocess.run(
            python + ["-B", "-u", str(script.absolute())],
            check=True,
            cwd=tests.parent,
            env=env,
            timeout=240,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr, flush=True)
        failures.append(script.name)
if failures:
    sys.exit(f"Failed {len(failures)} of {len(files)} · " + ", ".join(failures))
print("Passed", len(files), "test files")
