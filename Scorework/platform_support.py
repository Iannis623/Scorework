"""Shared desktop, worker and installer paths. Standard library only."""

import os
import re
import signal
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
INSTALL = "Install.cmd" if WINDOWS else "./install"


def app_dir():
    if WINDOWS:
        local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
        return Path(local) / "Scorework"
    return Path.home() / ".local/share/scorework"


def cache_dir():
    if WINDOWS:
        return app_dir() / "cache"
    return Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "scorework"


def interpreter(root):
    return Path(root) / ("env/python.exe" if WINDOWS else "env/bin/python")


def site_packages(root):
    return Path(root) / ("env/Lib/site-packages" if WINDOWS else "env/lib/python3.11/site-packages")


def executable(name):
    return name + ".exe" if WINDOWS else name


def media(name):
    return str(app_dir() / "env" / executable(name)) if WINDOWS else name


def playback_error(stderr):
    """Some ffplay builds clear the progress line even on successful exit."""
    message = bytes(stderr).decode("utf-8", errors="replace")
    return re.sub(r"\x1b\[[0-9;]*[Km]", "", message).strip()


def configure(root):
    """Keep bundled tools visible to this process and its own children only."""
    if WINDOWS:
        env = str(interpreter(root).parent)
        path = os.environ.get("PATH", "").split(os.pathsep)
        os.environ.update(
            PATH=os.pathsep.join([env, *(p for p in path if p and p != env)]),
            PYTHONUTF8="1",
            PYTHONNOUSERSITE="1",
            NoDefaultCurrentDirectoryInExePath="1",
        )


def lock_file(stream, *, wait, shared=False):
    """The OS releases this lock when the calling context closes the file."""
    if not WINDOWS:
        import fcntl

        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(stream, mode | (0 if wait else fcntl.LOCK_NB))
        return
    from windows_worker import lock_file as windows_lock

    windows_lock(stream, wait, shared=shared)


def start_group(process, program, args):
    """Start a Qt child with a process tree that can be cancelled together."""
    if WINDOWS:
        process.start(str(program), ["-X", "utf8", *args])
    else:
        process.start("/usr/bin/setsid", [str(program), *args])


def stop_group(process, *, force=False):
    pid = process.processId()
    if not pid:
        return
    if WINDOWS:
        # Windows console workers have no window to receive WM_CLOSE.
        # Their private Job Object closes with the process.
        process.kill()
        return
    try:
        os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        process.kill() if force else process.terminate()
