"""Describe the machine and the software a benchmark ran on."""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys
from datetime import datetime
from importlib import metadata
from pathlib import Path

from benchmarks.jsontypes import JsonObject, JsonValue

REPO_ROOT = Path(__file__).resolve().parents[1]


def _cpu_name() -> str:
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "ProcessorNameString")
                return str(value).strip()
        except OSError:
            pass
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _memory() -> JsonObject:
    if sys.platform == "win32":
        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(_MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return {
                "total_mb": round(int(status.ullTotalPhys) / 2**20),
                "available_mb": round(int(status.ullAvailPhys) / 2**20),
            }
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        values: dict[str, int] = {}
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            if rest.strip().endswith("kB"):
                values[key] = int(rest.split()[0])
        return {
            "total_mb": round(values.get("MemTotal", 0) / 1024),
            "available_mb": round(values.get("MemAvailable", 0) / 1024),
        }
    return {}


def _tcl_tk() -> JsonObject:
    try:
        import tkinter

        interpreter = tkinter.Tcl()
        return {
            "tcl": str(interpreter.call("info", "patchlevel")),
            "tk": str(tkinter.TkVersion),
        }
    except Exception as error:  # A missing Tcl must not stop the description.
        return {"error": str(error)}


def _git(*arguments: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *arguments],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip()


def dependency_versions() -> dict[str, JsonValue]:
    versions: dict[str, JsonValue] = {}
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if name:
            versions[str(name).lower()] = distribution.version
    return dict(sorted(versions.items()))


def describe() -> JsonObject:
    status = _git("status", "--porcelain")
    return {
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "os": {
            "platform": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
        },
        "cpu": {"name": _cpu_name(), "logical_cores": os.cpu_count()},
        "memory": _memory(),
        "python": {
            "version": sys.version.split()[0],
            "implementation": platform.python_implementation(),
            "build": " ".join(platform.python_build()),
            "compiler": platform.python_compiler(),
        },
        "tcl_tk": _tcl_tk(),
        "dependencies": dependency_versions(),
        "git": {
            "commit": _git("rev-parse", "HEAD"),
            "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(status) if status is not None else None,
        },
        "flags": {
            "PHYREXIAN_PERF": os.environ.get("PHYREXIAN_PERF", ""),
        },
    }
