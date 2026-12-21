from __future__ import annotations

import json
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import pytest

import gui
from src.app import deck_session
from tests.support import dynamic_attribute, set_dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("frozen", [False, True])
def test_deck_dialogs_default_to_decks_next_to_project_or_executable(
    tmp_path: Path,
    frozen: bool,
) -> None:
    project, install = tmp_path / "source", tmp_path / "installed"
    project.mkdir()
    install.mkdir()
    with (
        _hidden_app() as app,
        patch.object(gui, "BASE_DIR", project),
        patch.object(gui, "FROZEN", frozen),
        patch.object(gui.sys, "executable", str(install / "Phyrexian-Duplicator.exe")),
        patch.object(gui.filedialog, "asksaveasfilename", return_value="") as save,
        patch.object(gui.filedialog, "askopenfilename", return_value="") as open_deck,
    ):
        for method in ("_export_session", "_browse_session"):
            action = cast(Callable[[], None], dynamic_attribute(app, method))
            action()
        expected = (install if frozen else project) / "decks"
        assert expected.is_dir()
        assert save.call_args.kwargs["initialdir"] == str(expected)
        assert open_deck.call_args.kwargs["initialdir"] == str(expected)


def _printing(card_id: str) -> dict[str, object]:
    return {
        "id": card_id,
        "type_line": "Creature — Elf",
        "image_uris": {"png": f"https://images.example/{card_id}.png"},
    }


def _prepared_result() -> dict[str, object]:
    first, second = _printing("elf-a"), _printing("elf-b")
    card: dict[str, object] = {
        "kind": "card",
        "index": 0,
        "name": "Llanowar Elves",
        "quantity": 3,
        "board": "mainboard",
        "selected": second,
        "candidates": [first, second],
        "warning": "",
        "face_mode": "front",
        "copy_printing_ids": ["elf-a", "elf-b", "elf-b"],
    }
    token_printing = _printing("goblin")
    token: dict[str, object] = {
        "kind": "token",
        "index": 0,
        "name": "Goblin",
        "quantity": 2,
        "selected": token_printing,
        "candidates": [token_printing],
        "warning": "",
    }
    return {
        "rows": [{"input_name": "Llanowar Elves", "quantity": 3}],
        "cards": [card],
        "tokens": [token],
        "include_tokens": True,
        "languages": ["en", "fr"],
        "source": "3 Llanowar Elves",
        "is_url": False,
    }


def _session_payload(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "source": "1 Forest",
        "url": "",
        "is_url": False,
        "include_tokens": True,
        "languages": ["en", "fr"],
        "output": "pdfs",
        "pdf_name": "deck.pdf",
        "auto_pdf_name": "deck.pdf",
        "pending": None,
        "deck": None,
    }
    payload.update(changes)
    return payload


def test_save_and_load_keep_snapshot_without_runtime_state(tmp_path: Path) -> None:
    """La sauvegarde garde les choix du deck mais pas les objets Tk ni les tâches."""
    item = cast(list[dict[str, object]], _prepared_result()["cards"])[0]
    item["grid_index"] = 4
    item["preview_requested"] = True
    snapshot = deck_session.snapshot_item(item)
    assert "grid_index" not in snapshot and "preview_requested" not in snapshot
    assert snapshot["copy_printing_ids"] == ["elf-a", "elf-b", "elf-b"]

    path = tmp_path / "nested" / "deck.json"
    deck_session.save_session(path, _session_payload(source="3 Llanowar Elves"))

    loaded = deck_session.load_session(path)
    assert loaded["version"] == deck_session.VERSION
    assert loaded["source"] == "3 Llanowar Elves"
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {**_session_payload(), "version": 2},
        {**_session_payload(pdf_name=None), "version": 1},
        {**_session_payload(pending={"source": "x", "is_url": False}), "version": 1},
        {
            **_session_payload(
                deck={"rows": [], "cards": [{"name": "x"}], "tokens": []}
            ),
            "version": 1,
        },
        {
            **_session_payload(partial_cards=[{"name": "x", "quantity": "2"}]),
            "version": 1,
        },
    ],
)
def test_load_rejects_unknown_or_invalid_files(tmp_path: Path, payload: object) -> None:
    """Un fichier corrompu est refusé avant de remplacer le deck affiché."""
    path = tmp_path / "deck.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError):
        deck_session.load_session(path)


def _install(app: gui.DeckPrintApp, result: dict[str, object]) -> None:
    install = cast(
        Callable[[dict[str, object]], None],
        dynamic_attribute(app, "_install_preparation"),
    )
    install(result)


def test_saved_deck_reopens_with_quantities_editions_and_copy_choices(
    tmp_path: Path,
) -> None:
    """Un deck rouvert garde quantités, tokens, éditions et choix par exemplaire."""
    path = tmp_path / "deck.json"
    with (
        patch.object(gui.DeckPrintApp, "_queue_preview"),
        patch.object(gui.DeckPrintApp, "_maybe_search_placeholder_editions"),
        patch.object(gui.DeckPrintApp, "_schedule_quality_refresh"),
    ):
        with _hidden_app() as app:
            app.quality_enabled = False
            _install(app, _prepared_result())
            app.output_dir.set(str(tmp_path / "pdfs"))
            save = cast(
                Callable[[Path], bool], dynamic_attribute(app, "_save_session_file")
            )
            assert save(path)

        with _hidden_app() as restored:
            restore = cast(
                Callable[[Path], None],
                dynamic_attribute(restored, "_restore_session_file"),
            )
            restore(path)

            assert restored.prepared
            assert restored.output_dir.get() == str(tmp_path / "pdfs")
            cards = cast(
                list[dict[str, object]], dynamic_attribute(restored, "card_items")
            )
            tokens = cast(
                list[dict[str, object]], dynamic_attribute(restored, "token_items")
            )
            card = cards[0]
            assert card["quantity"] == 3
            assert cast(dict[str, object], card["selected"])["id"] == "elf-b"
            assert card["copy_printing_ids"] == ["elf-a", "elf-b", "elf-b"]
            assert card["face_mode"] == "front"
            assert [token["name"] for token in tokens] == ["Goblin"]
            assert tokens[0]["quantity"] == 2


def test_saved_token_gains_french_art_without_losing_choices(tmp_path: Path) -> None:
    result = _prepared_result()
    token = cast(list[dict[str, object]], result["tokens"])[0]
    token.update(name="Treasure", oracle_id="3c549374-6c37-42e0-8d88-a8555d46732d")
    token["copy_printing_ids"] = ["old", "custom"]
    token["candidates"] = [{"id": "old", "lang": "en"}, {"id": "custom", "lang": "fr"}]
    token["selected"] = {"id": "old", "lang": "en"}
    path = tmp_path / "saved.json"
    deck_session.save_session(path, _session_payload(deck=result))
    with (
        _hidden_app() as app,
        patch.object(app, "_queue_preview"),
        patch.object(app, "_maybe_search_placeholder_editions"),
        patch.object(app, "_schedule_quality_refresh"),
    ):
        restore = cast(
            Callable[[Path], None], dynamic_attribute(app, "_restore_session_file")
        )
        restore(path)
        restored = cast(
            list[dict[str, object]], dynamic_attribute(app, "token_items")
        )[0]
        assert restored["copy_printing_ids"] == ["old", "custom"]
        assert restored["selected"] == token["selected"]
        variants = cast(list[dict[str, object]], restored["candidates"])
        assert len({c["id"] for c in variants}) == len(variants)
        assert any(c["id"] == "wizards-tlci-18-fr" for c in variants)


def test_closing_saves_the_session_to_resume_later(tmp_path: Path) -> None:
    """Fermer l’application enregistre le travail en cours pour le reprendre."""
    path = tmp_path / "last-deck.json"
    with _hidden_app() as app:
        app.session_path = path
        app.deck_text.insert("1.0", "2 Forest")
        app.pending_preparation = {
            "source": "2 Forest",
            "is_url": False,
            "include_tokens": True,
            "languages": ["en", "fr"],
            "append": False,
        }

    loaded = deck_session.load_session(path)
    assert loaded["source"] == "2 Forest"
    assert cast(dict[str, object], loaded["pending"])["source"] == "2 Forest"


def test_interrupted_preparation_restarts_when_session_is_restored(
    tmp_path: Path,
) -> None:
    """Une préparation interrompue par la fermeture reprend à la réouverture."""
    path = tmp_path / "last-deck.json"
    deck_session.save_session(
        path,
        _session_payload(
            source="2 Forest",
            pending={
                "source": "2 Forest",
                "is_url": False,
                "include_tokens": False,
                "languages": ["fr"],
                "append": False,
            },
            partial_cards=[],
            partial_tokens=[],
        ),
    )
    with _hidden_app() as app:
        with patch.object(gui.DeckPrintApp, "_start_preparation") as start:
            restore = cast(
                Callable[[Path], None], dynamic_attribute(app, "_restore_session_file")
            )
            restore(path)

        start.assert_called_once_with("2 Forest", False, False, {"fr"})
        assert dynamic_attribute(app, "resume_items") == ([], [])


def test_stop_button_sits_next_to_progress_and_cancels_loading() -> None:
    """Le bouton Arrêter apparaît à côté de la barre et interrompt le chargement."""
    with _hidden_app() as app:
        button = app.stop_preparation_button
        assert not button.winfo_manager()
        cancel = threading.Event()
        app.preparation_cancel = cancel
        start = cast(Callable[..., None], dynamic_attribute(app, "_start_progress"))
        start("Préparation…", phase="Préparation")

        assert button.winfo_manager() == "grid"
        assert button.grid_info()["row"] == app.progress.grid_info()["row"]
        button.invoke()

        assert cancel.is_set() and app.preparation_cancel is None
        assert not button.winfo_manager()


def test_stop_button_cancels_pdf_generation() -> None:
    """Pendant l’export, Arrêter interrompt le générateur de PDF."""
    with _hidden_app() as app:
        cancel = threading.Event()
        set_dynamic_attribute(app, "export_cancel", cancel)
        start = cast(Callable[..., None], dynamic_attribute(app, "_start_progress"))
        start("Export…", phase="PDF")

        app.stop_preparation_button.invoke()

        assert cancel.is_set()


def test_theme_and_palette_switches_have_the_same_size() -> None:
    """Les boutons Mode classique et Mode clair ont les mêmes dimensions."""
    with _hidden_app() as app:
        theme, palette = app.theme_button, app.palette_button
        for _ in range(2):
            app.root.update_idletasks()
            assert theme.winfo_reqwidth() == palette.winfo_reqwidth()
            assert theme.winfo_reqheight() == palette.winfo_reqheight()
            app.theme_button.invoke()
            app.palette_button.invoke()


def test_pdf_destination_defaults_to_downloads() -> None:
    """Le PDF part par défaut dans Téléchargements ; le cache reste dans output."""
    with _hidden_app() as app:
        assert Path(app.output_dir.get()) == gui.user_downloads_path()
        assert gui.CACHE_DIR == gui.BASE_DIR / "output" / "cache"


@pytest.mark.parametrize(
    ("changes", "summary"),
    [
        (
            {"deck": _prepared_result(), "pdf_name": "Llanowar.pdf"},
            "« Llanowar »\nDeck préparé : 3 cartes et 2 tokens",
        ),
        (
            {
                "pending": {
                    "source": "x",
                    "is_url": False,
                    "include_tokens": True,
                    "languages": ["fr"],
                    "append": False,
                }
            },
            "« deck »\nPréparation interrompue, reprise là où elle s’est arrêtée",
        ),
        ({"pdf_name": ""}, "Decklist saisie, pas encore préparée"),
        ({"source": "  ", "url": ""}, None),
    ],
)
def test_describe_session_summarizes_resumable_work(
    changes: dict[str, object], summary: str | None
) -> None:
    """Le résumé dit ce qui sera repris, et rien n’est proposé sans travail."""
    assert deck_session.describe_session(_session_payload(**changes)) == summary


def _offer(app: gui.DeckPrintApp, path: Path, button: str) -> None:
    def press() -> None:
        app.resume_dialog_buttons[button].invoke()

    app.root.after(50, press)
    offer = cast(
        Callable[[Path], None], dynamic_attribute(app, "_offer_session_resume")
    )
    offer(path)


@pytest.mark.parametrize("button", ["resume", "new"])
def test_startup_prompt_resumes_or_starts_a_new_deck(
    tmp_path: Path, button: str
) -> None:
    """Au démarrage, on choisit entre reprendre le dernier deck et un nouveau."""
    path = tmp_path / "last-deck.json"
    deck_session.save_session(
        path, _session_payload(source="3 Llanowar Elves", deck=_prepared_result())
    )
    with (
        patch.object(gui.DeckPrintApp, "_queue_preview"),
        patch.object(gui.DeckPrintApp, "_maybe_search_placeholder_editions"),
        patch.object(gui.DeckPrintApp, "_schedule_quality_refresh"),
        _hidden_app() as app,
    ):
        _offer(app, path, button)

        assert not app.resume_dialog_buttons
        if button == "resume":
            assert app.prepared
            assert app.deck_text.get("1.0", "end-1c") == "3 Llanowar Elves"
        else:
            assert not app.prepared
            assert app.deck_text.get("1.0", "end-1c") == ""
            assert app.status.get() == "Nouveau deck."


def test_startup_prompt_is_skipped_without_work_or_for_unreadable_files(
    tmp_path: Path,
) -> None:
    """Aucune modale pour une sauvegarde vide ou illisible."""
    empty, broken = tmp_path / "empty.json", tmp_path / "broken.json"
    deck_session.save_session(empty, _session_payload(source=""))
    broken.write_text("{", encoding="utf-8")
    with _hidden_app() as app:
        offer = cast(
            Callable[[Path], None], dynamic_attribute(app, "_offer_session_resume")
        )
        with (
            patch.object(gui.DeckPrintApp, "_ask_resume_session") as ask,
            patch.object(gui.messagebox, "showerror") as error,
        ):
            offer(empty)
            offer(broken)

        ask.assert_not_called()
        error.assert_not_called()


def test_generation_log_has_its_own_tab_shown_on_failure() -> None:
    with _hidden_app() as app:
        notebook = cast(ttk.Notebook, dynamic_attribute(app, "notebook"))
        log_tab = cast(ttk.Frame, dynamic_attribute(app, "log_tab"))
        tabs = cast(Callable[[], tuple[str, ...]], dynamic_attribute(notebook, "tabs"))
        assert tabs()[-1] == str(log_tab)
        # The Notebook.tab stub is partially untyped: same Tk command, typed.
        title = notebook.tk.call(str(notebook), "tab", str(log_tab), "-text")
        assert str(title) == "Journal"
        # The journal is no longer on the PDF screen.
        assert str(app.log.winfo_parent()) == str(log_tab)

        def current() -> str:
            return str(notebook.tk.call(str(notebook), "select"))

        append = cast(Callable[[str], None], dynamic_attribute(app, "_append_log"))
        append("A log entry")
        assert "A log entry" in app.log.get("1.0", "end")
        assert current() != str(log_tab)
        events = dynamic_attribute(app, "events")
        put = cast(Callable[[tuple[str, str]], None], dynamic_attribute(events, "put"))
        put(("error", "generator unavailable"))
        poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        poll()
        assert current() == str(log_tab)
        assert "generator unavailable" in app.log.get("1.0", "end")


def test_log_filled_while_hidden_shows_its_last_line_when_shown() -> None:
    """Rempli pendant que son onglet est caché, le journal s’ouvre sur sa fin."""
    with _hidden_app() as app:
        app.root.deiconify()
        notebook = cast(ttk.Notebook, dynamic_attribute(app, "notebook"))

        def select(tab: str) -> None:
            # The Notebook.select stub is partially untyped: same Tk command, typed.
            notebook.tk.call(str(notebook), "select", str(dynamic_attribute(app, tab)))

        select("prep_tab")
        app.root.update()
        append = cast(Callable[[str], None], dynamic_attribute(app, "_append_log"))
        for index in range(200):
            append(f"Hidden log entry {index}")
        assert not app.log.winfo_ismapped()
        select("log_tab")
        app.root.update()
        assert app.log.winfo_ismapped()
        assert app.log.bbox("end-1c linestart") is not None
        # Back and forth without new entries: the position the user chose stays.
        app.log.yview_moveto(0)
        app.root.update()
        select("prep_tab")
        app.root.update()
        select("log_tab")
        app.root.update()
        assert app.log.bbox("1.0") is not None
        assert app.log.bbox("end-1c linestart") is None


def test_resumed_preparation_keeps_saved_and_new_choices(tmp_path: Path) -> None:
    """Reprise : les choix enregistrés s’appliquent dès l’arrivée de la carte."""
    saved = cast(list[dict[str, object]], _prepared_result()["cards"])[0]
    path = tmp_path / "last-deck.json"
    pending = {
        "source": "3 Llanowar Elves",
        "is_url": False,
        "include_tokens": False,
        "languages": ["en", "fr"],
        "append": False,
    }
    deck_session.save_session(
        path,
        _session_payload(pending=pending, partial_cards=[saved], partial_tokens=[]),
    )
    with (
        patch.object(gui.DeckPrintApp, "_prepare_worker"),
        patch.object(gui.DeckPrintApp, "_queue_preview"),
        patch.object(gui.DeckPrintApp, "_maybe_search_placeholder_editions"),
        patch.object(gui.DeckPrintApp, "_schedule_quality_refresh"),
        _hidden_app() as app,
    ):
        restore = cast(
            Callable[[Path], None], dynamic_attribute(app, "_restore_session_file")
        )
        restore(path)
        arrived = cast(list[dict[str, object]], _prepared_result()["cards"])[0]
        first = cast(list[dict[str, object]], arrived["candidates"])[0]
        arrived.update(selected=first, quantity=1, copy_printing_ids=None)
        append = cast(
            Callable[[dict[str, object]], None],
            dynamic_attribute(app, "_append_prepared_item"),
        )
        append(arrived)
        assert cast(dict[str, object], arrived["selected"])["id"] == "elf-b"
        assert arrived["quantity"] == 3

        # Closed again before the end: the choices are still saved.
        session_data = cast(
            Callable[[], dict[str, object]], dynamic_attribute(app, "_session_data")
        )
        partial = cast(list[dict[str, object]], session_data()["partial_cards"])
        assert [
            cast(dict[str, object], item["selected"])["id"] for item in partial
        ] == ["elf-b"]

        arrived["quantity"] = 5
        result = _prepared_result()
        cast(list[dict[str, object]], result["cards"])[0].update(
            selected=first, quantity=1
        )
        _install(app, result)
        items = cast(list[dict[str, object]], dynamic_attribute(app, "card_items"))
        assert items[0] is arrived
        assert items[0]["quantity"] == 5
        assert cast(dict[str, object], items[0]["selected"])["id"] == "elf-b"


def test_closing_during_the_resume_prompt_keeps_the_saved_deck(tmp_path: Path) -> None:
    """Fermer la fenêtre principale pendant l’invite n’écrase pas le dernier deck."""
    path = tmp_path / "last-deck.json"
    deck_session.save_session(
        path, _session_payload(source="3 Llanowar Elves", deck=_prepared_result())
    )
    before = path.read_bytes()
    with _hidden_app() as app:
        app.session_path = path
        app.root.after(50, app.close)
        offer = cast(
            Callable[[Path], None], dynamic_attribute(app, "_offer_session_resume")
        )
        offer(path)
        assert dynamic_attribute(app, "closed")
    assert path.read_bytes() == before


def test_unreadable_last_deck_is_set_aside_before_the_next_close(
    tmp_path: Path,
) -> None:
    path = tmp_path / "last-deck.json"
    path.write_text("{", encoding="utf-8")
    with _hidden_app() as app:
        app.session_path = path
        offer = cast(
            Callable[[Path], None], dynamic_attribute(app, "_offer_session_resume")
        )
        offer(path)
    kept = list(tmp_path.glob("last-deck.illisible-*.json"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "{"
    assert deck_session.load_session(path)["version"] == deck_session.VERSION


_INVALID_SETTINGS: list[dict[str, object]] = [
    {"include_tokens": None},
    {"is_url": "abc"},
    {"languages": 5},
    {"partial_cards": [{"name": "x", "quantity": 1, "candidates": []}]},
    {"partial_tokens": [{"name": "x", "quantity": 1, "candidates": [], "kind": 3}]},
]


@pytest.mark.parametrize("changes", _INVALID_SETTINGS)
def test_load_rejects_invalid_settings_before_touching_the_app(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    """Un réglage invalide est refusé : rien n’est appliqué à moitié."""
    path = tmp_path / "deck.json"
    path.write_text(
        json.dumps({**_session_payload(**changes), "version": 1}), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        deck_session.load_session(path)
    with _hidden_app() as app:
        app.deck_text.insert("1.0", "1 Forest")
        with patch.object(gui.messagebox, "showerror") as error:
            restore = cast(
                Callable[[Path], None], dynamic_attribute(app, "_restore_session_file")
            )
            restore(path)
        error.assert_called_once()
        assert app.deck_text.get("1.0", "end-1c") == "1 Forest"


def test_unreadable_decklist_file_keeps_the_typed_list(tmp_path: Path) -> None:
    deck = tmp_path / "deck.txt"
    deck.write_bytes("1 Forêt\n".encode("cp1252"))
    with _hidden_app() as app:
        app.deck_text.insert("1.0", "2 Island")
        with (
            patch.object(gui.filedialog, "askopenfilename", return_value=str(deck)),
            patch.object(gui.messagebox, "showerror") as error,
        ):
            load = cast(Callable[[], None], dynamic_attribute(app, "_load_deck_file"))
            load()
        error.assert_called_once()
        assert app.deck_text.get("1.0", "end-1c") == "2 Island"


@pytest.mark.skipif(gui.sys.platform != "win32", reason="Barre des tâches Windows.")
def test_pinned_executable_keeps_its_embedded_icon(tmp_path: Path) -> None:
    """L’icône de relance ne pointe pas vers le dossier temporaire de l’exe."""
    exe = tmp_path / "Phyrexian-Duplicator.exe"
    with (
        patch.object(gui, "FROZEN", True),
        patch.object(gui.sys, "executable", str(exe)),
        patch.object(gui.windows_shell, "configure_window") as configure,
        _hidden_app(),
    ):
        pass
    assert configure.call_args.args[2:] == ((), f"{exe},0")


@pytest.mark.parametrize("filename", ["source.png", "source.webp"])
def test_custom_image_moves_with_saved_deck(tmp_path: Path, filename: str) -> None:
    source = tmp_path / filename
    source.write_bytes(b"custom image bytes")
    result = _prepared_result()
    card = cast(list[dict[str, object]], result["cards"])[0]
    selected = cast(dict[str, object], card["selected"])
    selected["image_uris"] = {"png": source.as_uri()}
    saved = tmp_path / "deck.json"
    deck_session.save_session(
        saved, _session_payload(deck=result, custom_back=source.as_uri())
    )
    source.unlink()
    moved = tmp_path / "moved"
    moved.mkdir()
    saved.rename(moved / saved.name)
    (tmp_path / "deck_assets").rename(moved / "deck_assets")
    loaded = deck_session.load_session(moved / saved.name)
    uri = cast(str, loaded["custom_back"])
    assert deck_session._local_path(uri).read_bytes() == b"custom image bytes"  # pyright: ignore[reportPrivateUsage]


def test_missing_custom_image_blocks_saved_deck_open(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    source.write_bytes(b"custom")
    saved = tmp_path / "deck.json"
    deck_session.save_session(saved, _session_payload(custom_back=source.as_uri()))
    for image in (tmp_path / "deck_assets").iterdir():
        image.unlink()
    with pytest.raises(ValueError, match="Image personnalisée introuvable"):
        deck_session.load_session(saved)


def test_automatic_save_shows_animated_loader_until_finished(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()
    seen: list[tuple[str, str]] = []

    def delayed_save(_path: Path, _data: object) -> None:
        started.set()
        if not release.wait(5):
            raise TimeoutError("Sauvegarde de test non libérée")

    with _hidden_app() as app, patch.object(deck_session, "save_session", delayed_save):
        app.session_path = tmp_path / "last.json"

        def inspect() -> None:
            try:
                dialogs = [
                    w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)
                ]
                assert started.is_set() and dialogs
                widgets: list[tk.Misc] = list(dialogs)
                while widgets:
                    widget = widgets.pop()
                    if isinstance(widget, ttk.Label):
                        seen.append(("label", str(widget.cget("text"))))
                    if isinstance(widget, ttk.Progressbar):
                        seen.append(("progress", str(widget.cget("mode"))))
                    widgets.extend(widget.winfo_children())
            finally:
                release.set()

        app.root.after(150, inspect)
        cast(
            Callable[[], None], dynamic_attribute(app, "_save_session_with_progress")
        )()
        app.session_path = None
    assert ("progress", "indeterminate") in seen
    assert any("prochaine session" in text for kind, text in seen if kind == "label")


def test_failed_auto_save_can_keep_application_open(tmp_path: Path) -> None:
    with _hidden_app() as app:
        app.session_path = tmp_path / "last.json"
        with (
            patch.object(
                deck_session, "save_session", side_effect=OSError("disque plein")
            ),
            patch.object(gui.messagebox, "askyesno", return_value=False) as warning,
        ):
            app.close()
        warning.assert_called_once()
        assert not app.closed
        assert app.root.winfo_exists()
        app.session_path = None


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["Urza, Chief Artificer"], "Urza, Chief Artificer.json"),
        (["Premier / Chef", "Second: Chef"], "Premier - Chef - Second- Chef.json"),
        (["CON"], "_CON.json"),
        ([], "Deck.json"),
    ],
)
def test_save_dialog_suggests_safe_commander_name(
    tmp_path: Path, names: list[str], expected: str
) -> None:
    with _hidden_app() as app:
        set_dynamic_attribute(
            app, "rows", [{"input_name": name, "board": "commander"} for name in names]
        )
        set_dynamic_attribute(app, "card_items", [{"quantity": 1} for _ in names])
        with (
            patch.object(
                gui.filedialog, "asksaveasfilename", return_value=""
            ) as dialog,
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_export_session"))()
        assert dialog.call_args.kwargs["initialfile"] == expected
