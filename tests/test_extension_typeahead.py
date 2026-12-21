"""Keyboard search in the native extension menus and the edition dialog layout."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import cast

from edition_picker import attach_extension_typeahead, extension_match, extension_search
from tests.test_edition_previews import LocalDeck, finish_dialog


def test_extension_search_matches_names_codes_and_accents() -> None:
    values = (
        "Toutes les extensions", "Édition spéciale (ESP) · FR", "Tarkir (TRK) · EN",
    )
    assert extension_match(values, "edition speciale") == 1
    assert extension_match(values, "trk") == 2
    assert extension_match(values, "introuvable") is None


VALUES = (
    "Toutes les extensions", "Lorwyn (LRW) · FR", "Tarkir (TRK) · EN",
    "Tarkir: Dragonstorm (TDM) · FR",
)


def _extension_menu(root: tk.Tk) -> tuple[ttk.Combobox, str]:
    picker = ttk.Combobox(root, state="readonly", values=VALUES)
    picker.pack()
    picker.current(0)
    attach_extension_typeahead(picker)
    root.update()
    popdown = str(picker.tk.call("ttk::combobox::PopdownWindow", str(picker)))
    return picker, f"{popdown}.f.l"


def _type(picker: ttk.Combobox, listbox: str, text: str) -> None:
    for char in text:
        key = "space" if char == " " else char
        picker.tk.call("event", "generate", listbox, f"<KeyPress-{key}>")
    picker.update()


def _listed(picker: ttk.Combobox, listbox: str) -> list[str]:
    return [str(value) for value in picker.tk.call(listbox, "get", 0, "end")]


def test_extension_search_keeps_matching_names_and_codes() -> None:
    assert extension_search(VALUES, "tark") == [VALUES[2], VALUES[3]]
    assert extension_search(VALUES, "TDM") == [VALUES[3]]
    assert extension_search(VALUES, "lörw") == [VALUES[1]]
    assert extension_search(VALUES, "zzz") == []


def test_typing_lists_only_the_matching_extensions_then_selects() -> None:
    root = tk.Tk()
    try:
        picker, listbox = _extension_menu(root)
        picker.event_generate("<ButtonPress-1>")
        root.update()
        _type(picker, listbox, "tark")
        # The field shows the search; the list keeps only its results.
        assert picker.get() == "tark"
        assert _listed(picker, listbox) == [VALUES[2], VALUES[3]]
        assert tuple(picker.tk.call(listbox, "curselection")) == (0,)
        _type(picker, listbox, "ir: d")
        assert _listed(picker, listbox) == [VALUES[3]]
        picker.tk.call("event", "generate", listbox, "<KeyPress-BackSpace>")
        root.update()
        assert picker.get() == "tarkir: "
        picker.tk.call("event", "generate", listbox, "<KeyPress-Return>")
        root.update()
        assert picker.get() == VALUES[3]
        # Closed again: the whole list is back for the next search.
        assert tuple(picker.cget("values")) == VALUES
    finally:
        root.destroy()


def test_closing_without_choosing_restores_the_extension() -> None:
    root = tk.Tk()
    try:
        picker, listbox = _extension_menu(root)
        picker.set(VALUES[1])
        picker.event_generate("<ButtonPress-1>")
        root.update()
        _type(picker, listbox, "trk")
        _type(picker, listbox, "q")  # No result: the key is refused.
        assert picker.get() == "trk"
        assert _listed(picker, listbox) == [VALUES[2]]
        picker.tk.call("event", "generate", listbox, "<KeyPress-Escape>")
        root.update()
        assert picker.get() == VALUES[1]
        assert tuple(picker.cget("values")) == VALUES
    finally:
        root.destroy()


def test_typing_on_the_closed_field_opens_the_search() -> None:
    root = tk.Tk()
    try:
        picker, listbox = _extension_menu(root)
        picker.focus_force()
        root.update()
        picker.event_generate("<KeyPress-l>", keysym="l")
        root.update()
        popdown = listbox.rsplit(".f.l", 1)[0]
        assert int(picker.tk.call("winfo", "ismapped", popdown))
        assert picker.get() == "l"
        assert VALUES[1] in _listed(picker, listbox)
        picker.tk.call("event", "generate", listbox, "<KeyPress-Escape>")
        root.update()
        assert picker.get() == VALUES[0]
    finally:
        root.destroy()


def test_apply_all_is_right_aligned_under_the_gallery(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        app.root.update()
        button = cast(ttk.Button, state["apply_all"])
        gallery = cast(tk.Misc, state["gallery"])
        footer = cast(ttk.Frame, state["footer"])
        assert str(button.master) == str(state["list_pane"])
        assert button.winfo_rootx() >= gallery.winfo_rootx()
        assert button.winfo_rooty() >= gallery.winfo_rooty() + gallery.winfo_height()
        assert button.winfo_rooty() < footer.winfo_rooty()
        finish_dialog(state, "Annuler")
