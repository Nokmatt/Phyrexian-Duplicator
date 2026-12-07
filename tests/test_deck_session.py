from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

import gui
from src.app import deck_session
from tests.support import dynamic_attribute, set_dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("frozen", [False, True])
def test_deck_dialogs_default_to_decks_next_to_project_or_executable(
    tmp_path: Path, frozen: bool,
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


def test_generation_log_is_compact_and_expands_on_failure() -> None:
    with _hidden_app() as app:
        assert int(app.log.cget("height")) == 4
        app.log_toggle.invoke()
        assert int(app.log.cget("height")) == 14
        app.continue_button.invoke()
        assert app.log_expanded
        app.log_toggle.invoke()
        append = cast(Callable[[str], None], dynamic_attribute(app, "_append_log"))
        append("A compact log entry")
        assert "A compact log entry" in app.log.get("1.0", "end")
        assert not app.log_expanded
        events = dynamic_attribute(app, "events")
        put = cast(Callable[[tuple[str, str]], None], dynamic_attribute(events, "put"))
        put(("error", "generator unavailable"))
        poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        poll()
        assert app.log_expanded
        assert "generator unavailable" in app.log.get("1.0", "end")
