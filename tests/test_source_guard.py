"""Use a throwaway Git index to check that private files stay out of source."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]


def verify_index(base):
    checker = base / "tools/check_source.py"
    checker.parent.mkdir()
    shutil.copyfile(ROOT / "tools/check_source.py", checker)
    shutil.copyfile(ROOT / ".gitignore", base / ".gitignore")
    # Never inherit an explicitly selected index or working tree.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def run(*cmd, success=True):
        out = subprocess.run(
            cmd, cwd=base, env=env, text=True, check=False, capture_output=True, timeout=15
        )
        assert out.returncode == (0 if success else 1), (cmd, out.stdout, out.stderr)
        return out.stderr

    run("git", "init", "-q")
    (base / "app.py").write_text("print('synthetic')\n")
    (base / "ignored.wav").write_bytes(b"RIFF")
    run("git", "add", "--", ".gitignore", "app.py")
    run("git", "check-ignore", "ignored.wav")
    run("git", "check-ignore", "Setup files/installation", "python.exe", "SDL2.dll")
    run(sys.executable, checker)
    (base / "note.md").write_text("hf_" + "Z" * 36)
    (base / "path.txt").write_text("/" + "home/" + "sample/Documents/")
    (base / "windows.txt").write_text("D:" + r"\Users\Test Account\Music\input.wav")
    (base / "Lyrics.txt").write_text("example")
    (base / "link").symlink_to(base / "app.py")
    with (base / "too-big.json").open("wb") as file:
        file.truncate(3 * 1024**2)
    (base / "broken.py").write_text("if 1")
    (base / "binary.md").write_bytes(b"unexpected\0bytes")
    run(
        "git",
        "add",
        "--force",
        "--",
        "ignored.wav",
        "link",
        "note.md",
        "Lyrics.txt",
        "too-big.json",
        "broken.py",
        "binary.md",
        "path.txt",
        "windows.txt",
    )
    # The scanner must inspect the staged versions, including a credential
    # that the developer has since removed from the working directory.
    (base / "note.md").write_text("public")
    err = run(sys.executable, checker, success=False)
    for name in (
        "ignored.wav",
        "link",
        "note.md",
        "Lyrics.txt",
        "too-big.json",
        "broken.py",
        "binary.md",
        "path.txt",
        "windows.txt",
    ):
        assert repr(name) in err, err
    assert "Z" * 36 not in err


def documentation():
    for doc in [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), ROOT / "Scorework/Guide.md"]:
        prose = re.sub(r"\x60[^\x60]*\x60", "", doc.read_text())
        for href in re.findall(r"\]\(([^)]+)\)", prose):
            if href.startswith(("https://", "http://", "#")):
                continue
            target = (doc.parent / unquote(href.split("#", 1)[0])).resolve()
            assert target.is_relative_to(ROOT) and target.exists(), (doc.name, href)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        verify_index(Path(tmp))
    documentation()
    print("Staged-file checks, private data protection and local documentation links passed")
