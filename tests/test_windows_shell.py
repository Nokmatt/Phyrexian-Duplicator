from __future__ import annotations

import ctypes as ct
import sys
import tkinter as tk
from ctypes import wintypes as wt
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import pytest

from src.app import windows_shell

ICON = Path(__file__).resolve().parents[1] / "assets" / "phyrexian-duplicator-red.ico"
WM_GETICON = 0x007F


@pytest.mark.skipif(sys.platform != "win32", reason="Icônes de fenêtre Windows.")
def test_window_icons_follow_the_toplevel_but_not_its_widgets() -> None:
    """Les icônes natives s’appliquent au premier affichage de la fenêtre seule."""
    user = ct.WinDLL("user32")
    user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user.GetAncestor.restype = wt.HWND
    user.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user.SendMessageW.restype = wt.LPARAM
    root = tk.Tk()
    root.withdraw()
    try:
        with patch.object(windows_shell, "_set_relaunch_properties") as relaunch:
            windows_shell.configure_window(root, ICON, ())
            child = ttk.Frame(root)
            child.pack()
            ttk.Label(child, text="x").pack()
            root.update()
            relaunch.assert_not_called()
            root.deiconify()
            root.update()
            relaunch.assert_called_once()
            hwnd = user.GetAncestor(root.winfo_id(), 2)
            assert user.SendMessageW(hwnd, WM_GETICON, 1, 0)
            # Widgets do not carry the toplevel's own tag: their map and
            # destroy events no longer call the handlers.
            own_tags = set(root.bindtags()) - {str(root), "Tk", "all"}
            assert own_tags and not own_tags & set(child.bindtags())
            child.destroy()
            root.update()
    finally:
        root.destroy()
