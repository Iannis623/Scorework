#!/usr/bin/env python3
"""Check the staged tree, including any files added with git add --force."""

import re
import subprocess as sp
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
MAX_SOURCE_BYTES = 2 * 1024 * 1024
# A small allowlist is practical for this source-only project. Reject audio,
# scores and weights regardless of capitalisation, extension or ignore rules.
TEXT = {".md", ".py", ".svg", ".desktop", ".txt", ".json", ".yml", ".yaml", ".toml"}
SPECIAL = {
    ".gitignore",
    ".gitattributes",
    "LICENSE",
    "install",
    "Install.cmd",
    "Scorework.cmd",
    "packaging/windows.nsi",
    "Scorework/scorework",
    "Scorework/rvc_core/LICENSE",
    "phrase-voice/LICENSE-STABILITY",
    "phrase-voice/YingMusic-LICENSE",
}
SCREENSHOTS = {
    "docs/images/sheet.png", "docs/images/models.png", "docs/images/mixer.png",
    "docs/images/pronunciation.png",
}
BLOCKED = {
    ".env",
    ".local-rvc",
    ".generated-phrases",
    ".piano",
    ".word-passes",
    ".word-previews",
    ".lyric-checks",
    "music",
    "outputs",
    "sessions",
    "word takes",
    "session.json",
    "words.json",
    "lyrics.txt",
    "lyric review.json",
    "vocal comparison.json",
    "song review.json",
    "mix report.json",
    "vocal cues.lrc",
    "arrangement.json",
    "performance.json",
    "models",
    "recordings",
    "work",
    "score edits",
    "generated",
    "history.json",
    "setup files",
    "settings.ini",
}
SENSITIVE = re.compile(
    rb"(?i)(?:/(?:home|Users)/[\w.-]+/|file:///(?:home|Users)/|"
    rb"[a-z]:[\\/]+users[\\/]+[^\\/\r\n]+[\\/]|"
    rb"-----BEGIN (?:OPENSSH |RSA |EC |DSA )?PRIVATE KEY-----|"
    rb"\b(?:gh[pousr]_[0-9A-Za-z]{30,}|github_pat_[0-9A-Za-z_]{40,}|"
    rb"hf_[0-9A-Za-z]{29,}|sk-(?:proj-)?[0-9A-Za-z_-]{40,})\b)"
)


def problem(name, mode, content):
    path = PurePosixPath(name)
    if mode not in ("100644", "100755"):
        return "unexpected link or mode"
    if BLOCKED.intersection(part.lower() for part in path.parts):
        return "local session or model path"
    if len(content) > MAX_SOURCE_BYTES:
        return "larger than the source-only limit"
    if SENSITIVE.search(content):
        return "looks like a personal path or a credential"
    if name in SCREENSHOTS and content.startswith(b"\x89PNG\r\n\x1a\n"):
        return
    if name not in SPECIAL and path.suffix not in TEXT:
        return "unexpected file type"
    if b"\0" in content:
        return "binary content"
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        return "not UTF-8"
    if path.suffix == ".py" or name in {"install", "Scorework/scorework"}:
        try:
            compile(text, name, "exec")
        except SyntaxError:
            return "invalid Python"
    if name in ("install", "Scorework/scorework", "Scorework/setup_cli.py") and mode != "100755":
        return "launcher must be executable"


def main():
    def git(*args):
        return sp.check_output(["git", *args], cwd=ROOT)

    rows = git("ls-files", "-s", "-z").split(b"\0")[:-1]
    if not rows:
        sys.exit("No files staged or tracked.")
    errors = 0
    for row in rows:
        meta, name = row.decode().split("\t", 1)
        mode, oid, stage = meta.split()
        if stage != "0":
            issue = "unmerged file"
        elif mode not in ("100644", "100755"):
            issue = "unexpected link or mode"
        elif int(git("cat-file", "-s", oid)) > MAX_SOURCE_BYTES:
            # Do not load a multi-gigabyte model into memory just to reject it.
            issue = "larger than the source-only limit"
        else:
            issue = problem(name, mode, git("cat-file", "blob", oid))
        if issue:
            print(f"{name!r} · {issue}", file=sys.stderr)
            errors += 1
    if errors:
        sys.exit(f"Review {errors} files before committing.")
    print(
        f"Checked {len(rows)} staged files for private data, unexpected binaries and Python syntax."
    )


if __name__ == "__main__":
    main()
