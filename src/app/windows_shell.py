"""Publish the Windows window icon and the taskbar relaunch identity."""

from __future__ import annotations

import ctypes as ct
import logging
import subprocess
import sys
import tkinter as tk
from ctypes import wintypes as wt
from pathlib import Path
from uuid import UUID

# A distinct shell identity prevents the old blue logo's taskbar group and
# pinned relaunch metadata from overriding the current window icon.
APP_ID = "PhyrexianDuplicator.Desktop.Phyrexian"
APP_NAME = "Phyrexian Duplicator"
_APP_KEYS = UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3")
_PROPERTY_STORE = UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")


class _PropertyKey(ct.Structure):
    _fields_ = [("format_id", ct.c_ubyte * 16), ("property_id", wt.DWORD)]


class _PropertyValue(ct.Structure):
    # PROPVARIANT has a pointer-sized union that can hold two pointers.
    _fields_ = [("type", wt.WORD), ("reserved", wt.WORD * 3), ("data", ct.c_void_p * 2)]


def set_process_identity() -> None:
    shell = ct.WinDLL("shell32")
    set_identity = shell.SetCurrentProcessExplicitAppUserModelID
    set_identity.argtypes = [wt.LPCWSTR]
    set_identity.restype = ct.c_long
    set_identity(APP_ID)


def _set_relaunch_properties(hwnd: int, icon: str, arguments: tuple[str, ...]) -> None:
    shell = ct.OleDLL("shell32")
    store = ct.c_void_p()
    guid = (ct.c_ubyte * 16).from_buffer_copy(_PROPERTY_STORE.bytes_le)
    shell.SHGetPropertyStoreForWindow.argtypes = [
        wt.HWND,
        ct.c_void_p,
        ct.POINTER(ct.c_void_p),
    ]
    shell.SHGetPropertyStoreForWindow(hwnd, ct.byref(guid), ct.byref(store))
    table = ct.cast(store, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    release = ct.WINFUNCTYPE(wt.ULONG, ct.c_void_p)(table[2])
    set_value = ct.WINFUNCTYPE(
        ct.HRESULT,
        ct.c_void_p,
        ct.POINTER(_PropertyKey),
        ct.POINTER(_PropertyValue),
    )(table[6])
    program = Path(sys.executable)
    if (
        program.name.casefold() == "python.exe"
        and program.with_name("pythonw.exe").is_file()
    ):
        program = program.with_name("pythonw.exe")
    command = subprocess.list2cmdline([str(program), *arguments])
    try:
        # Windows refreshes the group when the ID is set, so publish it last.
        for number, text in (
            (2, command),
            (3, icon),
            (4, APP_NAME),
            (5, APP_ID),
        ):
            key = _PropertyKey(
                (ct.c_ubyte * 16).from_buffer_copy(_APP_KEYS.bytes_le), number
            )
            buffer = ct.create_unicode_buffer(text)
            value = _PropertyValue(
                31, (wt.WORD * 3)(), (ct.c_void_p * 2)(ct.addressof(buffer), None)
            )
            set_value(store, ct.byref(key), ct.byref(value))
    finally:
        release(store)


def configure_window(
    root: tk.Tk,
    icon: Path,
    arguments: tuple[str, ...],
    relaunch_icon: str | None = None,
) -> None:
    """Assign the ICO's native small and large images once Tk maps its wrapper.

    ``relaunch_icon`` is the icon resource pinned shortcuts keep, such as
    ``app.exe,0``; it defaults to the ICO file itself.
    """
    user = ct.WinDLL("user32")
    user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user.GetAncestor.restype = wt.HWND
    user.GetDpiForWindow.argtypes = [wt.HWND]
    user.GetDpiForWindow.restype = wt.UINT
    user.GetSystemMetricsForDpi.argtypes = [ct.c_int, wt.UINT]
    user.GetSystemMetricsForDpi.restype = ct.c_int
    user.LoadImageW.argtypes = [
        wt.HINSTANCE,
        wt.LPCWSTR,
        wt.UINT,
        ct.c_int,
        ct.c_int,
        wt.UINT,
    ]
    user.LoadImageW.restype = wt.HANDLE
    user.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user.SendMessageW.restype = wt.LPARAM
    user.DestroyIcon.argtypes = [wt.HICON]
    user.DestroyIcon.restype = wt.BOOL
    applied = False
    icons: list[tuple[int, int, int]] = []
    hwnd = 0

    def on_map(event: tk.Event[tk.Misc]) -> None:
        nonlocal applied, hwnd
        if event.widget is not root or applied:
            return
        hwnd = user.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        if not hwnd:
            return
        applied = True
        dpi = user.GetDpiForWindow(hwnd) or 96
        for kind, width, height in ((0, 49, 50), (1, 11, 12)):
            handle = user.LoadImageW(
                None,
                str(icon),
                1,
                user.GetSystemMetricsForDpi(width, dpi),
                user.GetSystemMetricsForDpi(height, dpi),
                0x10,  # LR_LOADFROMFILE
            )
            if handle:
                previous = user.SendMessageW(hwnd, 0x0080, kind, handle)
                icons.append((kind, handle, previous))
        try:
            _set_relaunch_properties(hwnd, relaunch_icon or f"{icon},0", arguments)
        except OSError:
            logging.getLogger(__name__).debug(
                "Taskbar properties unavailable", exc_info=True
            )

    def on_destroy(event: tk.Event[tk.Misc]) -> None:
        if event.widget is root:
            for kind, handle, previous in icons:
                user.SendMessageW(hwnd, 0x0080, kind, previous)
                user.DestroyIcon(handle)
            icons.clear()

    # A binding on the toplevel also runs for every widget inside it, each
    # map or destroy calling back into Python: a tag only the toplevel
    # carries limits these handlers to the window itself.
    tag = f"PhyrexianShell{root.winfo_id()}"
    own, *inherited = root.bindtags()
    root.bindtags((own, tag, *inherited))
    root.bind_class(tag, "<Map>", on_map, add="+")
    root.bind_class(tag, "<Destroy>", on_destroy, add="+")
