from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from queue import Queue
from typing import cast
from unittest.mock import Mock, patch

import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]
from tests.test_progressive_quality import make_printing


def test_stopping_preparation_ignores_late_results() -> None:
    with _hidden_app() as app:
        app.deck_text.insert("1.0", "1 Sol Ring")
        with patch.object(gui.threading, "Thread") as thread:
            app.prepare()
        ticket = thread.call_args.kwargs["kwargs"]["cancel"]
        assert app.stop_preparation_button.winfo_manager() == "grid"
        app.stop_preparation_button.invoke()
        assert ticket.is_set()
        events = cast(Queue[object], dynamic_attribute(app, "events"))
        events.put(("preparation_event", (ticket, ("prepare_error", "late failure"))))
        poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        with patch.object(gui.messagebox, "showerror") as error:
            poll()
        error.assert_not_called()
        assert not app.stop_preparation_button.winfo_manager()
        assert not app.prepare_button.instate(["disabled"])


def test_commander_pdf_name_and_windows_filename_rules() -> None:
    with _hidden_app() as app:
        rows = cast(list[dict[str, str]], dynamic_attribute(app, "rows"))
        rows.append({"board": "commanders", "input_name": "Édgar / Markov"})
        update = cast(Callable[[], None], dynamic_attribute(app, "_update_pdf_name"))
        update()
        assert app.pdf_name.get() == "Deck-edgarmarkov.pdf"
        app.pdf_name.set("Mon deck")
        rows[0]["input_name"] = "Autre commandant"
        update()
        assert app.pdf_name.get() == "Mon deck"
        assert gui.safe_pdf_name("CON.pdf", "deck-a4.pdf") == "_CON.pdf"


def test_export_bar_keeps_progress_between_phases() -> None:
    """Les compteurs de phase changent sans ramener la barre globale à zéro."""
    with _hidden_app() as app:
        start = cast(Callable[[str], None], dynamic_attribute(app, "_start_progress"))
        report = cast(
            Callable[[str], None], dynamic_attribute(app, "_update_export_progress")
        )
        tick = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_progress_clock")
        )
        with patch.object(gui.time, "monotonic", return_value=10):
            start("Export · Démarrage…")
        assert str(app.progress.cget("mode")) == "indeterminate"
        with patch.object(gui.time, "monotonic", return_value=77):
            tick()
        assert app.progress_clock.get() == "Temps écoulé 1 min 07 s"

        lines_and_labels = (
            ("[RECHERCHE 0/3] Recherche", "Recherche Gatherer 0/3"),
            ("[CARTE 1/3] Première", "Images des cartes 1/3 · Première"),
            ("[CARTE 3/3] Dernière", "Images des cartes 3/3 · Dernière"),
            ("[TOKEN 1/2] Goblin", "Images des jetons 1/2 · Goblin"),
            ("[POST 0/7] Écriture des rapports…", "Écriture des rapports"),
            ("[POST 5/7] PDF · page 1/2 composée.", "page 1/2 composée"),
            ("[PDF] Enregistrement du fichier sur le disque…", "Enregistrement"),
        )
        values: list[float] = []
        for line, label in lines_and_labels:
            report(line)
            assert label in app.status.get()
            values.append(float(app.progress.cget("value")))
        assert str(app.progress.cget("mode")) == "determinate"
        assert values == sorted(values)
        assert values[-1] == values[-2] < 100


def test_preparation_plays_sound_once_initial_checks_are_complete() -> None:
    """L’arrivée des métadonnées ne suffit pas pour annoncer la fin de préparation."""
    with _hidden_app() as app:
        printing = make_printing("ready", "fr")
        uri = "https://cards.scryfall.io/ready.png"
        app.card_items = [{"name": "Exemple", "quantity": 1, "selected": printing}]
        app.checking_preparation = True
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        with patch.object(app, "_notify_completion_async") as sound:
            refresh()
            assert "0/1 contrôlés" in app.status.get()
            assert "1 en attente" in app.status.get()
            assert float(app.progress.cget("value")) == 92
            sound.assert_not_called()
            app.image_dpis[uri] = 297
            refresh()
            refresh()
        assert float(app.progress.cget("value")) == 100
        assert "Préparation terminée" in app.status.get()
        sound.assert_called_once_with()


def test_completion_sound_plays_windows_unlock(tmp_path: Path) -> None:
    """Le WAV Unlock est recherché dans le répertoire Media du système actif."""
    winsound = Mock(SND_FILENAME=0x20000, SND_NODEFAULT=0x02)
    sound = cast(
        Callable[[], None], dynamic_attribute(gui.DeckPrintApp, "_notify_completion")
    )
    with (
        patch.dict(gui.os.environ, {"SystemRoot": str(tmp_path)}),
        patch.dict(gui.sys.modules, {"winsound": winsound}),
    ):
        sound()
    winsound.PlaySound.assert_called_once_with(
        str(tmp_path / "Media" / "Windows Unlock.wav"), 0x20002
    )
