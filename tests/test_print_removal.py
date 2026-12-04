"""Retraits depuis la grille Tk et export des exemplaires restants."""

from __future__ import annotations

import json
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import Mock, patch

import pytest
from PIL import Image

import gatherer
import gui
from tests.support import dynamic_attribute
from tests.test_edition_previews import finish_dialog, popup_rows
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _install_virtual_items,  # pyright: ignore[reportPrivateUsage]
    _sync_virtual_tiles_now,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)

Item = dict[str, object]


def test_printable_card_entries_keeps_choices_paired_with_remaining_rows() -> None:
    rows: list[Item] = [
        {"input_name": "Retirée", "quantity": 1},
        {"input_name": "Réduite", "quantity": 3, "board": "commander"},
        {"input_name": "Gardée", "quantity": 1},
    ]
    items: list[Item] = [
        {"quantity": 0, "copy_printing_ids": []},
        {"quantity": 2, "copy_printing_ids": ["A", "B"]},
        {"quantity": 1, "copy_printing_ids": ["C"]},
    ]
    printable = gui.printable_card_entries(rows, items)
    assert [row["input_name"] for row, _ in printable] == ["Réduite", "Gardée"]
    assert [row["quantity"] for row, _ in printable] == [2, 1]
    assert printable[0][0]["board"] == "commander"
    assert printable[0][1] is items[1] and printable[1][1] is items[2]
    assert rows[1]["quantity"] == 3


def test_remove_exemplars_preserves_printing_order() -> None:
    selections = ["première", "deuxième", "troisième", "quatrième"]
    assert gui.copy_printing_ids(selections, "autre", 2) == ["première", "deuxième"]
    assert gui.copy_printing_ids(selections, "autre", 0) == []
    assert len(selections) == 4


def bind_items(app: gui.DeckPrintApp, cards: list[Item], tokens: list[Item]) -> None:
    _install_virtual_items(app, cards, tokens)
    with (
        patch.object(app, "_queue_preview"),
        patch.object(app, "_maybe_search_placeholder_editions"),
        patch.object(app.preview_canvas, "winfo_height", return_value=4000),
        patch.object(app.preview_canvas, "canvasy", return_value=0),
    ):
        _sync_virtual_tiles_now(app)


def remove_button(item: Item) -> ttk.Button:
    return cast(ttk.Button, item["remove_button"])


def test_removing_all_exemplars_hides_sections_and_disables_export() -> None:
    cards, tokens = _virtual_items(1), _virtual_items(1, kind="token")
    card, token = cards[0], tokens[0]
    token["quantity"] = 3
    with _hidden_app() as app:
        bind_items(app, cards, tokens)
        with patch.object(gui.messagebox, "askyesno", side_effect=[False, True]):
            remove_button(card).invoke()
            assert card["quantity"] == 1
            remove_button(card).invoke()
        _sync_virtual_tiles_now(app)
        assert card["quantity"] == 0 and "remove_button" not in card
        assert not app.generate_button.instate(["disabled"])

        quantity_var = cast(tk.StringVar, token["quantity_var"])
        with patch.object(gui.simpledialog, "askinteger", return_value=3) as dialog:
            remove_button(token).invoke()
        assert dialog.call_args.kwargs["maxvalue"] == 3
        assert quantity_var.get() == "0"
        _sync_virtual_tiles_now(app)
        assert token["quantity"] == 0 and "remove_button" not in token
        assert app.generate_button.instate(["disabled"])
        assert app.continue_button.instate(["disabled"])
        assert app.preview_search_result.get() == "0 visuels chargés"
        assert "0 cartes" in app.preview_summary.cget("text")
        itemcget = cast(
            Callable[[int, str], str], dynamic_attribute(app.preview_canvas, "itemcget")
        )
        for heading, _ in app.preview_section_headers:
            assert itemcget(heading, "state") == "hidden"


@pytest.mark.parametrize("token_quantity", [1, 2])
def test_removals_flow_from_tk_controls_to_pdf(
    tmp_path: Path, token_quantity: int,
) -> None:
    cards = _virtual_items(3)
    removed, kept, trailing = cards
    kept["quantity"] = 3
    kept["copy_printing_ids"] = ["printing-1", "alternate", "discard-last"]
    printing = cast(Item, kept["selected"])
    alternate = dict(printing, id="alternate")
    kept["candidates"] = [printing, alternate, dict(printing, id="discard-last")]
    tokens = _virtual_items(2, kind="token")
    removed_token, kept_token = tokens
    removed_token.update(name="Token retiré", oracle_id="removed-token")
    kept_token.update(name="Token gardé", oracle_id="kept-token", quantity=3)
    token_image = cast(Item, kept_token["selected"])
    token_image.update(id="kept-token-print", name="Token gardé", isToken=True)
    token_variant = dict(token_image, id="token-variant", lang="en")
    kept_token["candidates"] = [token_image, token_variant]
    out = tmp_path / "pdf"

    with _hidden_app() as app:
        bind_items(app, cards, tokens)
        app.deck_text.insert("1.0", "synthetic test deck")
        app.output_dir.set(str(out))
        with patch.object(gui.messagebox, "askyesno", return_value=True):
            remove_button(removed).invoke()
            remove_button(removed_token).invoke()
        with patch.object(gui.simpledialog, "askinteger", side_effect=[None, 1, 2]):
            remove_button(kept).invoke()
            assert kept["quantity"] == 3
            remove_button(kept).invoke()
            remove_button(kept_token).invoke()
        assert kept["copy_printing_ids"] == ["printing-1", "alternate"]
        assert kept_token["quantity"] == 1
        with (
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
            patch.object(app.preview_jobs, "put"),
        ):
            token_button = cast(ttk.Button, kept_token["copy_choice_button"])
            assert token_button.winfo_manager() == "grid"
            token_button.invoke()
            state = cast(
                dict[str, object], dynamic_attribute(app, "copy_popup_state")
            )
            assert state["single"] is True
            (row,) = popup_rows(state)
            cast(ttk.Combobox, row["choice"]).current(1)
            refresh = cast(
                Callable[[int], None],
                dynamic_attribute(app, "_queue_copy_popup_preview"),
            )
            refresh(0)
            finish_dialog(state, "Appliquer")
        assert kept_token["selected"] is token_variant
        cast(ttk.Button, kept["quantity_plus"]).invoke()
        if token_quantity == 2:
            cast(ttk.Button, kept_token["quantity_plus"]).invoke()
        assert [title for _heading, title in app.preview_section_headers] == [
            "Créatures (4)",
            f"Tokens ({token_quantity})",
        ]
        with (
            patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
            patch.object(gui.threading, "Thread") as thread,
        ):
            app.generate()
        argv, env, inputs = thread.call_args.kwargs["args"]
        assert "--include-tokens" in cast(list[str], argv)
        run = cast(Callable[..., None], thread.call_args.kwargs["target"])
        with patch.object(gui.subprocess, "Popen", return_value=Mock(stdout=[])):
            run(argv, env, inputs)

    prefetched = {
        # Cette édition a été trouvée après la préparation initiale.
        gatherer.norm(str(kept["name"])): [printing],
        gatherer.norm(str(trailing["name"])): [cast(Item, trailing["selected"])],
    }

    def fake_download(
        printing: Item, image_dir: Path, *_args: object, **_kwargs: object
    ) -> tuple[list[str], str]:
        filename = f"{printing['id']}.png"
        with Image.new("RGB", (180, 252), "white") as image:
            image.save(image_dir / filename)
        return [filename], ""

    with (
        patch.object(sys, "argv", argv[1:]),
        patch.object(gatherer, "GathererCatalog") as catalog_factory,
        patch.object(gatherer, "download_card", side_effect=fake_download),
        patch.object(gatherer, "related_token_refs") as discovery,
        patch.object(gatherer.requests.Session, "get", side_effect=AssertionError),
    ):
        catalog = catalog_factory.return_value
        catalog.prefetch_printings.return_value = (prefetched, {})
        catalog.printings_for_oracle.return_value = [token_image]
        assert gatherer.main() == 0
        discovery.assert_not_called()
        catalog.prefetch_printings.assert_not_called()

    report = cast(list[Item], json.loads((tmp_path / "report.json").read_text("utf-8")))
    assert [(row["input_name"], row["quantity"]) for row in report] == [
        (kept["name"], 3),
        (trailing["name"], 1),
        ("Token gardé", token_quantity),
    ]
    assert report[0]["copy_image_files"] == [
        ["printing-1.png"], ["alternate.png"], ["printing-1.png"],
    ]
    assert report[1]["copy_image_files"] == [["printing-2.png"]]
    assert report[2]["copy_image_files"] == [["token-variant.png"]] * token_quantity
    assert (out / "deck-a4.pdf").is_file()



def test_quantity_stepper_can_restore_a_card_or_token_from_zero() -> None:
    for kind in ("card", "token"):
        with _hidden_app() as app:
            items = _virtual_items(1, kind=kind)
            item = items[0]
            bind_items(app, items if kind == "card" else [],
                       items if kind == "token" else [])
            minus = cast(ttk.Button, item["quantity_minus"])
            plus = cast(ttk.Button, item["quantity_plus"])
            editions = cast(ttk.Button, item["copy_choice_button"])
            assert editions.winfo_manager() == "grid"
            minus.invoke()
            _sync_virtual_tiles_now(app)
            assert item["quantity"] == 0
            assert item["copy_printing_ids"] == []
            assert minus.instate(["disabled"])
            assert app.generate_button.instate(["disabled"])
            assert item["quantity_plus"] is plus
            assert not editions.winfo_manager()
            plus.invoke()
            assert item["quantity"] == 1
            assert editions.winfo_manager() == "grid"
            assert item["copy_printing_ids"] == ["printing-0"]
            assert app.generate_button.instate(["!disabled"])
