"""Exercise release artifacts with actual downloads in a disposable desktop profile."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "Scorework"))
import releases
import platform_support as host


def check(directory):
    version = releases.VERSION
    source = f"Scorework-{version}-source.zip"
    names = {source, f"scorework_{version}_amd64.deb",
             *(releases.installer_name(version, platform) for platform in (False, True))}
    lines = (directory / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    if len(lines) != len(names) or {line[66:] for line in lines} != names:
        raise RuntimeError("The release is missing an expected file or contains unexpected checksums.")
    for name in sorted(names):
        digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        if f"{digest}  {name}" not in lines:
            raise RuntimeError(f"Incorrect checksum for {name}")
    linux = directory / releases.installer_name(version, False)
    with zipfile.ZipFile(linux) as z:
        assert z.read("source.zip") == (directory / source).read_bytes()
    print("Release digests and embedded source verified.", flush=True)


def exercise(directory, profile, deb):
    installer = directory / releases.installer_name(releases.VERSION, host.WINDOWS)
    if host.WINDOWS:
        root = profile / "qa-local/Scorework"
        first, update = [installer, "/S"], [installer, "/S", "/UPDATE"]
    else:
        root = profile / ".local/share/scorework"
        if deb and deb.read_bytes() != installer.read_bytes():
            raise RuntimeError("The installed Debian launcher does not match the .run installer.")
        first = ["/usr/bin/python3", "-I", "-B", deb or installer, "--install-only"]
        update = ["/usr/bin/python3", "-I", "-B", installer, "--install-only"]
    env = dict(os.environ, HOME=str(profile), USERPROFILE=str(profile),
               LOCALAPPDATA=str(profile / "qa-local"), APPDATA=str(profile / "roaming"),
               XDG_CACHE_HOME=str(profile / "cache"), XDG_CONFIG_HOME=str(profile / "config"),
               XDG_DATA_HOME=str(profile / ".local/share"), QT_QPA_PLATFORM="offscreen",
               SDL_AUDIODRIVER="dummy", NUMBA_CACHE_DIR=str(profile / "numba"),
               HF_HOME=str(profile / "hf"), TORCH_HOME=str(profile / "torch"),
               OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    python = host.interpreter(root) if host.WINDOWS else "/usr/bin/python3"

    def run(args, **kwargs):
        return subprocess.run(args, cwd=profile, env=env, check=True, timeout=1600, **kwargs)

    def verify():
        assert (root / "app/version.txt").read_text().strip() == releases.VERSION
        assert (root / "app/examples/Daybreak.wav").stat().st_size == 16 * 44100 * 2 + 44
        assert (root / "app/examples/Daybreak.mid").read_bytes().startswith(b"MThd")
        for filename in ("scorework", "releases.py", "update_dialog.py", "setup_cli.py"):
            assert (root / "app" / filename).read_bytes() == (REPO / "Scorework" / filename).read_bytes()
        for flags in (["--doctor"], ["--verify", "playback"]):
            job = run([python, "-I", "-B", "-X", "utf8", root / "app/setup_cli.py", *flags, "--json"],
                      stdout=subprocess.PIPE)
            data = json.loads(job.stdout)
            if flags[0] == "--doctor":
                assert not data["worker"]
                assert all(row["ok"] or not row["required"] for row in data["system"].values())
            else:
                assert data["playback"]["state"] == "ready" and not data["playback"]["issues"]
        launcher = root / "Scorework.cmd" if host.WINDOWS else profile / ".local/bin/scorework"
        assert launcher.is_file()

    assert not root.exists()
    print("Testing clean setup…", flush=True)
    run(first)
    verify()
    marker = root / "app/version.txt"
    marker.write_text("0.0.0\n", encoding="ascii")
    keep = [root / "settings.ini", root / "models/user.data", profile / "Music/Scorework/example.txt"]
    for path in keep:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep this file", encoding="ascii")
    old_env = host.interpreter(root).stat().st_mtime_ns
    print("Testing upgrade of an older installed app…", flush=True)
    run(update)
    verify()
    assert any(p.read_text().strip() == "0.0.0" for p in (root / "backups").glob("before-*/app/version.txt"))
    assert host.interpreter(root).stat().st_mtime_ns == old_env
    assert all(p.read_text(encoding="ascii") == "keep this file" for p in keep)
    print("Clean installation, upgrade, backup, system checks, sound bank and user data passed.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("--deb-launcher", type=Path, help="Compare and test the installed .deb payload")
    parser.add_argument("--checksums-only", action="store_true")
    args = parser.parse_args()
    check(args.artifacts)
    if not args.checksums_only:
        with tempfile.TemporaryDirectory(prefix="Scorework QA ") as tmp:
            exercise(args.artifacts.resolve(), Path(tmp), args.deb_launcher)
