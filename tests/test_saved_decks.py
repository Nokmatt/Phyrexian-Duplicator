"""Gestion des sauvegardes et couvertures des commandants."""

from collections.abc import Callable
from pathlib import Path
from queue import Empty, Queue
from typing import cast
from unittest.mock import patch

from PIL import Image

import gui
from src.app import deck_session
from tests.support import dynamic_attribute
from tests.test_deck_session import (
    _prepared_result,  # pyright: ignore[reportPrivateUsage]  # Fixture de sauvegarde.
    _session_payload,  # pyright: ignore[reportPrivateUsage]  # Fixture de sauvegarde.
)
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]  # Fixture Tk commune.
)


def test_saved_decks_list_and_commander_image(tmp_path: Path) -> None:
    result = _prepared_result()
    rows = cast(list[dict[str, object]], result["rows"])
    rows[0]["board"] = "commander"
    deck_session.save_session(tmp_path / "B.json", _session_payload(deck=result))
    rows[0]["board"] = "mainboard"
    deck_session.save_session(tmp_path / "A.json", _session_payload(deck=result))
    rows[0]["board"] = "commander"
    card = cast(list[dict[str, object]], result["cards"])[0]
    card["selected"] = {"id": "malformed", "image_uris": "invalid"}
    card["copy_printing_ids"] = []
    deck_session.save_session(tmp_path / "C.json", _session_payload(deck=result))
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    (tmp_path / "unrelated.txt").write_text("x", encoding="utf-8")
    seen: list[str] = []

    def download(uri: str, dest: Path, *_args: object, **_kwargs: object) -> None:
        seen.append(uri)
        dest.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (300, 420), "blue").save(dest, format="PNG")

    with _hidden_app() as app, patch.object(gui.generator, "download_image", download):
        generation = object()
        app.saved_decks_generation = generation
        worker = cast(
            Callable[[Path, object], None],
            dynamic_attribute(app, "_saved_decks_worker"),
        )
        worker(tmp_path, generation)
        events: list[tuple[str, object]] = []
        event_queue = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
        while True:
            try:
                events.append(event_queue.get_nowait())
            except Empty:
                break
        loaded = next(value for kind, value in events if kind == "saved_decks_loaded")
        ticket, records, invalid, error = cast(
            tuple[object, list[dict[str, object]], int, object], loaded
        )
        assert [record["title"] for record in records] == ["A", "B", "C"]
        assert invalid == 1 and error is None
        assert records[0]["uri"] is None
        assert records[2]["uri"] is None
        assert seen == ["https://images.example/elf-a.png"]
        install = cast(
            Callable[..., None], dynamic_attribute(app, "_saved_decks_loaded")
        )
        install(ticket, records, invalid, error)
        image = next(value for kind, value in events if kind == "saved_deck_image")
        show = cast(Callable[..., None], dynamic_attribute(app, "_saved_deck_image"))
        show(*cast(tuple[object, Path, bytes], image))
        assert records[1]["image"]
        assert (
            len(cast(dict[Path, object], dynamic_attribute(app, "saved_decks_photos")))
            == 1
        )
        app.saved_decks_view.set("list")
        render = cast(Callable[[], None], dynamic_attribute(app, "_render_saved_decks"))
        render()
        assert len(app.saved_decks_body.winfo_children()) == 3
        with patch.object(app, "_restore_session_file") as restore:
            rows = app.saved_decks_body.winfo_children()
            button = rows[1].winfo_children()[-1]
            cast(Callable[[], None], dynamic_attribute(button, "invoke"))()
            restore.assert_called_once_with(tmp_path / "B.json")
        tabs = cast(
            Callable[[], tuple[str, ...]], dynamic_attribute(app.notebook, "tabs")
        )()
        assert tabs[-1] == str(app.log_tab)
        assert tabs[-2] == str(app.decks_tab)


def test_empty_and_invalid_saved_decks_and_save_refresh(tmp_path: Path) -> None:
    with _hidden_app() as app:
        generation = object()
        app.saved_decks_generation = generation
        install = cast(
            Callable[..., None], dynamic_attribute(app, "_saved_decks_loaded")
        )
        install(generation, [], 1, None)
        assert "Aucun deck" in app.saved_decks_message.get()
        assert "1 fichier(s) invalide(s)" in app.saved_decks_message.get()
        with (
            patch.object(
                gui.filedialog,
                "asksaveasfilename",
                return_value=str(tmp_path / "a.json"),
            ),
            patch.object(app, "_save_session_file", return_value=True),
            patch.object(app, "_refresh_saved_decks") as refresh,
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
        ):
            save = cast(Callable[[], None], dynamic_attribute(app, "_export_session"))
            save()
            refresh.assert_called_once()


def test_opening_saved_deck_restores_its_choices(tmp_path: Path) -> None:
    result = _prepared_result()
    saved = tmp_path / "deck.json"
    deck_session.save_session(saved, _session_payload(deck=result))
    with (
        _hidden_app() as app,
        patch.object(app, "_queue_preview"),
        patch.object(app, "_maybe_search_placeholder_editions"),
        patch.object(app, "_schedule_quality_refresh"),
    ):
        open_deck = cast(
            Callable[[Path], None], dynamic_attribute(app, "_open_saved_deck")
        )
        open_deck(saved)
        assert app.prepared
        cards = cast(list[dict[str, object]], dynamic_attribute(app, "card_items"))
        tokens = cast(list[dict[str, object]], dynamic_attribute(app, "token_items"))
        assert cards[0]["quantity"] == 3
        assert cards[0]["copy_printing_ids"] == ["elf-a", "elf-b", "elf-b"]
        assert cards[0]["face_mode"] == "front"
        assert tokens[0]["quantity"] == 2
