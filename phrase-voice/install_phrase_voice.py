"""Install the optional local English phrase voice for Scorework.

Run with Python 3.11 on Linux or Windows and the existing Scorework music environment.
Uses public, pinned files only. No package setup hooks or imported model code
are run by this installer. Reopen Scorework after installation.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
APP = (Path(os.environ["LOCALAPPDATA"]) / "Scorework" if WINDOWS
       else Path.home() / ".local/share/scorework")
CURL = str(Path(os.environ["SystemRoot"]) / "System32/curl.exe") if WINDOWS else "curl"
REPO = "https://raw.githubusercontent.com/ASLP-lab/YingMusic-Singer-Plus/baa409c2e7e5e775f09b4e92a220808f4827d2cc/"
WEIGHTS = "https://huggingface.co/ASLP-lab/YingMusic-Singer-Plus/resolve/9b3f444f2bccd77fbc03e32eb7c334fc96040b8d/model.safetensors"
FOLDER = "YingMusic-Singer-Plus"


def fetch(url, path, digest, local=None):
    if not url.startswith((REPO, WEIGHTS, "https://files.pythonhosted.org/packages/")):
        raise ValueError("Unexpected dependency address")
    path.parent.mkdir(exist_ok=True, parents=True)
    if local is not None:
        shutil.copyfile(local, path)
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
                str(path),
                url,
            ],
            check=True,
        )
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("Verification failed for " + path.name)


def stage(target, cache=None):
    files = json.loads((HERE / "phrase-voice.json").read_text())
    target = target.expanduser().resolve()
    if not target.is_dir():
        raise FileNotFoundError(
            "Choose Scorework’s existing models/performance directory."
        )
    destination = target / FOLDER
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(
            "A phrase voice is already installed. No files were replaced."
        )
    print("Preparing the local runtime.", flush=True)
    with tempfile.TemporaryDirectory(dir=target, prefix=".phrase-") as work:
        new = Path(work) / FOLDER
        for name, digest in files["code"].items():
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError("Invalid source name")
            path = new / "runtime" / name
            fetch(
                REPO + name,
                path,
                digest,
                (cache / "ying-src" / name) if cache else None,
            )
            if name.endswith("/utils/common.py"):
                text = (
                    path.read_text()
                    .replace("import jieba\n", "")
                    .replace("from pypinyin import Style, lazy_pinyin\n", "")
                )
                path.write_text(text, encoding="utf-8", newline="\n")
            if name.endswith("/melody/Gconform.py"):
                text = path.read_text().replace(
                    "        with torch.backends.cuda.sdp_kernel(enable_math=False):\n            out = F.scaled_dot_product_attention",
                    "        out = F.scaled_dot_product_attention",
                )
                path.write_text(text, encoding="utf-8", newline="\n")
        for url, digest in files["wheels"]:
            name = url.rsplit("/", 1)[1]
            if not name.endswith("-none-any.whl"):
                raise ValueError("Only pure Python libraries are supported.")
            wheel = Path(work) / name
            fetch(url, wheel, digest, (cache / "wheels" / name) if cache else None)
            with zipfile.ZipFile(wheel) as z:
                for file in z.infolist():
                    if file.is_dir():
                        continue
                    rel = Path(file.filename)
                    if (
                        rel.is_absolute()
                        or ".." in rel.parts
                        or rel.suffix == ".pth"
                        or file.file_size > 2_000_000
                        or not (
                            rel.parts[0] == name.split("-")[0]
                            or rel.parts[0].endswith(".dist-info")
                        )
                    ):
                        raise ValueError("Unexpected wheel entry")
                    out = new / "packages" / rel
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with out.open("xb") as h:
                        h.write(z.read(file))
        print("Verifying 2.91 GB of singer weights.", flush=True)
        fetch(
            WEIGHTS,
            new / "model.safetensors",
            files["weights"],
            (cache / "ying/model.safetensors") if cache else None,
        )
        for f in ("Notice.txt", "YingMusic-LICENSE", "LICENSE-STABILITY"):
            shutil.copyfile(HERE / f, new / f)
        for py in new.rglob("*.py"):
            compile(py.read_bytes(), str(py), "exec")
        (new / "installed.json").write_text(
            json.dumps({"version": 1, "weights": files["weights"]})
        )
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
        help="Use previously downloaded files and make no network requests.",
    )
    args = cli.parse_args()
    stage(args.target, args.cache)
