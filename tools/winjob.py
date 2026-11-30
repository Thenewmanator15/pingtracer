"""Ties a started program to this Python process: Windows ends it when this process ends, however it ends."""

from __future__ import annotations

import subprocess
import sys

_job = None


def tie(process: subprocess.Popen) -> None:
    global _job
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes as w
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = w.HANDLE
    kernel32.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    if _job is None:
        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                        ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t), ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]

        limits = Extended()
        limits.Basic.LimitFlags = 0x2000          # end the processes when the job's last handle closes
        _job = kernel32.CreateJobObjectW(None, None)
        kernel32.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    kernel32.AssignProcessToJobObject(_job, w.HANDLE(int(process._handle)))


def wait(process: subprocess.Popen, seconds: float) -> int:
    """Like process.wait(), but a notebook's Interrupt button works while waiting."""
    import time
    end = time.monotonic() + seconds
    while process.poll() is None:
        if time.monotonic() > end:
            raise subprocess.TimeoutExpired(process.args, seconds)
        time.sleep(0.1)
    return process.returncode


def stop(*processes) -> None:
    for process in processes:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
