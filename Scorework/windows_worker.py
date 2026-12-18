"""Win32 worker lifetime, offline Python network guard and mixer pipe polling."""

import ctypes as c
from ctypes import wintypes as w
import errno
import msvcrt
import socket
import sys
import time

kernel = c.WinDLL("kernel32", use_last_error=True)
_job = None


def _function(name, result, *arguments):
    function = getattr(kernel, name)
    function.argtypes = arguments
    function.restype = result
    return function


class _Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t), ("internal_high", c.c_size_t),
        ("offset", w.DWORD), ("offset_high", w.DWORD), ("event", w.HANDLE),
    ]


def lock_file(stream, wait, *, shared=False):
    """Lock the first byte of a synchronous file, including an empty marker."""
    lock = _function(
        "LockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD,
        w.DWORD, w.DWORD, c.POINTER(_Overlapped),
    )
    # LOCKFILE_EXCLUSIVE_LOCK for writers, LOCKFILE_FAIL_IMMEDIATELY for nonblocking calls.
    flags = (0 if shared else 2) | (0 if wait else 1)
    position = _Overlapped()
    if not lock(msvcrt.get_osfhandle(stream.fileno()), flags, 0, 1, 0, c.byref(position)):
        code = c.get_last_error()
        if code == 33 and not wait:  # ERROR_LOCK_VIOLATION
            raise BlockingIOError("File already locked")
        raise c.WinError(code)


class _BasicLimits(c.Structure):
    _fields_ = [
        ("process_time", c.c_longlong),
        ("job_time", c.c_longlong),
        ("flags", w.DWORD),
        ("min_working_set", c.c_size_t),
        ("max_working_set", c.c_size_t),
        ("max_processes", w.DWORD),
        ("affinity", c.c_size_t),
        ("priority", w.DWORD),
        ("schedule", w.DWORD),
    ]


class _ExtendedLimits(c.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io_counters", c.c_ulonglong * 6),
        ("memory_limits_and_peaks", c.c_size_t * 4),
    ]


def own_children():
    """Put this worker and its descendants in a kill-on-close Job Object."""
    global _job
    if _job is not None:
        return
    create = _function("CreateJobObjectW", w.HANDLE, c.c_void_p, w.LPCWSTR)
    configure = _function(
        "SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD
    )
    assign = _function("AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
    current = _function("GetCurrentProcess", w.HANDLE)
    handle = create(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    limits = _ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not configure(handle, 9, c.byref(limits), c.sizeof(limits)) or not assign(handle, current()):
        code = c.get_last_error()
        _function("CloseHandle", w.BOOL, w.HANDLE)(handle)
        raise c.WinError(code)
    # Non-inheritable handle, intentionally held until the OS tears down
    # this worker. Closing it manually here would terminate this process.
    _job = handle


def _offline(event, args):
    if event == "socket.__new__":
        if args[1] not in (socket.AF_INET, socket.AF_INET6):
            return
    elif event not in (
        "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
        "socket.getnameinfo", "socket.sendto", "socket.connect"
    ):
        return
    raise PermissionError(errno.EPERM, "Network access disabled in Scorework's audio worker")


def offline_worker():
    own_children()
    # An additional guard for Python libraries. This is not a native firewall.
    sys.addaudithook(_offline)


_peek = _function(
    "PeekNamedPipe", w.BOOL, w.HANDLE, c.c_void_p, w.DWORD,
    c.c_void_p, c.POINTER(w.DWORD), c.c_void_p
)


def pipe_ready(playing):
    """select() can only poll sockets on Windows. QProcess stdin is a pipe."""
    handle = msvcrt.get_osfhandle(0)
    available = w.DWORD()
    while True:
        if not _peek(handle, None, 0, None, c.byref(available), None):
            if c.get_last_error() in (109, 232, 233):  # closed by the desktop
                return True
            raise c.WinError(c.get_last_error())
        if available.value:
            return True
        time.sleep(0.006 if playing else 0.02)
        if playing:
            return False
