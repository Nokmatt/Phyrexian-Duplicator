"""Gestion des sauvegardes et couvertures des commandants."""

from collections.abc import Callable
from pathlib import Path
from queue import Empty, Queue
from threading import Event
from typing import cast
from unittest.mock import patch

from PIL import Image

import gui
from src.app import deck_session
from src.app.infra import saved_decks
from tests.support import dynamic_attribute
from tests.test_deck_session import (
    _prepared_result,  # pyright: ignore[reportPrivateUsage]  # Fixture de sauvegarde.
    _session_payload,  # pyright: ignore[reportPrivateUsage]  # Fixture de sauvegarde.
)
from tests.test_edition_previews import wait_for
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

    with (
        patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
        patch.object(gui, "PREVIEW_DIR", tmp_path / "previews"),
        patch.object(
            gui.DeckPrintApp, "_default_decks_directory", return_value=tmp_path
        ),
        patch.object(gui.generator, "download_image", download),
        _hidden_app() as app,
    ):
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
            refresh.assert_not_called()
            app.notebook.tk.call(str(app.notebook), "select", str(app.decks_tab))
            changed = dynamic_attribute(app, "_saved_decks_tab_changed")
            cast(Callable[[], None], changed)()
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


def test_saved_cover_survives_reload_and_old_commander_decks_still_work(
    tmp_path: Path,
) -> None:
    result = _prepared_result()
    card = cast(list[dict[str, object]], result["cards"])[0]
    card["board"] = "commander"
    commander = saved_decks.commander_cover(result)
    assert commander and commander["id"] == "elf-a"
    cover = {"id": "chosen", "image_uris": {"png": "https://images.example/chosen.png"}}
    deck_session.save_session(
        tmp_path / "chosen.json", _session_payload(deck=result, cover=cover)
    )
    deck_session.save_session(tmp_path / "old.json", _session_payload(deck=result))
    records, invalid = saved_decks.load_saved_decks(tmp_path)
    assert invalid == 0
    assert records[0][1] == cover
    assert records[1][1] == commander


def test_save_without_commander_asks_for_cover_and_persists_it(tmp_path: Path) -> None:
    result = _prepared_result()
    with _hidden_app() as app, patch.object(app, "_queue_preview"):
        install = cast(
            Callable[..., None], dynamic_attribute(app, "_install_preparation")
        )
        install(result)
        chosen = {
            "id": "chosen",
            "image_uris": {"png": "https://images.example/chosen.png"},
        }
        dest = tmp_path / "deck.json"
        with (
            patch.object(gui.filedialog, "asksaveasfilename", return_value=str(dest)),
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
            patch.object(app, "_choose_deck_cover", return_value=chosen) as choose,
            patch.object(app, "_refresh_saved_decks"),
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_export_session"))()
        choose.assert_called_once()
        assert deck_session.load_session(dest)["cover"] == chosen


def test_save_with_commander_uses_default_without_prompt(tmp_path: Path) -> None:
    result = _prepared_result()
    cast(list[dict[str, object]], result["rows"])[0]["board"] = "commander"
    with _hidden_app() as app, patch.object(app, "_queue_preview"):
        install = cast(
            Callable[..., None], dynamic_attribute(app, "_install_preparation")
        )
        install(result)
        dest = tmp_path / "deck.json"
        with (
            patch.object(gui.filedialog, "asksaveasfilename", return_value=str(dest)),
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
            patch.object(app, "_choose_deck_cover") as choose,
            patch.object(app, "_refresh_saved_decks"),
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_export_session"))()
        choose.assert_not_called()
        cover = cast(dict[str, object], deck_session.load_session(dest)["cover"])
        assert cover["id"] == "elf-a"


def test_cancel_cover_picker_does_not_save(tmp_path: Path) -> None:
    result = _prepared_result()
    with _hidden_app() as app, patch.object(app, "_queue_preview"):
        cast(Callable[..., None], dynamic_attribute(app, "_install_preparation"))(
            result
        )
        dest = tmp_path / "deck.json"
        with (
            patch.object(gui.filedialog, "asksaveasfilename", return_value=str(dest)),
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
            patch.object(app, "_choose_deck_cover", return_value=None),
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_export_session"))()
        assert not dest.exists()


def test_saved_deck_grid_uses_compact_tiles_and_larger_cover(tmp_path: Path) -> None:
    result = _prepared_result()
    cast(list[dict[str, object]], result["rows"])[0]["board"] = "commander"
    deck_session.save_session(tmp_path / "deck.json", _session_payload(deck=result))

    def download(uri: str, dest: Path, *_args: object, **_kwargs: object) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (400, 560), "blue").save(dest, format="PNG")

    with (
        patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
        patch.object(gui, "PREVIEW_DIR", tmp_path / "previews"),
        patch.object(
            gui.DeckPrintApp, "_default_decks_directory", return_value=tmp_path
        ),
        patch.object(gui.generator, "download_image", download),
        _hidden_app() as app,
    ):
        app.root.deiconify()
        cast(Callable[[object], object], dynamic_attribute(app.notebook, "select"))(
            app.decks_tab
        )
        app.root.geometry("1100x800")
        app.root.update()
        generation = object()
        app.saved_decks_generation = generation
        cast(Callable[..., None], dynamic_attribute(app, "_saved_decks_worker"))(
            tmp_path, generation
        )
        events = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "saved_decks_loaded":
                cast(
                    Callable[..., None], dynamic_attribute(app, "_saved_decks_loaded")
                )(*cast(tuple[object, ...], value))
            elif kind == "saved_deck_image":
                cast(Callable[..., None], dynamic_attribute(app, "_saved_deck_image"))(
                    *cast(tuple[object, ...], value)
                )
        app.root.update()
        photo = cast(dict[Path, object], dynamic_attribute(app, "saved_decks_photos"))[
            tmp_path / "deck.json"
        ]
        assert cast(Callable[[], int], dynamic_attribute(photo, "width"))() == 190
        tile = app.saved_decks_body.winfo_children()[0]
        assert tile.winfo_width() <= 220
        assert tile.winfo_height() <= 340


def test_color_identity_uses_all_cards_and_ignores_removed_copies() -> None:
    deck: dict[str, object] = {
        "cards": [
            {"quantity": 1, "selected": {"id": "a", "color_identity": ["U", "B"]}},
            {
                "quantity": 2,
                "selected": {
                    "id": "b",
                    "colors": [{"colorCode": "R"}],
                    "oracleManaText": "2R",
                },
            },
            {"quantity": 0, "selected": {"id": "c", "color_identity": ["W"]}},
        ]
    }
    assert saved_decks.deck_colors(deck) == ("U", "B", "R")


def test_gatherer_lands_faces_and_reminder_text() -> None:
    assert saved_decks.printing_colors(
        {
            "oracleType": "Land",
            "oracleSubtype": "Island Forest",
            "oracleText": "{T}: Add {U} or {G}.",
        }
    ) == {"U", "G"}
    assert saved_decks.printing_colors(
        {
            "oracleType": "Creature",
            "oracleSubtype": "Forest",
            "oracleText": "(You may pay {R}.)",
            "card_faces": [{"oracleManaText": "1W/U"}],
        }
    ) == {"W", "U"}
    assert (
        saved_decks.printing_colors({"color_identity": [], "oracleText": "{R}"})
        == set()
    )


def test_color_icons_appear_in_both_saved_deck_views(tmp_path: Path) -> None:
    result = _prepared_result()
    card = cast(list[dict[str, object]], result["cards"])[0]
    for printing in cast(list[dict[str, object]], card["candidates"]):
        printing["color_identity"] = ["U", "B", "R"]
    deck_session.save_session(tmp_path / "deck.json", _session_payload(deck=result))
    records, invalid = saved_decks.load_saved_decks(tmp_path)
    assert invalid == 0 and records[0][2] == ("U", "B", "R")
    with _hidden_app() as app:
        generation = object()
        app.saved_decks_generation = generation
        record = {
            "path": tmp_path / "deck.json",
            "title": "Deck",
            "uri": None,
            "image": None,
            "colors": records[0][2],
        }
        cast(Callable[..., None], dynamic_attribute(app, "_saved_decks_loaded"))(
            generation, [record], 0, None
        )
        for mode in ("grid", "list"):
            app.saved_decks_view.set(mode)
            cast(Callable[[], None], dynamic_attribute(app, "_render_saved_decks"))()
            tile = app.saved_decks_body.winfo_children()[0]
            button = tile.winfo_children()[-1]
            assert button.cget("image")


def test_library_index_reuses_summaries_and_updates_only_changed_decks(
    tmp_path: Path,
) -> None:
    decks = tmp_path / "decks"
    first, second = decks / "Premier.json", decks / "Second.json"
    index = tmp_path / "cache" / "saved-decks-index.json"
    payload = _session_payload(deck=_prepared_result())
    for path in (first, second):
        deck_session.save_session(path, payload)
    expected = saved_decks.load_saved_decks(decks, index_path=index)
    with patch.object(
        deck_session, "load_session", wraps=deck_session.load_session
    ) as load:
        assert saved_decks.load_saved_decks(decks, index_path=index) == expected
        load.assert_not_called()
        deck_session.save_session(first, dict(payload, source="Deck modifié"))
        second.unlink()
        records, invalid = saved_decks.load_saved_decks(decks, index_path=index)
        assert invalid == 0 and [record[0] for record in records] == [first]
        load.assert_called_once_with(first)


def test_library_shows_progress_until_the_cover_is_loaded(tmp_path: Path) -> None:
    decks = tmp_path / "decks"
    result = _prepared_result()
    cast(list[dict[str, object]], result["rows"])[0]["board"] = "commander"
    deck_session.save_session(decks / "A.json", _session_payload(deck=result))
    deck_session.save_session(decks / "B.json", _session_payload(deck=result))
    release = Event()

    def load_cover(_uri: str) -> None:
        assert release.wait(5)

    with (
        patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
        patch.object(gui.DeckPrintApp, "_default_decks_directory", return_value=decks),
        patch.object(gui.DeckPrintApp, "_load_saved_deck_cover", side_effect=load_cover)
        as cover,
        _hidden_app() as app,
    ):
        select = cast(
            Callable[[object], object], dynamic_attribute(app.notebook, "select")
        )
        bar = cast(gui.ttk.Progressbar, dynamic_attribute(app, "saved_decks_progress"))
        try:
            select(app.decks_tab)
            wait_for(
                app.root, lambda: "couvertures · 0/2" in app.saved_decks_message.get()
            )
            assert bar.winfo_manager() == "pack"
            assert len(app.saved_decks_body.winfo_children()) == 2
        finally:
            release.set()
        wait_for(app.root, lambda: not bar.winfo_manager())
        assert app.saved_decks_message.get() == "2 deck(s) enregistré(s)."
        cover.assert_called_once_with("https://images.example/elf-a.png")


def test_long_deck_names_fit_in_both_views(tmp_path: Path) -> None:
    title = "W" * 170
    with _hidden_app() as app:
        app.root.deiconify()
        select = cast(
            Callable[[object], object], dynamic_attribute(app.notebook, "select")
        )
        with patch.object(app, "_refresh_saved_decks"):
            select(app.decks_tab)
            app.root.update()
        generation = object()
        app.saved_decks_generation = generation
        record = {
            "path": tmp_path / "deck.json", "title": title, "uri": None, "image": None,
            "colors": ("W", "U", "B", "R", "G"),
        }
        cast(Callable[..., None], dynamic_attribute(app, "_saved_decks_loaded"))(
            generation, [record], 0, None
        )
        for mode in ("grid", "list"):
            app.saved_decks_view.set(mode)
            cast(Callable[[], None], dynamic_attribute(app, "_render_saved_decks"))()
            app.root.update()
            tile = app.saved_decks_body.winfo_children()[0]
            button = tile.winfo_children()[-1]
            assert str(button.cget("text")).endswith("…")
            assert dynamic_attribute(button, "action_hint_text") == title
            assert button.winfo_reqwidth() <= button.winfo_width()
            assert button.winfo_x() + button.winfo_width() <= tile.winfo_width()


def test_library_index_invalidates_when_an_image_is_removed(tmp_path: Path) -> None:
    decks = tmp_path / "decks"
    image = tmp_path / "image.png"
    Image.new("RGB", (40, 56), "blue").save(image)
    path = decks / "Deck.json"
    index = tmp_path / "cache" / "saved-decks-index.json"
    deck_session.save_session(path, _session_payload(custom_back=image.as_uri()))
    # Accept a third-party JSON writer that Unicode-escapes the asset reference.
    raw = path.read_text(encoding="utf-8")
    escaped = raw.replace("custom-asset:", r"\u0063ustom-asset:")
    path.write_text(escaped, encoding="utf-8")
    records, invalid = saved_decks.load_saved_decks(decks, index_path=index)
    assert len(records) == 1 and invalid == 0
    for asset in (decks / "Deck_assets").iterdir():
        asset.unlink()
    (decks / "Deck_assets").rmdir()
    assert saved_decks.load_saved_decks(decks, index_path=index) == ([], 1)
