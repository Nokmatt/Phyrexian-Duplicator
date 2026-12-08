"""Process memory, with the standard library only (ctypes on Windows)."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

_MB = 2**20


@dataclass(frozen=True, slots=True)
class ProcessMemory:
    rss_mb: float
    peak_mb: float


class _Counters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


_QUERY = 0x1000 | 0x0010  # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ


def _windows_memory(pid: int | None) -> ProcessMemory | None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    counters = _Counters()
    counters.cb = ctypes.sizeof(_Counters)
    handle = (
        kernel32.GetCurrentProcess()
        if pid is None
        else kernel32.OpenProcess(_QUERY, False, pid)
    )
    if not handle:
        return None
    try:
        if not kernel32.K32GetProcessMemoryInfo(
            wintypes.HANDLE(handle), ctypes.byref(counters), counters.cb
        ):
            return None
    finally:
        if pid is not None:
            kernel32.CloseHandle(wintypes.HANDLE(handle))
    return ProcessMemory(
        int(counters.WorkingSetSize) / _MB, int(counters.PeakWorkingSetSize) / _MB
    )


def _proc_memory(pid: int | None) -> ProcessMemory | None:
    status = Path(f"/proc/{pid if pid is not None else 'self'}/status")
    try:
        lines = status.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    values = {
        key: int(rest.split()[0])
        for key, _, rest in (line.partition(":") for line in lines)
        if rest.strip().endswith("kB")
    }
    return ProcessMemory(values.get("VmRSS", 0) / 1024, values.get("VmHWM", 0) / 1024)


def process_memory(pid: int | None = None) -> ProcessMemory | None:
    """Resident and peak memory of ``pid`` (this process when ``None``)."""
    if sys.platform == "win32":
        return _windows_memory(pid)
    return _proc_memory(pid)


def process_tree(pid: int) -> list[int]:
    """``pid`` and its descendants (a venv ``python.exe`` launches the real one)."""
    if sys.platform != "win32":
        return [pid]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return [pid]
    parents: dict[int, list[int]] = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        found = kernel32.Process32FirstW(wintypes.HANDLE(snapshot), ctypes.byref(entry))
        while found:
            parent = int(entry.th32ParentProcessID)
            parents.setdefault(parent, []).append(int(entry.th32ProcessID))
            found = kernel32.Process32NextW(
                wintypes.HANDLE(snapshot), ctypes.byref(entry)
            )
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(snapshot))
    tree, pending = [pid], [pid]
    while pending:
        for child in parents.get(pending.pop(), []):
            if child not in tree:
                tree.append(child)
                pending.append(child)
    return tree


def tree_peak_mb(pid: int) -> float:
    """Sum of the peak working sets of ``pid`` and its descendants."""
    total = 0.0
    for member in process_tree(pid):
        memory = process_memory(member)
        if memory is not None:
            total += memory.peak_mb
    return total
