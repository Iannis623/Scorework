#!/usr/bin/env python3
"""Prepare or verify a Windows installation cache using Python 3 and curl."""

import argparse
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Scorework"))
import model_store
import windows_setup
import worker_setup


def downloads(selected):
    locks = windows_setup.LOCK
    packs = model_store.catalog(windows=True)
    keys = model_store.plan(["playback", *selected])
    groups = ["tools", "worker", "song"]
    items = [locks["python"]]
    for key in keys:
        pack = packs[key]
        if "installer" in pack:
            raise ValueError(f"{key} uses a separate installer. See CONTRIBUTING.md.")
        if "libraries" in pack:
            groups.append(Path(pack["libraries"]).stem)
    for group in groups:
        items.extend(locks[group])
    for key in keys:
        items.extend(packs[key]["sources"])
    return keys, {item["sha256"]: item for item in items}


def verify(folder, items):
    missing = {}
    for digest, item in items.items():
        file = folder / digest
        if file.is_symlink() or (file.exists() and not file.is_file()):
            raise ValueError(f"Unexpected cache entry at {file}")
        if not file.exists():
            missing[digest] = item
        elif file.stat().st_size != item["bytes"] or worker_setup.digest(file) != digest:
            raise ValueError(f"Verification failed. Existing file left intact at {file}")
    return missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Cache directory outside the source checkout")
    parser.add_argument("--models", default="", help="Optional comma-separated catalog packs")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--plan", action="store_true", help="Show sizes and terms without writing")
    action.add_argument("--check", action="store_true", help="Check all files without downloading")
    args = parser.parse_args()
    folder = args.folder.expanduser().absolute()
    if folder.resolve().is_relative_to(ROOT) or folder.is_symlink():
        parser.error("Choose a separate folder outside the source tree.")
    try:
        selected = [k.strip() for k in args.models.split(",") if k.strip()]
        keys, items = downloads(selected)
        packs = model_store.catalog(windows=True)
        for key in keys:
            print(key, "·", packs[key]["license"], "·", packs[key]["terms"])
        print("Windows x64 ·", len(items), "archives ·",
              model_store.size_text(sum(i["bytes"] for i in items.values())))
        if args.plan:
            return 0
        missing = verify(folder, items)
        if args.check and missing:
            raise ValueError(f"Missing {len(missing)} archives. First digest {next(iter(missing))}")
        if missing:
            with worker_setup.lock(folder):
                for n, (digest, item) in enumerate(missing.items(), 1):
                    target = folder / digest
                    if target.exists() or target.is_symlink():
                        raise FileExistsError(f"Cache changed while downloading. Recheck {target}")
                    print(f"{n}/{len(missing)}  {item['url'].rsplit('/', 1)[-1]}", flush=True)
                    with tempfile.TemporaryDirectory(dir=folder) as tmp:
                        blob = Path(tmp) / "download"
                        worker_setup.download(item["url"], blob, digest, item["bytes"])
                        blob.rename(target)
        print(f"Verified Windows cache in {folder}")
        return 0
    except (OSError, ValueError, RuntimeError) as err:
        print(err, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
