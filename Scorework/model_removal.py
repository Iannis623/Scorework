"""Preview and remove a single local model, independently of any saved copy."""

import hashlib
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

import model_store as store
import worker_setup as worker


@dataclass(frozen=True)
class Removal:
    source: Path
    receipt: Path
    files: tuple
    size: int
    managed: bool
    token: str


def preview(root, key, *, saved=False):
    """Rebuild the allowlist from the shipped catalog, never from a receipt."""
    if key not in store.CATALOG:
        raise ValueError("Choose one model pack to remove.")
    if saved:
        source = store.saved_pack(root, key)
        if source is None:
            raise RuntimeError("No matching saved copy found. Refresh the list of models.")
        receipt = store.safe(source, "receipt.json")
    else:
        source = store.safe(root, "models")
        if store.location(root, key) != source:
            raise RuntimeError("Scorework leaves standalone installations in place.")
        used = store.dependents(key, store.inventory(root))
        if used:
            raise RuntimeError("Remove these packs first. They still need this model.\n\n"
                               + "\n".join(store.CATALOG[k]["title"] for k in used))
        receipt = store.safe(root, f"receipts/{key}.json")
    managed = receipt.exists()
    if saved and not managed:
        raise RuntimeError("The saved copy changed. Refresh the list of models.")
    fingerprint = hashlib.sha256(str(source).encode("utf-8"))
    if managed:
        store.read_receipt(receipt, key)
        fingerprint.update(repr(store._identity(receipt.stat())).encode())
    files, size = [], 0
    for name in store.CATALOG[key]["files"]:
        path = store.safe(source, name)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Expected a regular model file at {path}")
        files.append(name)
        if info.st_nlink == 1:
            size += info.st_size
        fingerprint.update(repr((name, store._identity(info))).encode())
    if not managed and (not files or len(files) != len(store.CATALOG[key]["files"])):
        raise RuntimeError(
            "This installation has no receipt and is incomplete. "
            "Open its folder to check the files manually."
        )
    return Removal(source, receipt, tuple(files), size, managed, fingerprint.hexdigest())


def _prune(base, paths):
    """Remove only empty parent directories. Leave unrelated files where they are."""
    parents = {p for f in paths for p in f.parents if p != base and p.is_relative_to(base)}
    for parent in sorted(parents, reverse=True):
        try:
            parent.rmdir()
        except OSError:
            pass


def remove(root, key, *, saved=False, expected=None, log=print):
    """Run under the setup lock. Validate and stage the entire change before unlinking."""
    plan = preview(root, key, saved=saved)
    if expected is not None and expected != plan.token:
        raise RuntimeError("The files changed. Check the refreshed list and try again.")
    source = plan.source
    if plan.managed:
        record = store.read_receipt(plan.receipt, key)
    else:
        record = {}
        log("Verifying this older installation against the catalog…")
        for name in plan.files:
            path = store.safe(source, name)
            size, digest = store.CATALOG[key]["files"][name]
            if path.stat().st_size != size or worker.digest(path) != digest:
                raise ValueError(f"Unrecognized file. Nothing removed. Check {path}")

    # Older installs have no fingerprint for bundled Python libraries. Preserve
    # those helpers outside the install path so a fresh install remains possible.
    libraries = store.library_files(source, key)
    known = bool(libraries and record.get("libraries")
                 and store.library_stamp(source, libraries) == record["libraries"])
    names = list(plan.files)
    if known:
        names.extend(p.relative_to(source).as_posix() for p in libraries)
    if preview(root, key, saved=saved).token != plan.token:
        raise RuntimeError("The model changed during verification. Try again.")

    destination = source
    if not saved:
        archive = store.safe(root, "retired")
        archive.mkdir(exist_ok=True)
        destination = Path(tempfile.mkdtemp(dir=archive, prefix=key + "-"))
        moves = list(plan.files)
        folder = store.library_folder(key)
        if folder and (source / folder).exists():
            moves = [n for n in moves if not Path(n).is_relative_to(folder)] + [folder]
        try:
            store._place(source, destination, moves)
            if plan.managed:
                try:
                    plan.receipt.rename(destination / "receipt.json")
                except BaseException:
                    store._place(destination, source, moves)
                    raise
        except BaseException:
            _prune(destination, [destination / n for n in moves])
            if not any(destination.iterdir()):
                destination.rmdir()
            raise
        _prune(source, [source / n for n in store.CATALOG[key]["files"]])

    try:
        targets = [store.safe(destination, name) for name in names]
        for path in targets:
            path.unlink()
        if plan.managed:
            store.safe(destination, "receipt.json").unlink()
        _prune(destination, targets)
        if any(destination.iterdir()):
            log(f"Kept other files in {destination}")
        else:
            destination.rmdir()
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Some files could not be removed. Check {destination}. {exc}") from exc
    label = "saved copy of " if saved else ""
    log("Removed " + label + store.CATALOG[key]["title"] + ".")
