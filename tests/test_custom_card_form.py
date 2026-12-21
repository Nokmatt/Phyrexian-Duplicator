"""Formulaire de carte personnalisée, depuis l’ouverture jusqu’à l’ajout."""

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

from PIL import Image

import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]


def children(root: tk.Misc) -> list[tk.Misc]:
    result: list[tk.Misc] = []
    pending = [root]
    while pending:
        widget = pending.pop()
        result.append(widget)
        pending.extend(widget.winfo_children())
    return result


def test_custom_card_form_validation_and_cancel(tmp_path: Path) -> None:
    with _hidden_app() as app:
        cast(Callable[..., None], dynamic_attribute(app, "_add_custom_card"))(app.root)
        dialog = cast(
            Callable[[], tk.Toplevel], dynamic_attribute(app.root, "grab_current")
        )()
        widgets = children(dialog)
        add = next(
            w
            for w in widgets
            if isinstance(w, ttk.Button) and w.cget("text") == "Ajouter"
        )
        cancel = next(
            w
            for w in widgets
            if isinstance(w, ttk.Button) and w.cget("text") == "Annuler"
        )
        add.invoke()
        assert dialog.winfo_exists()
        assert not app.prepared
        assert any(
            "Renseigne" in str(w.cget("text"))
            for w in widgets
            if isinstance(w, ttk.Label)
        )
        cancel.invoke()
        assert not dialog.winfo_exists()


def test_custom_card_form_adds_selected_type_and_quantity(tmp_path: Path) -> None:
    image = tmp_path / "custom.png"
    Image.new("RGB", (750, 1050), "blue").save(image)
    with (
        _hidden_app() as app,
        patch.object(app, "_choose_custom_image", return_value=(image.as_uri(), 300.0)),
        patch.object(app, "_queue_preview"),
    ):
        cast(Callable[..., None], dynamic_attribute(app, "_add_custom_card"))(app.root)
        dialog = cast(
            Callable[[], tk.Toplevel], dynamic_attribute(app.root, "grab_current")
        )()
        widgets = children(dialog)
        entries = [
            w
            for w in widgets
            if isinstance(w, ttk.Entry) and not isinstance(w, ttk.Combobox)
        ]
        for entry in entries:
            if str(entry.cget("width")) == "38":
                entry.insert(0, "Ma carte")
            else:
                entry.delete(0, "end")
                entry.insert(0, "2")
        picker = next(w for w in widgets if isinstance(w, ttk.Combobox))
        assert str(picker.cget("state")) == "readonly"
        picker.set("Artefact")
        buttons = {str(w.cget("text")): w for w in widgets if isinstance(w, ttk.Button)}
        buttons["Choisir une image"].invoke()
        buttons["Ajouter"].invoke()
        assert not dialog.winfo_exists()
        cards = cast(list[dict[str, object]], dynamic_attribute(app, "card_items"))
        assert app.prepared and cards[0]["quantity"] == 2
        selected = cast(dict[str, object], cards[0]["selected"])
        assert selected["type_line"] == "Artifact"
        assert gui.preview_card_type(selected) == "artifact"


def test_custom_add_button_is_next_to_existing_button() -> None:
    with _hidden_app() as app:
        parent = app.add_cards_button.master
        buttons = [w for w in parent.winfo_children() if isinstance(w, ttk.Button)]
        assert buttons[0] is app.add_cards_button
        custom = buttons[1]
        assert custom is app.custom_card_button
        # Same look as « Ajouter des cartes »: an icon (two stars), then the text.
        assert custom.cget("text") == "Carte personnalisée"
        assert str(custom.cget("style")) == str(app.add_cards_button.cget("style"))
        assert str(custom.cget("compound")) == "left"
        assert bool(custom.cget("image"))
        assert custom.winfo_reqheight() == app.add_cards_button.winfo_reqheight()



def test_kindred_single_type_does_not_override_other_card_types() -> None:
    assert gui.preview_card_type({"type_line": "Kindred"}) == "kindred"
    assert gui.preview_card_type({"type_line": "Kindred Artifact"}) == "artifact"
