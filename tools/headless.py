"""Run a command on a separate, invisible Windows desktop.

Tk windows opened by the tests (or the benchmark) are created and painted on
that desktop, so nothing appears on the user's screen and no window steals
the focus. Usage, from the repository root on Windows:

    uv run python tools/headless.py uv run pytest -q

The exit code and the standard output/error of the command are passed
through. On other systems the command simply runs as is (use ``xvfb-run -a``
on Linux).
"""

from __future__ import annotations

import subprocess
import sys
import uuid


def run_on_hidden_desktop(command: list[str]) -> int:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    name = f"phyrexian-tests-{uuid.uuid4().hex[:8]}"
    generic_all = 0x10000000
    desktop = user32.CreateDesktopW(name, None, None, 0, generic_all, None)
    if not desktop:
        raise OSError(ctypes.get_last_error(), "CreateDesktopW failed")
    try:
        return _spawn(command, name)
    finally:
        user32.CloseDesktop(desktop)


def _spawn(command: list[str], desktop: str) -> int:
    """CreateProcessW with lpDesktop set; inherits this console's handles."""
    import ctypes
    from ctypes import wintypes

    class StartupInfo(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class ProcessInformation(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    info = StartupInfo()
    info.cb = ctypes.sizeof(info)
    info.lpDesktop = f"WinSta0\\{desktop}"
    process = ProcessInformation()
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
    if not kernel32.CreateProcessW(
        None, line, None, None, True, 0, None, None,
        ctypes.byref(info), ctypes.byref(process),
    ):
        raise OSError(ctypes.get_last_error(), "CreateProcessW failed")
    try:
        kernel32.WaitForSingleObject(process.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(process.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        kernel32.CloseHandle(process.hThread)
        kernel32.CloseHandle(process.hProcess)


def main() -> int:
    command = sys.argv[1:]
    if not command:
        print(__doc__)
        return 2
    if sys.platform != "win32":
        return subprocess.call(command)
    return run_on_hidden_desktop(command)


if __name__ == "__main__":
    raise SystemExit(main())
