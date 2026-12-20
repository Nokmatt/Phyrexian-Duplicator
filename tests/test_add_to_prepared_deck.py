"""Ajouter des cartes à une préparation existante, de la fenêtre à l’export."""

from __future__ import annotations

import json
import sys
import tkinter as tk
from collections.abc import Callable, Iterator
from pathlib import Path
from queue import Queue
from threading import Event
from tkinter import ttk
from typing import Protocol, cast
from unittest.mock import Mock, patch

import pytest
from PIL import Image

import gatherer
import gui
from tests.support import dynamic_attribute
from tests.test_edition_previews import choose_edition, finish_dialog
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _install_virtual_items,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)

Item = dict[str, object]


class DecklistParser(Protocol):
    def __call__(self, text: str, *, allow_bare_names: bool = False) -> list[Item]: ...


parse_list_text = cast(DecklistParser, dynamic_attribute(gatherer, "parse_list_text"))


def visible_widgets(widget: tk.Misc) -> Iterator[tk.Misc]:
    for child in widget.winfo_children():
        yield child
        yield from visible_widgets(child)


WRAPPED_DECK = (
    "Sephiroth, Fabled SOLDIER // Sephiroth\n"
    "One-Winged Angel ou Sephiroth\n"
    "Fabled SOLDIER \n"
    "Trône de la Capitaine sinistre\n"
    "Boggart au bâton vipérin"
)


def test_pasted_wrapped_alias_is_one_card_and_preserves_line_numbers() -> None:
    """Le texte copié tel quel représente trois cartes, sans quantité explicite."""
    rows = parse_list_text(WRAPPED_DECK, allow_bare_names=True)
    assert [(row["input_name"], row["quantity"], row["line"]) for row in rows] == [
        ("Sephiroth, Fabled SOLDIER", 1, 1),
        ("Trône de la Capitaine sinistre", 1, 4),
        ("Boggart au bâton vipérin", 1, 5),
    ]


def test_wrapped_alias_keeps_quantity_section_and_explicit_repeats() -> None:
    """Une autre carte peut avoir la même présentation et de vrais doublons."""
    rows = parse_list_text(
        "//Commander\r\n2x Nicol Bolas, the Ravager // Nicol Bolas\r\n"
        "the Arisen OU Nicol Bolas\r\nthe Ravager\r\n"
        "//Deck\r\nIsland\r\nIsland",
        allow_bare_names=True,
    )
    assert [(row["input_name"], row["quantity"], row["board"]) for row in rows] == [
        ("Nicol Bolas, the Ravager", 2, "commander"),
        ("Island", 1, "mainboard"),
        ("Island", 1, "mainboard"),
    ]


def test_paste_keeps_distinct_cards_and_normalizes_clipboard_unicode() -> None:
    """Deux faces complètes n'absorbent ni la ligne suivante ni une section."""
    rows = parse_list_text(
        "Fire // Ice\nWear // Tear\nPile ou Face\n//Tokens\nTreasure\n"
        "//Deck\nBo\u200bggart au ba\u0302ton vipe\u0301rin",
        allow_bare_names=True,
    )
    assert [row["input_name"] for row in rows] == [
        "Fire // Ice", "Wear // Tear", "Pile ou Face", "Treasure",
        "Boggart au bâton vipérin",
    ]
    assert rows[3]["board"] == "tokens"


def test_alias_does_not_consume_a_quantity_or_a_different_name() -> None:
    rows = parse_list_text(
        "Fire // Ice\n2 Mountain ou Fire\nWear // Tear ou Other\n"
        "Commander: Nicol Bolas, the Ravager // Nicol Bolas, the Arisen "
        "ou Nicol Bolas, the Ravager",
        allow_bare_names=True,
    )
    assert [row["input_name"] for row in rows] == [
        "Fire // Ice", "Mountain ou Fire", "Wear // Tear ou Other",
        "Nicol Bolas, the Ravager",
    ]
    assert rows[-1]["board"] == "commander"


@pytest.mark.parametrize("append", [False, True])
def test_wrapped_alias_is_resolved_before_catalog_queries(append: bool) -> None:
    """Les deux parcours interrogent les catalogues uniquement pour les vrais noms."""
    names = [
        "Sephiroth, Fabled SOLDIER", "Trône de la Capitaine sinistre",
        "Boggart au bâton vipérin",
    ]
    catalog = Mock()
    catalog.iter_printings.return_value = [
        (name, [{"id": name, "name": name, "lang": "fr",
                 "image_uris": {"png": "https://example.org/card.png"}}], None)
        for name in names
    ]
    catalog.printings_for_language.return_value = []
    with (
        _hidden_app() as app,
        patch.object(gui.generator, "GathererCatalog", return_value=catalog),
        patch.object(gui.generator, "scryfall_printings_for_name", return_value=[]),
    ):
        worker = cast(Callable[..., None], dynamic_attribute(app, "_prepare_worker"))
        worker(WRAPPED_DECK, False, False, {"fr", "en"}, append=append)
        catalog.iter_printings.assert_called_once_with(names, cancel=None)
        events = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
        kind, payload = list(events.queue)[-1]
        assert kind == ("cards_added" if append else "prepared")
        cards = cast(list[Item], cast(Item, payload)["cards"])
        assert [card["name"] for card in cards] == names
        assert all(card["selected"] and card["candidates"] for card in cards)


def test_append_syntax_defaults_to_one_copy_and_keeps_decklist_sections() -> None:
    rows = parse_list_text(
        '# Nouvelle liste\nSol Ring\n2x Forest (M21) 313\ncommander: "Savra"\n'
        "//Tokens\nTreasure",
        allow_bare_names=True,
    )
    assert [(row["input_name"], row["quantity"], row["board"]) for row in rows] == [
        ("Sol Ring", 1, "mainboard"),
        ("Forest", 2, "mainboard"),
        ("Savra", 1, "commander"),
        ("Treasure", 1, "tokens"),
    ]
    assert parse_list_text("Sol Ring") == []


def test_add_cards_dialog_prepares_new_entries_and_preserves_export_choices(
    tmp_path: Path,
) -> None:
    first, new = _virtual_items(2)
    original, discovered = _virtual_items(2, kind="token")
    original.update(oracle_id="already-known", quantity=0)
    token_printing = dict(
        cast(Item, discovered["selected"]), id="token-print", name="New token",
        oracle_id="new-token", isToken=True,
    )
    discovered.update(
        oracle_id="new-token", name="New token", quantity=2,
        selected=token_printing, candidates=[token_printing],
    )
    first_printing = cast(Item, first["selected"])
    alternate = dict(first_printing, id="first-alt")
    first.update(
        quantity=2, copy_printing_ids=["first-alt", "printing-0"],
        candidates=[first_printing, alternate], face_mode="back",
    )
    duplicate = dict(first, quantity=3)
    new["quantity"] = 1

    with _hidden_app() as app:
        assert app.add_cards_button.instate(["disabled"])
        _install_virtual_items(app, [first], [original])
        app.prepared_languages = frozenset({"fr"})
        app.language_fr.set(False)
        app.include_tokens.set(False)
        old_index = first["grid_index"]
        app.add_cards_button.invoke()
        dialog = next(
            widget for widget in app.root.winfo_children()
            if isinstance(widget, tk.Toplevel)
        )
        text = next(w for w in visible_widgets(dialog) if isinstance(w, tk.Text))
        text.insert("1.0", "3 Test Creature 0\nTest Creature 1")
        submit = next(
            w for w in visible_widgets(dialog)
            if isinstance(w, ttk.Button) and w.cget("text") == "Ajouter"
        )

        queue = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))

        def work(
            source: str, url: bool, tokens: bool, languages: set[str], *,
            append: bool, cancel: Event,
        ) -> None:
            rows = parse_list_text(source, allow_bare_names=True)
            assert not url and tokens and languages == {"fr"} and append
            assert not cancel.is_set()
            queue.put(("cards_added", {
                "rows": rows, "cards": [duplicate, new],
                "tokens": [dict(original, quantity=1), discovered], "catalog": None,
            }))

        with (
            patch.object(app, "_prepare_worker", side_effect=work) as prepare,
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
        ):
            submit.invoke()
            assert app.add_cards_button.instate(["disabled"])
            assert app.generate_button.instate(["disabled"])
            assert app.worker is not None
            app.worker.join(5)
            prepare.assert_called_once()
            assert not app.worker.is_alive()
            poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
            poll()

        cards = cast(list[Item], dynamic_attribute(app, "card_items"))
        assert cards[0] is first
        assert first["grid_index"] == old_index and first["face_mode"] == "back"
        assert first["copy_printing_ids"] == ["first-alt", "printing-0", "printing-0",
                                             "printing-0", "printing-0"]
        assert new["index"] == 1 and new["grid_index"] != old_index
        assert dynamic_attribute(app, "token_items") == [original, discovered]
        assert original["quantity"] == 0
        rows = cast(list[Item], dynamic_attribute(app, "rows"))
        printable = gui.printable_card_entries(rows, cards)
        assert [row["quantity"] for row, _ in printable] == [5, 1]
        assert not app.add_cards_button.instate(["disabled"])

        out = tmp_path / "output"
        app.output_dir.set(str(out))
        app.pdf_name.set("Mon deck : test")
        with (
            patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
            patch.object(gui.threading, "Thread") as thread,
        ):
            app.generate()
        argv, env, inputs = thread.call_args.kwargs["args"]
        run = cast(Callable[..., None], thread.call_args.kwargs["target"])
        with patch.object(gui.subprocess, "Popen", return_value=Mock(stdout=[])):
            run(argv, env, inputs)
        assert "--include-tokens" in cast(list[str], argv)
        prepared, selections = [json.loads(contents) for _, contents in inputs]
        assert [(row["input_name"], row["quantity"]) for row in prepared["rows"]] == [
            ("Test Creature 0", 5), ("Test Creature 1", 1),
        ]
        assert [item["name"] for item in prepared["tokens"]] == ["New token"]
        assert selections["card_copies"]["0"] == first["copy_printing_ids"]

    def fake_download(
        printing: Item, image_dir: Path, *_args: object, **_kwargs: object,
    ) -> tuple[list[str], str]:
        filename = f"{printing['id']}.png"
        with Image.new("RGB", (750, 1050), "white") as image:
            image.save(image_dir / filename)
        return [filename], ""

    with (
        patch.object(sys, "argv", argv[1:]),
        patch.object(gatherer, "GathererCatalog"),
        patch.object(gatherer, "download_card", side_effect=fake_download),
    ):
        assert gatherer.main() == 0

    report = cast(list[Item], json.loads((tmp_path / "report.json").read_text("utf-8")))
    assert [(row["input_name"], row["quantity"]) for row in report] == [
        ("Test Creature 0", 5), ("Test Creature 1", 1), ("New token", 2),
    ]
    pdf = (out / "Mon deck - test.pdf").read_bytes()
    assert pdf.startswith(b"%PDF-")
    assert pdf.count(b"/Type /Page\n") == 1
    assert {path.name for path in out.iterdir()} == {"Mon deck - test.pdf"}


def test_append_worker_keeps_existing_cards_and_handles_empty_input() -> None:
    with _hidden_app() as app:
        original = _virtual_items(1)[0]
        _install_virtual_items(app, [original])
        catalog = Mock()
        catalog.iter_printings.return_value = [("Sol Ring", [], None)]
        app.prepared_catalog = catalog
        worker = cast(Callable[..., None], dynamic_attribute(app, "_prepare_worker"))
        with patch.object(app, "_prepare_card", return_value=_virtual_items(1)[0]):
            worker("Sol Ring", False, False, {"fr"}, append=True)
        queue = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
        events: list[tuple[str, object]] = []
        while not queue.empty():
            events.append(queue.get_nowait())
        assert all(kind != "prepared_item" for kind, _ in events)
        kind, result = events[-1]
        assert kind == "cards_added"
        payload = cast(Item, result)
        assert cast(list[Item], payload["rows"])[0]["input_name"] == "Sol Ring"
        assert payload["catalog"] is catalog

        worker("0 Sol Ring\n# Commentaire", False, False, {"fr"}, append=True)
        with patch.object(gui.messagebox, "showerror") as warning:
            poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
            poll()
        warning.assert_called_once()
        assert cast(list[Item], dynamic_attribute(app, "card_items"))[0] is original
        assert not app.generate_button.instate(["disabled"])



@pytest.mark.parametrize("moxfield", [False, True])
@pytest.mark.parametrize("bare_names", [False, True])
def test_preparation_installs_commander_cards_and_tokens(
    moxfield: bool, bare_names: bool, tmp_path: Path,
) -> None:
    source = (
        "//Commander\nSavra\n2 Forest\n\n//Tokens\nTreasure"
        if bare_names else "Commander: Savra\n2 Forest\n\n//Tokens\n1 Treasure"
    )
    commander, forest = _virtual_items(2)
    commander.update(name="Savra", kind="card", index=0, board="commander")
    forest.update(name="Forest", kind="card", index=1, quantity=2, board="mainboard")
    token = _virtual_items(1, kind="token")[0]
    token.update(name="Treasure", kind="token", index=0, oracle_id="treasure")
    cast(Item, token["selected"]).update(id="treasure-print", name="Treasure")
    printing = cast(Item, forest["selected"])
    forest["candidates"] = [printing, dict(printing, id="forest-alternate")]
    with _hidden_app() as app:
        catalog = Mock()
        catalog.iter_printings.return_value = [
            ("Savra", [], None), ("Forest", [], None),
        ]
        catalog.related_token_refs.return_value = {}
        app.deck_text.insert("1.0", source)
        if moxfield:
            app.mode.set("moxfield")
            app.moxfield_url.set("https://moxfield.com/decks/example")

        def resolve(_catalog: object, row: Item, *_args: object) -> Item:
            return {"Savra": commander, "Forest": forest}[str(row["input_name"])]

        parsed = parse_list_text(source, allow_bare_names=True)
        with (
            patch.object(gui.generator, "GathererCatalog", return_value=catalog),
            patch.object(gui.generator, "parse_deck_url", return_value=parsed),
            patch.object(app, "_prepare_card", side_effect=resolve),
            patch.object(app, "_prepare_token", return_value=token),
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
            patch.object(app, "_schedule_quality_refresh"),
            patch.object(gui.messagebox, "showerror") as error,
        ):
            app.prepare()
            assert app.worker is not None
            app.worker.join(5)
            assert not app.worker.is_alive()
            poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
            queue = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
            while not queue.empty():
                poll()
            assert error.call_args is None, error.call_args

        assert app.prepared
        assert app.continue_button.instate(["!disabled"])
        sections = cast(list[Item], dynamic_attribute(app, "preview_layout_sections"))
        assert [section["title"] for section in sections] == [
            "Commandant (1)", "Cr\N{LATIN SMALL LETTER E WITH ACUTE}atures (2)",
            "Tokens (1)",
        ]
        if not moxfield:
            _edit_preparation_and_export(app, tmp_path)


def _edit_preparation_and_export(app: gui.DeckPrintApp, tmp_path: Path) -> None:
    commander, forest = cast(list[Item], dynamic_attribute(app, "card_items"))
    open_editions = cast(
        Callable[[str, int], None], dynamic_attribute(app, "_open_copy_editions")
    )
    set_quantity = cast(
        Callable[[Item, int], None], dynamic_attribute(app, "_set_preview_quantity")
    )
    with (
        patch.object(app, "_queue_preview"),
        patch.object(app, "_schedule_variant_scan"),
        patch.object(app, "_maybe_search_placeholder_editions"),
        patch.object(app, "_schedule_quality_refresh"),
    ):
        app.quality_enabled = False
        open_editions("card", int(str(forest["grid_index"])))
        state = cast(Item, dynamic_attribute(app, "copy_popup_state"))
        choose_edition(app, 0, 1)
        finish_dialog(state, "Appliquer")
        assert cast(list[str], forest["copy_printing_ids"])[0] == "forest-alternate"
        set_quantity(forest, 3)
        set_quantity(commander, 0)
    out = tmp_path / "pdf"
    app.output_dir.set(str(out))
    app.pdf_name.set("integration.pdf")
    app.continue_button.invoke()
    with (
        patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
        patch.object(gui.threading, "Thread") as thread,
    ):
        app.generate()
    argv, env, inputs = thread.call_args.kwargs["args"]
    run = cast(Callable[..., None], thread.call_args.kwargs["target"])
    with patch.object(gui.subprocess, "Popen", return_value=Mock(stdout=[])):
        run(argv, env, inputs)

    def download(printing: Item, image_dir: Path, *_a: object, **_kw: object):
        name = f"{printing['id']}.png"
        with Image.new("RGB", (750, 1050), "white") as image:
            image.save(image_dir / name)
        return [name], ""

    with (
        patch.object(sys, "argv", argv[1:]),
        patch.object(gatherer, "GathererCatalog"),
        patch.object(gatherer, "download_card", side_effect=download),
    ):
        assert gatherer.main() == 0
    report = cast(list[Item], json.loads((tmp_path / "report.json").read_text("utf-8")))
    assert [(row["input_name"], row["quantity"]) for row in report] == [
        ("Forest", 3), ("Treasure", 1),
    ]
    assert (out / "integration.pdf").read_bytes().count(b"/Type /Page\n") == 1


@pytest.mark.parametrize("append", [False, True])
def test_resolved_token_stays_a_token_when_associated_tokens_are_off(
    append: bool,
) -> None:
    token = _virtual_items(1)[0]
    printing = cast(Item, token["selected"])
    printing["type_line"] = "Token Artifact"
    token.update(name="Treasure", quantity=3)
    with _hidden_app() as app:
        catalog = Mock()
        catalog.iter_printings.return_value = [("Treasure", [], None)]
        worker = cast(Callable[..., None], dynamic_attribute(app, "_prepare_worker"))
        with (
            patch.object(gui.generator, "GathererCatalog", return_value=catalog),
            patch.object(app, "_prepare_card", return_value=token),
        ):
            worker("3 Treasure", False, False, {"en"}, append=append)
        queue = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
        events: list[tuple[str, object]] = []
        while not queue.empty():
            events.append(queue.get_nowait())
        kind, payload = events[-1]
        assert kind == ("cards_added" if append else "prepared")
        result = cast(Item, payload)
        assert result["rows"] == result["cards"] == []
        assert result["tokens"] == [token]
    assert (token["kind"], token["board"], token["quantity"]) == ("token", "token", 3)
    catalog.related_token_refs.assert_not_called()


def test_token_detection_uses_type_metadata_on_every_face() -> None:
    assert gui.has_token_type({"card_faces": [{}, {"type_line": "toKEN Creature"}]})
    assert gui.has_token_type({"compositeCard": {"instanceTypeLine": "Token Artifact"}})
    assert not gui.has_token_type(
        {"name": "Token", "oracle_text": "Create a token.", "type_line": "Creature"}
    )
    assert not gui.has_token_type({"type_line": "Tokenized Creature"})


def test_decklist_example_is_valid_without_being_editor_content() -> None:
    example = parse_list_text(gui.DECKLIST_EXAMPLE)
    assert [(row["quantity"], row["board"]) for row in example] == [
        (1, "commander"), (1, "mainboard"), (4, "mainboard"),
    ]
    with _hidden_app() as app:
        label = app.decklist_example
        assert label.winfo_manager() == "place"
        assert not app.deck_text.get("1.0", "end-1c")
        with patch.object(gui.messagebox, "showerror") as warning:
            app.prepare()
        assert warning.call_args.args[0] == "Decklist vide"
        app.deck_text.insert("1.0", "1 Forest")
        app.root.update()
        assert not label.winfo_manager()
        app.deck_text.delete("1.0", "end")
        app.root.update()
        assert label.winfo_manager() == "place"
