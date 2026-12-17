"""Install optional pronunciation recognition and local speech for Scorework.

Run with Python 3.11 on Linux x86_64. Uses HTTPS and pinned SHA256 hashes.
Already installed models are never overwritten.
"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
PROJECTS = {
    "WordPhones": "vksbhandary/pronunciation-en",
    "Qwen3-TTS-12Hz-0.6B-Base": "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
}


def fetch(url, path, digest, source=None):
    if not url.startswith(
        ("https://huggingface.co/", "https://files.pythonhosted.org/packages/")
    ):
        raise ValueError("Unexpected model location.")
    path.parent.mkdir(parents=True, exist_ok=True)
    if source is not None:
        shutil.copyfile(source, path)
    else:
        subprocess.run(
            [
                "curl",
                "-q",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "-fsSL",
                "--retry",
                "3",
                "--max-time",
                "2400",
                "-o",
                str(path),
                url,
            ],
            check=True,
        )
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("File verification failed for " + path.name)


def checked(name, parent):
    path = parent / name
    if (
        not path.resolve().is_relative_to(parent.resolve())
        or path.is_symlink()
        or ".." in Path(name).parts
    ):
        raise ValueError("Unexpected file name.")
    return path


def install(target, name, source=None, wheels=None):
    versions = json.loads((HERE / "versions.json").read_text())
    spec = versions[name]
    if spec["repository"] != PROJECTS[name]:
        raise ValueError("Unexpected repository.")
    dest = target / name
    if dest.exists() or dest.is_symlink():
        if (
            not dest.is_symlink()
            and (dest / "installed.json").is_file()
            and json.loads((dest / "installed.json").read_text()) == spec
        ):
            print("Already installed", name)
            return
        raise FileExistsError(
            "The destination already exists. No model files were changed."
        )
    target.mkdir(exist_ok=True, parents=True)
    url = (
        "https://huggingface.co/"
        + PROJECTS[name]
        + "/resolve/"
        + spec["revision"]
        + "/"
    )
    with tempfile.TemporaryDirectory(dir=target, prefix=".voice-") as tmp:
        stage = Path(tmp) / "stage"
        for filename, digest in spec["files"].items():
            print("Verifying", filename, flush=True)
            fetch(
                url + filename,
                checked(filename, stage),
                digest,
                source / filename if source else None,
            )
        for filename, (url, digest) in spec["wheels"].items():
            wheel = checked(filename, Path(tmp))
            fetch(url, wheel, digest, wheels / filename if wheels else None)
            package = filename.split("-")[0]
            with zipfile.ZipFile(wheel) as z:
                for item in z.infolist():
                    if item.is_dir():
                        continue
                    p = Path(item.filename)
                    if (
                        (
                            p.parts[0] != package
                            and not p.parts[0].endswith(".dist-info")
                        )
                        or p.suffix == ".pth"
                        or item.file_size > 35000000
                    ):
                        raise ValueError("Unexpected Python package member.")
                    output = checked(p, stage / "packages")
                    output.parent.mkdir(exist_ok=True, parents=True)
                    output.write_bytes(z.read(item))
        (stage / "installed.json").write_text(json.dumps(spec, indent=2))
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(dest)
        stage.rename(dest)
        print("Installed", name)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument(
        "--target",
        type=Path,
        default=Path.home() / ".local/share/scorework/models/performance",
    )
    args.add_argument(
        "--speech",
        action="store_true",
        help="Include Qwen3-TTS Base 0.6B and its private libraries.",
    )
    args.add_argument(
        "--cache",
        type=Path,
        help="Use pre-downloaded model files from this local staging folder.",
    )
    args.add_argument("--speech-only", action="store_true", help="Install only the speech pack.")
    opts = args.parse_args()
    base = opts.cache
    if not opts.speech_only:
        install(opts.target, "WordPhones", base / "asr/mdd" if base else None)
    if opts.speech or opts.speech_only:
        install(
            opts.target,
            "Qwen3-TTS-12Hz-0.6B-Base",
            base / "asr/tts06" if base else None,
            base / "tts/wheels" if base else None,
        )
