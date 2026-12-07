"""Fenêtre « Choisir l’édition » : modalité, notes conservées et filtres."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import gui
from tests.support import dynamic_attribute
from tests.test_edition_previews import LocalDeck, finish_dialog, popup_rows
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_print_removal import bind_items


def _grabbing_dialog(parent: tk.Misc) -> None:
    """Comme simpledialog : saisir la souris, puis se détruire sans la rendre."""
    dialog = tk.Toplevel(parent)
    dialog.grab_set()
    dialog.destroy()


def test_cancelling_the_removal_count_keeps_the_dialog_modal(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 3)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])

        def cancelled(*_args: object, **kwargs: object) -> None:
            _grabbing_dialog(cast(tk.Misc, kwargs["parent"]))

        remove = cast(
            Callable[[], None], dynamic_attribute(app, "_remove_copy_popup_copies")
        )
        with patch.object(gui.simpledialog, "askinteger", side_effect=cancelled):
            remove()
        assert str(window.tk.call("grab", "status", window)) == "local"
        finish_dialog(state, "Annuler")


def test_a_second_edition_window_is_never_stacked(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        open_popup = cast(
            Callable[[str, int], None], dynamic_attribute(app, "_open_copy_editions")
        )
        open_popup("card", int(cast(int, deck.item["grid_index"])))
        assert dynamic_attribute(app, "copy_popup_state") is state
        finish_dialog(state, "Annuler")


def test_applying_the_same_edition_keeps_the_card_notes(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.item["warning"] = "Aucune image dans les langues demandées."
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        finish_dialog(state, "Appliquer")
        assert deck.item["warning"] == "Aucune image dans les langues demandées."


def test_choosing_an_extension_respects_the_edition_filters(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    front = deck.cards[0]
    dominaria = {"set": "dom", "set_name": "Dominaria", "lang": "fr"}
    deck.cards.extend(
        [
            {**front, **dominaria, "id": "dom-a", "collector_number": "1"},
            {
                **front,
                **dominaria,
                "id": "dom-b",
                "collector_number": "2",
                "isFoil": True,
            },
        ]
    )
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        app.edition_filters[1].set(True)
        picker = cast(ttk.Combobox, state["extension"])
        picker.set("Dominaria (DOM) · FR")
        apply = cast(
            Callable[[ttk.Combobox], None],
            dynamic_attribute(app, "_apply_popup_extension"),
        )
        apply(picker)
        choice = cast(ttk.Combobox, popup_rows(state)[0]["choice"])
        assert choice.current() == 4
        app.edition_filters[1].set(False)
        finish_dialog(state, "Annuler")


def test_a_printing_without_visuals_says_so_on_its_tile() -> None:
    cards = _virtual_items(1)
    bare: dict[str, object] = {"id": "bare", "lang": "fr", "type_line": "Creature"}
    cards[0].update(selected=bare, candidates=[bare])
    with _hidden_app() as app:
        bind_items(app, cards, [])
        labels = cast(list[ttk.Label], cards[0]["image_widgets"])
        assert labels[0].cget("text") == "Aucun visuel disponible"
