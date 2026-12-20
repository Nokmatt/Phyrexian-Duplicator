"""Keyboard search in the native extension menus and the edition dialog layout."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import cast

from edition_picker import attach_extension_typeahead, extension_match
from tests.test_edition_previews import LocalDeck, finish_dialog


def test_extension_search_matches_names_codes_and_accents() -> None:
    values = (
        "Toutes les extensions", "Édition spéciale (ESP) · FR", "Tarkir (TRK) · EN",
    )
    assert extension_match(values, "edition speciale") == 1
    assert extension_match(values, "trk") == 2
    assert extension_match(values, "introuvable") is None


def test_typing_in_open_extension_list_highlights_then_selects() -> None:
    root = tk.Tk()
    try:
        picker = ttk.Combobox(
            root, state="readonly",
            values=("Toutes les extensions", "Lorwyn (LRW) · FR", "Tarkir (TRK) · EN"),
        )
        picker.pack()
        picker.current(0)
        attach_extension_typeahead(picker)
        root.update()
        picker.event_generate("<ButtonPress-1>")
        root.update()
        popdown = str(picker.tk.call("ttk::combobox::PopdownWindow", str(picker)))
        listbox = f"{popdown}.f.l"
        for key in "tark":
            picker.tk.call("event", "generate", listbox, f"<KeyPress-{key}>")
        root.update()
        # Enter confirms the highlighted match.
        assert picker.get() == "Toutes les extensions"
        assert tuple(picker.tk.call(listbox, "curselection")) == (2,)
        picker.tk.call("event", "generate", listbox, "<KeyPress-Return>")
        root.update()
        assert picker.get() == "Tarkir (TRK) · EN"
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
