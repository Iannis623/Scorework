"""Discover local projects and validate sessions before changing the workspace."""

import json
import math
from pathlib import Path


def recent(value):
    try:
        paths = json.loads(value)
    except (ValueError, TypeError):
        return []
    if not isinstance(paths, list):
        return []
    return list(dict.fromkeys(p for p in paths if isinstance(p, str) and p and "\0" not in p))


def discover(folder, history=()):
    """Keep recent projects first, followed by other sessions in the save folder."""
    seen = {Path(p).absolute(): None for p in history}
    found = []
    try:
        for session in folder.glob("*/Session.json"):
            project = session.parent.absolute()
            if project.name.startswith(".") or project in seen:
                continue
            try:
                if session.is_file():
                    found.append((session.stat().st_mtime_ns, project))
            except OSError:
                continue
    except OSError:
        pass  # Recent projects can still be opened if this volume is offline.
    for _, project in sorted(found, reverse=True):
        seen[project] = None
    return list(seen)


def classify(paths, formats):
    extensions = {suffix.lstrip("*") for suffix in formats.split()}
    projects, music, skipped = [], [], []
    for raw in paths:
        path = Path(raw).absolute()
        try:
            if path.is_dir() and (path / "Session.json").is_file():
                projects.append(path)
            elif path.is_file() and path.name.casefold() == "session.json":
                projects.append(path.parent)
            elif path.is_file() and path.suffix.casefold() in extensions:
                music.append(path)
            else:
                skipped.append(path)
        except (OSError, ValueError):
            skipped.append(path)
    return list(dict.fromkeys(projects)), music, skipped


def read_session(folder, modes):
    data = json.loads((folder / "Session.json").read_bytes())
    options = data.get("options") if isinstance(data, dict) else None
    if not isinstance(options, dict) or options.get("mode") not in modes:
        raise ValueError("Missing or unknown workflow.")
    source = options.get("source")
    if not isinstance(source, str) or not source.strip() or "\0" in source:
        raise ValueError("Missing original filename.")
    if not isinstance(data.get("summary", {}), dict):
        raise ValueError("Invalid project summary.")
    warnings = data.get("warnings", [])
    if not isinstance(warnings, list) or not all(isinstance(s, str) for s in warnings):
        raise ValueError("Invalid project warnings.")
    return data, options


def check_number(name, value, integer):
    if (not isinstance(value, (int, float)) or not math.isfinite(value)
            or (integer and (not isinstance(value, int) or not -(2**31) <= value < 2**31))):
        raise ValueError(f"Invalid value for {name}.")
