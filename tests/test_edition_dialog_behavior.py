"""Comportement de la fenêtre « Choisir l’édition », indépendant de sa disposition.

Seuls les adaptateurs ci-dessous connaissent la structure de la fenêtre : les
tests décrivent ce que l’utilisateur obtient (édition retenue par exemplaire,
filtres, faces, choix gardés sans « Appliquer »), pas les widgets qui le permettent.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import gui
from tests.support import dynamic_attribute
from tests.test_edition_previews import LocalDeck

State = dict[str, object]
Printing = dict[str, object]


def dialog(app: gui.DeckPrintApp) -> State:
    state = cast(State | None, dynamic_attribute(app, "copy_popup_state"))
    assert state is not None, "La fenêtre « Choisir l’édition » n’est pas ouverte."
    return state


def choose(app: gui.DeckPrintApp, copy_index: int, index: int) -> None:
    """Choisir l’impression d’indice ``index`` pour l’exemplaire ``copy_index``."""
    select = cast(
        Callable[[int, int], None], dynamic_attribute(app, "_select_copy_edition")
    )
    select(copy_index, index)


def selected_ids(app: gui.DeckPrintApp) -> list[str]:
    rows = cast(list[dict[str, object]], dialog(app)["rows"])
    return [str(row["selected_id"]) for row in rows]


def offered(app: gui.DeckPrintApp) -> list[int]:
    """Indices des impressions que la fenêtre propose avec les filtres actuels."""
    indices = cast(
        Callable[[], list[int]], dynamic_attribute(app, "_copy_popup_indices")
    )
    return indices()


def set_faces(app: gui.DeckPrintApp, mode: str) -> None:
    choice = cast(ttk.Combobox, dialog(app)["face_choice"])
    choice.current(("both", "face1", "face2").index(mode))


def close(app: gui.DeckPrintApp) -> None:
    """Fermer la fenêtre comme avec sa croix : les choix restent appliqués."""
    window = cast(tk.Toplevel, dialog(app)["window"])
    window.tk.call(window.protocol("WM_DELETE_WINDOW"))
    assert dynamic_attribute(app, "copy_popup_state") is None


def labels(app: gui.DeckPrintApp) -> set[str]:
    pending = [cast(tk.Misc, dialog(app)["window"])]
    found: set[str] = set()
    while pending:
        widget = pending.pop()
        if isinstance(widget, ttk.Button):
            found.add(str(widget.cget("text")))
        pending.extend(widget.winfo_children())
    return found


def press(app: gui.DeckPrintApp, label: str) -> None:
    """Cliquer le bouton de la fenêtre qui porte ce libellé, où qu’il soit."""
    pending = [cast(tk.Misc, dialog(app)["window"])]
    while pending:
        widget = pending.pop()
        if isinstance(widget, ttk.Button) and widget.cget("text") == label:
            widget.invoke()
            return
        pending.extend(widget.winfo_children())
    raise AssertionError(f"Bouton absent : {label}")


def _printing(card_id: str, **fields: object) -> Printing:
    return {
        "id": card_id,
        "lang": "fr",
        "image_uris": {"png": f"https://images.invalid/{card_id}.png"},
        **fields,
    }


def test_a_chosen_visual_is_kept_without_apply_and_reaches_the_deck_on_close(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        assert not {"Appliquer", "Annuler"} & labels(app)
        choose(app, 0, 1)
        assert selected_ids(app) == ["two"]
        app.root.update()
        assert dynamic_attribute(app, "copy_popup_state") is not None
        # The deck refresh (tile, downloads, DPI) waits for the window to close,
        # so it never queues ahead of the window's own images.
        assert cast(Printing, deck.item["selected"])["id"] == "front"
        close(app)
        assert deck.item["copy_printing_ids"] == ["two"]
        assert cast(Printing, deck.item["selected"])["id"] == "two"


def test_closing_the_window_keeps_every_choice(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        choose(app, 1, 1)
        set_faces(app, "face2")
        close(app)
        assert dynamic_attribute(app, "copy_popup_state") is None
        assert deck.item["copy_printing_ids"] == ["front", "two"]
        assert deck.item["face_mode"] == "face2"


def test_each_copy_keeps_its_own_edition(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 3)
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        choose(app, 1, 1)
        assert selected_ids(app) == ["front", "two", "front"]
        close(app)
        assert deck.item["copy_printing_ids"] == ["front", "two", "front"]


def test_face_choice_of_a_double_faced_card_is_applied(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.item["selected"] = deck.cards[1]
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        set_faces(app, "face2")
        close(app)
        assert deck.item["face_mode"] == "face2"
        deck.open_dialog(app)
        face_choice = cast(ttk.Combobox, dialog(app)["face_choice"])
        assert face_choice.current() == 2
        close(app)


def test_filters_narrow_the_offered_editions(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    dominaria = {"set": "dom", "set_name": "Dominaria"}
    deck.cards[:] = [
        _printing("plain", set="m19", set_name="Core Set 2019", collector_number="1"),
        _printing("foil", isFoil=True, collector_number="2", **dominaria),
        _printing("full", isFullArt=True, collector_number="3", **dominaria),
        _printing("english", lang="en", set="m19", collector_number="4"),
    ]
    deck.item["selected"] = deck.cards[0]
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        assert offered(app) == [0, 1, 2, 3]
        full_art, foil, _high_dpi = app.edition_filters
        foil.set(True)
        assert offered(app) == [1]
        foil.set(False)
        full_art.set(True)
        assert offered(app) == [2]
        full_art.set(False)
        app.edition_languages["fr"].set(False)
        assert offered(app) == [3]
        app.edition_languages["fr"].set(True)
        extension = cast(ttk.Combobox, dialog(app)["extension"])
        extension.set("Dominaria (DOM) · FR")
        extension.event_generate("<<ComboboxSelected>>")
        assert offered(app) == [1, 2]
        assert selected_ids(app)[0] in {"foil", "full"}
        close(app)


def test_high_resolution_filter_keeps_editions_of_200_dpi_or_more(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.item["candidate_dpis"] = {0: 300.0, 1: 150.0, 2: 200.0}
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        app.edition_filters[2].set(True)
        assert offered(app) == [0, 2]
        app.edition_filters[2].set(False)
        close(app)


def _last(options: list[int]) -> int:
    return options[-1]


def test_random_visual_picks_another_offered_edition(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        with patch.object(gui.random, "choice", side_effect=_last):
            press(app, "Aléatoire pour tous")
        assert selected_ids(app) == ["broken", "broken"]
        close(app)



def test_extension_changes_only_active_copy_and_applies_choices(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 3)
    for card, code, name in zip(
        deck.cards, ("one", "two", "three"), ("One", "Two", "Three"), strict=True
    ):
        card.update(set=code, set_name=name, lang="fr")
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        choose(app, 0, 0)
        choose(app, 1, 1)
        choose(app, 2, 0)
        activate = cast(Callable[[int], None], dynamic_attribute(app, "_activate_copy"))
        activate(2)
        extension = cast(ttk.Combobox, state["extension"])
        extension.set("Three (THREE) · FR")
        extension.event_generate("<<ComboboxSelected>>")
        assert selected_ids(app) == ["front", "two", "broken"]
        close(app)
        assert deck.item["copy_printing_ids"] == ["front", "two", "broken"]


def test_random_actions_change_active_copy_or_all_copies(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 3)
    with deck.visible(tmp_path) as app:
        deck.open_dialog(app)
        activate = cast(Callable[[int], None], dynamic_attribute(app, "_activate_copy"))
        activate(1)
        with patch.object(gui.random, "choice", side_effect=_last):
            press(app, "Aléatoire")
            assert selected_ids(app) == ["front", "broken", "front"]
            press(app, "Aléatoire pour tous")
        assert selected_ids(app) == ["broken", "broken", "broken"]
        close(app)
