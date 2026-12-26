#!/usr/bin/python3 -I
"""Install or check Scorework for the current desktop user."""

import argparse
from contextlib import ExitStack
import errno
import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
import model_store as store
import model_removal
import requirements_check as check
import worker_setup as worker
import platform_support as host
import releases

ROOT = host.app_dir()
SOURCE = HERE.parent
VERSION = releases.VERSION


def output(text):
    print(text, flush=True)


def report(data):
    output(check.summary(data))
    for k, row in data["system"].items():
        if not row["ok"]:
            severity = "Needed" if row["required"] else "Optional"
            output(f"{severity} · {k} · {row['feature']} · {row['fix']}")
    for issue in data["worker"]:
        output(issue)
    for k, (title, _, _) in store.WORKFLOWS.items():
        required = store.plan([k])
        state = (
            "ready" if all(data["models"][n]["state"] == "ready" for n in required) else "optional"
        )
        output(f"{k:<12} {state:<11} {'workflow':>10}   {title}")
    for k, row in data["models"].items():
        pack = store.CATALOG[k]
        source = " · external" if row["external"] else ""
        output(
            f"{k:<12} {row['state']:<11} {store.size_text(row['size']):>10}   {pack['title']}{source}"
        )
        if row["state"] in ("incomplete", "blocked"):
            for issue in row["issues"][:3]:
                output("  " + issue)


def parse_keys(text):
    keys = [k.strip() for k in text.split(",") if k.strip()]
    if not keys:
        raise ValueError("Select one or more packs. Use --list to see all names.")
    return store.plan(keys)


def display_plan(root, keys):
    count = 0
    if "song" in keys:
        for issue in check.song_issues().values():
            output("Warning · " + issue)
    for key in keys:
        item = store.inspect_pack(root, key)
        pack = store.CATALOG[key]
        if item["state"] != "ready":
            count += item["size"]
        output(f"{key} · {pack['title']} · {item['state']} · {store.size_text(item['size'])}")
        output(f"  {pack['license']}  {pack['terms']}")
    output(
        "Estimated additional model data: "
        + store.size_text(count)
        + " (allow space for temporary files)."
    )


def _copy_sources(folder):
    # Explicit file types keep recordings, experiments and local data out of updates.
    for src in HERE.iterdir():
        if src.is_file() and (
            src.name == "scorework" or src.suffix in {".py", ".md", ".txt", ".desktop", ".svg"}
        ):
            shutil.copyfile(src, folder / src.name)
    for name in ["rvc_core", "setup"]:
        src = HERE / name
        for f in src.rglob("*"):
            if f.is_file() and (f.name == "LICENSE" or f.suffix in {".json", ".txt", ".py"}):
                dest = folder / f.relative_to(HERE)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest)
    for name in ("phrase-voice", "lyric-reader", "vocal-tools"):
        for f in (SOURCE / name).iterdir():
            if f.is_file() and (
                f.name.startswith("LICENSE")
                or f.name.endswith("-LICENSE")
                or f.suffix in {".py", ".json", ".txt"}
            ):
                dest = folder / "setup" / name / f.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest)
    for name in ("LICENSE", "THIRD_PARTY.md", "docs/INSTALL.md", "docs/WINDOWS.md"):
        if (SOURCE / name).is_file():
            shutil.copyfile(SOURCE / name, folder / Path(name).name)
    for executable in ("scorework", "setup_cli.py"):
        (folder / executable).chmod(0o755)
    for path in [folder / "scorework", *folder.rglob("*.py")]:
        compile(path.read_bytes(), str(path), "exec")
    # Generate the original demo locally so new users can try the base installation.
    demo = runpy.run_path(str(SOURCE / "examples/demo.py"))
    examples = folder / "examples"
    examples.mkdir()
    demo["melody_wav"](examples / "Daybreak.wav")
    (examples / "Daybreak.mid").write_bytes(demo["midi"]())


def _desktop(home, template):
    exe = str(home / ".local/bin/scorework")
    if any(c in exe for c in "\n\r\x00"):
        raise ValueError("Unsupported characters in the install path.")
    if not all(c.isalnum() or c in "/._-" for c in exe):
        for char in ("\\", '"', "$", "`"):
            exe = exe.replace(char, "\\" + char)
        exe = '"' + exe.replace("%", "%%").replace("\\", "\\\\") + '"'
    icon = str(home / ".local/share/scorework/app/scorework.svg").replace("\\", "\\\\")
    return template.replace("Exec=scorework %F", f"Exec={exe} %F").replace(
        "Icon=scorework\n", f"Icon={icon}\n"
    )


def deploy(root):
    """Update app files only. Keep the previous working tree available for rollback."""
    app = store.safe(root, "app")
    if host.WINDOWS:
        import windows_setup

        bin_dir = root
        menu = store.safe(root, "Scorework.cmd")
        desired = (SOURCE / "Scorework.cmd").read_text(encoding="ascii")
        links = {}
    else:
        home = root.parents[2]
        bin_dir = home / ".local/bin"
        menu = home / ".local/share/applications/scorework.desktop"
        desired = _desktop(home, (HERE / "scorework.desktop").read_text())
        links = {"scorework": app / "scorework", "scorework-models": app / "setup_cli.py"}
    if app.exists() and not (app / "scorework").is_file():
        raise FileExistsError(f"Unrecognized installation at {app}. No application files replaced.")
    for name, target in links.items():
        link = bin_dir / name
        if link.is_symlink() and link.resolve() == target.resolve():
            continue
        if link.is_symlink() or link.exists():
            raise FileExistsError(f"Existing launcher left untouched: {link}")
    if menu.is_symlink() or (menu.exists() and menu.read_text() != desired):
        raise FileExistsError(f"Custom desktop entry left untouched: {menu}")
    bin_dir.mkdir(parents=True, exist_ok=True)
    menu.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    with tempfile.TemporaryDirectory(dir=root, prefix=".app-") as tmp:
        stage = Path(tmp) / "app"
        stage.mkdir()
        _copy_sources(stage)
        if app.is_dir():
            paths = [p.relative_to(stage) for p in stage.rglob("*") if p.is_file()]
            same = all(
                (app / x).is_file() and (app / x).read_bytes() == (stage / x).read_bytes()
                for x in paths
            ) and all(os.access(app / tool, os.X_OK) for tool in ("scorework", "setup_cli.py"))
            if same:
                stage = None
            else:
                backups = store.safe(root, "backups")
                backups.mkdir(exist_ok=True)
                backup = Path(tempfile.mkdtemp(dir=backups, prefix="before-update-")) / "app"
                app.rename(backup)
        created = []
        try:
            if stage:
                stage.rename(app)
            for name, target in links.items():
                link = bin_dir / name
                if not link.is_symlink():
                    link.symlink_to(os.path.relpath(target, bin_dir))
                    created.append(link)
            if not menu.exists():
                with menu.open("x") as f:
                    created.append(menu)
                    f.write(desired)
        except BaseException:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            if stage and app.exists():
                app.rename(stage)
            if backup:
                backup.rename(app)
            raise
    if backup:
        output(f"Previous application saved at {backup}")
    if host.WINDOWS:
        windows_setup.shortcut(root, output)
    output(f"Scorework {VERSION} · {bin_dir / ('Scorework.cmd' if host.WINDOWS else 'scorework')}")


def include_playback(root):
    """Provide playback on first install and repair, respect removal on updates."""
    if not (root / "app/scorework").is_file():
        return True
    playback = store.inspect_pack(root, "playback")
    return playback["managed"] or playback["state"] != "missing"


def release_install(root, args):
    """Same transaction for first install, repair and in-app release upgrades."""
    if not host.WINDOWS and os.geteuid() == 0:
        raise RuntimeError("Run Scorework setup as your desktop user. Only system packages need root.")
    with releases.desktop_lock(root, installing=True), worker.lock(root):
        if releases.installed_version(root) > releases.parts(VERSION):
            raise RuntimeError("A newer Scorework version is installed. Open it from the application menu.")
        env = store.safe(root, "env")
        # A standalone Windows bootstrap runs outside env so a changed runtime can be moved.
        if host.WINDOWS:
            marker = env / "scorework.sha256"
            rebuild = env.exists() and (
                not marker.is_file() or marker.read_text(encoding="ascii").strip()
                != worker.digest(worker.LOCKS / "windows.json")
            )
        else:
            old = root / "app/setup"
            rebuild = env.exists() and any(
                not (old / filename).is_file()
                or worker.digest(old / filename) != worker.digest(worker.LOCKS / filename)
                for filename in ("worker.txt", "song.txt")
            )
        if env.exists() and not host.interpreter(root).is_file():
            if not (root / "app/scorework").is_file():
                raise RuntimeError(f"Unrecognized runtime folder left untouched: {env}")
            rebuild = True
        if rebuild:
            output("Preparing an updated audio runtime. Your installed models will be kept.")

        def finish():
            issues = check.runtime(root)
            if issues:
                raise RuntimeError(" ".join(issues))
            if include_playback(root):
                output("Checking the playback bank…")
                store.install(root, "playback", offline=args.offline, cache=args.cache, log=output)
            else:
                output("Leaving Score playback uninstalled. Add it later from Models.")
            output("Installing the desktop application…")
            deploy(root)

        worker.prepare(root, offline=args.offline, cache=args.cache, rebuild=rebuild, finish=finish)
    output(f"Scorework {VERSION} is ready.")
    return 0


def test_env(offline, cache=None):
    if not (SOURCE / "tests/run_all.py").is_file():
        raise RuntimeError(f"Run {host.INSTALL} --test in a source checkout.")
    if host.WINDOWS:
        import windows_setup

        return windows_setup.test_environment(SOURCE, offline, cache)
    env = worker.cache_dir() / ("tests-" + worker.digest(worker.LOCKS / "test.txt")[:16])
    with worker.lock(env):
        py = worker.prepare(env, tests=True, offline=offline)
    return subprocess.call(
        [
            "/usr/bin/python3",
            "-I",
            "-B",
            SOURCE / "tests/run_all.py",
            "--suite",
            "core",
            "--worker",
            py,
        ]
    )


def parse(argv, from_source):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", action="version", version=VERSION)
    action = cli.add_mutually_exclusive_group()
    action.add_argument(
        "--doctor",
        action="store_true",
        help="Check system and worker, then list model availability",
    )
    action.add_argument(
        "--list", action="store_true", help="Show the local inventory without loading packages"
    )
    action.add_argument(
        "--verify",
        metavar="PACKS",
        help="Check SHA-256 for comma-separated packs, or all installed packs with 'all'",
    )
    action.add_argument(
        "--repair", choices=list(store.CATALOG), metavar="PACK",
        help="Verify and repair one pack, keeping replaced files in repair-backups",
    )
    action.add_argument(
        "--retire",
        choices=list(store.CATALOG),
        help="Move an installer-managed pack aside, keeping a recoverable copy",
    )
    action.add_argument(
        "--restore",
        choices=list(store.CATALOG),
        help="Verify and restore the most recent saved copy of a managed pack offline",
    )
    for option, target in (("--remove", "installed pack"), ("--remove-saved", "latest saved copy")):
        action.add_argument(
            option, choices=list(store.CATALOG), metavar="PACK",
            help=f"Permanently delete the {target}. Preview with --dry-run or confirm with --yes",
        )
    cli.add_argument("--yes", action="store_true", help="Confirm a single model removal")
    cli.add_argument("--expect-files", help=argparse.SUPPRESS)
    if from_source:
        action.add_argument(
            "--release", action="store_true",
            help="Install or upgrade from a release, keeping existing models and newer versions",
        )
        action.add_argument(
            "--app-only",
            action="store_true",
            help="Update the application only, without network access",
        )
        action.add_argument(
            "--rebuild-worker",
            action="store_true",
            help="Stage a clean Python worker and keep a backup of the old one",
        )
        action.add_argument(
            "--test", action="store_true",
            help="Run isolated checks with the playback bank" if host.WINDOWS else
            "Prepare and run the isolated model-free checks",
        )
        if host.WINDOWS:
            cli.set_defaults(system=False)
        else:
            cli.add_argument(
                "--system",
                action="store_true",
                help="Also ask apt to install Linux system dependencies using sudo",
            )
        cli.add_argument(
            "--models-only", action="store_true", help="Only add the selected model packs"
        )
    else:
        cli.set_defaults(
            system=False, app_only=False, test=False, rebuild_worker=False, models_only=True,
            release=False,
        )
    cli.add_argument(
        "--models", metavar="PACKS", help="Comma-separated model packs. Run --list to see names."
    )
    cli.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview installation or removal without writing anything",
    )
    cli.add_argument(
        "--offline", action="store_true", help="Only use existing files and local caches"
    )
    cli.add_argument("--verify-progress", action="store_true", help=argparse.SUPPRESS)
    cli.add_argument("--wait-to-apply", action="store_true", help=argparse.SUPPRESS)
    cli.add_argument("--cache", type=Path, help="Local download directory keyed by SHA-256")
    cli.add_argument(
        "--json",
        action="store_true",
        help="Machine-readable output for --doctor, --list or --verify",
    )
    args = cli.parse_args(argv)
    removing = args.remove or args.remove_saved
    read = args.list or args.doctor or args.verify or args.repair or args.retire or args.restore or removing
    if removing and not (args.yes or args.dry_run):
        cli.error("Use --dry-run to review the removal, or --yes to confirm it.")
    if (args.yes or args.expect_files) and (not removing or args.dry_run):
        cli.error("Confirm only a single --remove or --remove-saved operation.")
    if args.verify_progress and not (args.verify and args.json):
        cli.error("--verify-progress requires --verify and --json")
    if args.wait_to_apply and not args.repair:
        cli.error("--wait-to-apply requires --repair")
    if args.json and not (args.list or args.doctor or args.verify):
        cli.error("--json requires --list, --doctor or --verify")
    if (args.models and (read or args.app_only or args.test or args.release)) or (
        args.system and (read or args.offline or args.app_only)
    ):
        cli.error("Use a separate command for each setup action.")
    if args.dry_run and ((read and not removing) or args.test or args.app_only):
        cli.error("--dry-run previews installation or removal only")
    if not from_source and not (read or args.models):
        args.list = True
    if args.rebuild_worker and args.models_only:
        cli.error("--rebuild-worker cannot be combined with --models-only")
    if from_source and args.models_only and not args.models:
        cli.error("Select packs with --models")
    return args


def run(args, from_source):
    root = ROOT
    host.configure(root)
    if args.list or args.doctor:
        status = check.report(root, detailed=args.doctor)
        if args.json:
            print(json.dumps(status, indent=2))
        else:
            report(status)
        return int(args.doctor and bool(check.failures(status)))
    if args.verify:
        keys = (
            parse_keys(args.verify)
            if args.verify != "all"
            else store.plan(
                [k for k, v in store.inventory(root).items() if v["state"] != "missing"]
            )
        )
        if not keys:
            raise RuntimeError("No packs installed. Use --list.")
        results = {}
        with ExitStack() as stack:
            # Do not publish a stale failure while another worker is replacing
            # weights. Read-only installations can still be checked in memory.
            persist = False
            try:
                stack.enter_context(worker.lock(root))
                persist = True
            except OSError as exc:
                if not isinstance(exc, PermissionError) and exc.errno != errno.EROFS:
                    raise
                print(
                    "Read-only model folder. Check results apply to this session.",
                    file=sys.stderr,
                    flush=True,
                )
            for number, key in enumerate(keys, 1):
                if args.verify_progress:
                    print(f"@scorework-verify {number} {len(keys)} {key}", file=sys.stderr, flush=True)
                if not args.json:
                    output("Verifying " + store.CATALOG[key]["title"] + "…")
                item = results[key] = store.inspect_pack(root, key, hashes=True)
                store.remember_verification(root, key, item["issues"], persist=persist)
                if not args.json:
                    output("; ".join(item["issues"][:3]) if item["issues"] else "Verified " + key)
        if args.json:
            print(json.dumps(results, indent=2))
        return int(any(item["issues"] for item in results.values()))
    if args.remove or args.remove_saved:
        key, saved = args.remove or args.remove_saved, bool(args.remove_saved)
        if args.dry_run:
            plan = model_removal.preview(root, key, saved=saved)
            what = "saved copy" if saved else "installed pack"
            output(f"Would remove the {what} of {store.CATALOG[key]['title']} "
                   f"(about {store.size_text(plan.size)} of model files) from {plan.source}.")
            if not plan.managed:
                output("The older installation must pass verification before removal.")
            if store.library_folder(key):
                output("Unrecognized supporting libraries will be kept in the retired folder.")
            return 0
        with worker.lock(root):
            model_removal.remove(root, key, saved=saved, expected=args.expect_files, log=output)
        return 0
    if args.repair:
        def wait_for_desktop():
            # The GUI disables cancellation before acknowledging this line.
            # This also protects activation on Windows, where stopping the
            # process group can terminate Python without running a finally.
            output("@scorework-repair-ready")
            if sys.stdin.readline().strip() != "apply":
                raise RuntimeError("Repair stopped before applying changes.")

        with worker.lock(root):
            store.repair(
                root, args.repair, offline=args.offline, cache=args.cache, log=output,
                before_apply=wait_for_desktop if args.wait_to_apply else None,
            )
        return 0
    if args.retire:
        with worker.lock(root):
            output("Moved to " + str(store.retire(root, args.retire)))
        return 0
    if args.restore:
        with worker.lock(root):
            output("Verifying saved copy…")
            store.restore(root, args.restore)
            output("Restored " + store.CATALOG[args.restore]["title"])
        return 0
    keys = [] if args.app_only or args.test else parse_keys(args.models or "playback")
    if not (args.models_only or args.app_only or args.test):
        keys = store.plan(["playback", *keys])
    if args.release and not include_playback(root):
        keys = []
    if keys:
        display_plan(root, keys)
    if args.dry_run:
        if not args.models_only:
            output(f"Would set up the private worker and desktop app under {root}.")
        if args.system:
            output("Would ask apt to install " + " ".join(check.PACKAGES))
        return 0
    if args.system:
        if not shutil.which("apt-get") or not shutil.which("sudo"):
            raise RuntimeError(
                "Install the system packages from docs/INSTALL.md with your package manager."
            )
        subprocess.run(["sudo", "apt-get", "install", *check.PACKAGES], check=True)
    if args.test:
        return test_env(args.offline, args.cache)
    if not args.models_only and not args.app_only:
        missing = [k for k, v in check.system(bootstrap=True).items() if v["required"] and not v["ok"]]
        if missing:
            if host.WINDOWS:
                raise RuntimeError("Use Windows 10 or 11 x64. See docs/WINDOWS.md.")
            raise RuntimeError(
                "Missing " + ", ".join(missing) + ". See docs/INSTALL.md or use ./install --system."
            )
    if args.release:
        return release_install(root, args)
    with worker.lock(root):
        if not args.models_only:
            if not args.app_only:
                worker.prepare(root, offline=args.offline, rebuild=args.rebuild_worker, cache=args.cache)
                issues = check.runtime(root)
                if issues:
                    raise RuntimeError(" ".join(issues))
            deploy(root)
        elif not host.interpreter(root).is_file():
            raise RuntimeError(f"Install the worker first with {host.INSTALL}.")
        for key in keys:
            store.install(root, key, offline=args.offline, cache=args.cache, log=output)
    if not args.models_only:
        if host.WINDOWS:
            output("Open Scorework from Start or double-click Scorework.cmd.")
        else:
            output("Open Scorework from your application menu or run ~/.local/bin/scorework.")
    return 0


def main(argv=None, *, from_source=False):
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        if host.WINDOWS and not from_source:
            import windows_worker

            windows_worker.own_children()
        return run(parse(argv, from_source), from_source)
    except KeyboardInterrupt:
        output("Setup cancelled.")
        return 130
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
        tarfile.TarError,
        zipfile.BadZipFile,
    ) as err:
        print(f"Setup could not finish. {err}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
