"""Install the optional Qwen3 ASR reader for an existing Scorework installation.

Python 3.11 for x86-64 Linux or Windows. Fetches a pinned model and two pinned wheels.
The application itself only works with local files.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
APP = (Path(os.environ["LOCALAPPDATA"]) / "Scorework" if WINDOWS
       else Path.home() / ".local/share/scorework")
CURL = str(Path(os.environ["SystemRoot"]) / "System32/curl.exe") if WINDOWS else "curl"
PROJECT = "Qwen/Qwen3-ASR-1.7B-hf"
REVISION = "bcd2b5b7f32b480ab5790554cfa8347f246a14f3"
BASE = f"https://huggingface.co/{PROJECT}/resolve/{REVISION}/"


def fetch(url, dest, digest, local):
    if not url.startswith((BASE, "https://files.pythonhosted.org/packages/")):
        raise ValueError("Unexpected dependency address")
    if local is not None:
        shutil.copyfile(local, dest)
    else:
        subprocess.run(
            [
                CURL,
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
                "--max-time",
                "3600",
                "-o",
                str(dest),
                url,
            ],
            check=True,
        )
    with dest.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("Verification failed for " + dest.name)


def stage(target, cache=None):
    if platform.system() not in ("Linux", "Windows") or platform.machine() not in ("AMD64", "x86_64"):
        raise ValueError("This installer supports x86-64 Linux or Windows.")
    target = target.expanduser().resolve()
    destination = target / PROJECT.split("/")[-1]
    if not target.is_dir():
        raise FileNotFoundError(
            "Choose Scorework’s existing models/performance directory."
        )
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(
            "The second lyric reader already exists. No files were replaced."
        )
    spec = json.loads((HERE / "recognition.json").read_text())
    if WINDOWS:
        manifest = HERE.parent / "windows-models.json"
        if not manifest.is_file():
            manifest = HERE.parent / "Scorework/setup/windows-models.json"
        spec["wheels"]["tokenizers"] = json.loads(manifest.read_bytes())["tokenizers"]
    if spec["model"] != PROJECT or spec["revision"] != REVISION:
        raise ValueError("Unexpected model revision.")
    with tempfile.TemporaryDirectory(dir=target, prefix=".lyric-reader-") as work:
        new = Path(work) / destination.name
        model = new / "model"
        model.mkdir(parents=True)
        for package, data in spec["wheels"].items():
            wheel = data["name"]
            if (
                package not in ("transformers", "tokenizers")
                or Path(wheel).name != wheel
                or not wheel.endswith(".whl")
            ):
                raise ValueError("Unexpected library name.")
            store = Path(work) / wheel
            print("Verifying", wheel, flush=True)
            fetch(
                data["url"],
                store,
                data["sha256"],
                cache / "wheels" / wheel if cache else None,
            )
            with zipfile.ZipFile(store) as archive:
                for file in archive.infolist():
                    if file.is_dir():
                        continue
                    rel = Path(file.filename)
                    if (
                        rel.is_absolute()
                        or ".." in rel.parts
                        or rel.suffix == ".pth"
                        or file.file_size > 35_000_000
                        or (
                            rel.parts[0] != package
                            and not rel.parts[0].endswith(".dist-info")
                        )
                    ):
                        raise ValueError("Unexpected wheel entry.")
                    path = new / "packages" / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as f:
                        f.write(archive.read(file))
        for name, digest in spec["files"].items():
            if Path(name).name != name or Path(name).suffix not in (
                ".safetensors",
                ".md",
                ".jinja",
                ".json",
            ):
                raise ValueError("Unexpected model file.")
            print("Verifying", name, flush=True)
            fetch(
                BASE + name,
                model / name,
                digest,
                cache / "q3" / name if cache else None,
            )
        if WINDOWS:
            (new / "installed.json").write_bytes(json.dumps(spec, indent=2).encode())
        else:
            shutil.copyfile(HERE / "recognition.json", new / "installed.json")
        new.rename(destination)
    print("Installed and verified", destination)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--target",
        type=Path,
        default=APP / "models/performance",
    )
    cli.add_argument(
        "--cache",
        type=Path,
        help="Verify local downloads without any network requests.",
    )
    args = cli.parse_args()
    stage(args.target, args.cache)
