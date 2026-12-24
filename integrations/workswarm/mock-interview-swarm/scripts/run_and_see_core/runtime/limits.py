"""给当前进程加上限：内存、处理器时间、能不能再起进程。加上之后自己放宽不了。

Linux用setrlimit，Windows用作业对象。macOS不执行内存上限，所以在那里拒绝运行。
"""

from __future__ import annotations

import os
import sys

_KEPT: list = []


class Unlimited(RuntimeError):
    """系统没让加上限。宁可不跑，也不在没有上限的进程里跑别人的代码。"""


def apply(memory: int, seconds: int, alone: bool) -> None:
    """memory是字节数，seconds是处理器时间。alone为真时，不能再起进程，也写不进文件。"""
    try:
        if os.name == "nt":
            _windows(memory, seconds, alone)
        else:
            _posix(memory, seconds, alone)
    except (OSError, ValueError, ImportError, AttributeError) as error:
        raise Unlimited(str(error)) from error


def _posix(memory: int, seconds: int, alone: bool) -> None:
    import resource

    if sys.platform == "darwin":
        raise OSError("macOS does not enforce RLIMIT_AS")
    caps = {resource.RLIMIT_CPU: seconds, resource.RLIMIT_CORE: 0, resource.RLIMIT_AS: memory}
    if alone:
        caps[resource.RLIMIT_FSIZE] = 0
        if hasattr(resource, "RLIMIT_NPROC"):
            caps[resource.RLIMIT_NPROC] = 0
    for kind, most in caps.items():
        hard = resource.getrlimit(kind)[1]
        most = most if hard == resource.RLIM_INFINITY else min(most, hard)
        resource.setrlimit(kind, (most, most))


def _windows(memory: int, seconds: int, alone: bool) -> None:
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("Basic", Basic), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    process_time, active_process, process_memory, kill_on_close = 0x2, 0x8, 0x100, 0x2000
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE

    rules = Extended()
    rules.Basic.LimitFlags = process_time | process_memory | kill_on_close | (active_process if alone else 0)
    rules.Basic.PerProcessUserTimeLimit = seconds * 10_000_000  # 单位是100纳秒
    rules.Basic.ActiveProcessLimit = 1 if alone else 0
    rules.ProcessMemoryLimit = memory
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(rules), ctypes.sizeof(rules)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    _KEPT.append(job)  # 句柄一直留着。进程一结束句柄就关掉，它起的子进程也跟着结束
