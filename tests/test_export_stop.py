"""Arrêt de l’export PDF : processus, fichiers partiels et fermeture."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch

import pytest

import gui
from tests.support import dynamic_attribute, set_dynamic_attribute
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _install_virtual_items,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)

_LAUNCHER = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(child.pid, flush=True)
time.sleep(60)
"""


def _running(pid: int) -> bool:
    listing = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        check=False,
    )
    # The console code page is not UTF-8: compare bytes.
    return str(pid).encode() in listing.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Arborescence Windows.")
def test_stopping_the_export_also_stops_the_generator_child() -> None:
    """L’exécutable autonome lance le générateur dans un second processus."""
    launcher = subprocess.Popen(
        [sys.executable, "-c", _LAUNCHER], stdout=subprocess.PIPE, text=True
    )
    assert launcher.stdout is not None
    child = int(launcher.stdout.readline())
    try:
        gui.terminate_process_tree(launcher)
        launcher.wait(timeout=10)
        deadline = time.monotonic() + 10
        while _running(child) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _running(child)
    finally:
        launcher.kill()
        launcher.stdout.close()
        subprocess.run(
            ["taskkill", "/PID", str(child), "/F"], capture_output=True, check=False
        )


def test_an_interrupted_export_removes_its_temporary_pdf(tmp_path: Path) -> None:
    pdf = tmp_path / "Deck [v2].pdf"
    partial = tmp_path / ".Deck [v2]-x1y2z3w4.tmp"
    other = tmp_path / ".Deck [v2]-a4-x1y2z3w4.tmp"
    partial.touch()
    other.touch()
    gui.remove_partial_pdfs(pdf)
    assert not partial.exists() and other.exists()


def test_closing_during_an_export_stops_it_and_removes_the_partial_pdf(
    tmp_path: Path,
) -> None:
    """Fermer pendant l’export : annulation levée avant l’arrêt, .tmp supprimé."""
    partial = tmp_path / ".deck-a4-abcdefgh.tmp"
    partial.touch()
    with _hidden_app() as app:
        cancel = gui.threading.Event()
        set_dynamic_attribute(app, "export_cancel", cancel)
        set_dynamic_attribute(app, "export_pdf_path", tmp_path / "deck-a4.pdf")
        process = Mock(poll=Mock(return_value=None))
        app.process = process
        seen: list[bool] = []

        def stop(_process: object) -> None:
            seen.append(cancel.is_set())

        with (
            patch.object(gui.messagebox, "askyesno", return_value=True),
            patch.object(gui, "terminate_process_tree", side_effect=stop),
        ):
            app.close()
        assert seen == [True]
        app.process = None
    assert not partial.exists()


def test_a_cancelled_run_cleans_up_after_the_generator(tmp_path: Path) -> None:
    pdf = tmp_path / "deck-a4.pdf"
    partial = tmp_path / ".deck-a4-abcdefgh.tmp"
    partial.touch()
    with _hidden_app() as app:
        cancel = gui.threading.Event()
        cancel.set()
        set_dynamic_attribute(app, "export_cancel", cancel)
        process = Mock(stdout=[], wait=Mock(return_value=1), poll=Mock(return_value=1))
        run = cast(Callable[..., None], dynamic_attribute(app, "_run_process"))
        with patch.object(gui.subprocess, "Popen", return_value=process):
            run(["prototype.py"], {}, (), pdf)
    assert not partial.exists()


def test_closing_keeps_the_export_when_the_user_stays(tmp_path: Path) -> None:
    """« Fermer quand même ? » → Non : l’export n’a pas été tué entre-temps."""
    with _hidden_app() as app:
        app.session_path = tmp_path / "last-deck.json"
        process = Mock(poll=Mock(return_value=None))
        cancel = gui.threading.Event()
        set_dynamic_attribute(app, "export_cancel", cancel)
        app.process = process
        with (
            patch.object(
                gui.deck_session, "save_session", side_effect=OSError("disque plein")
            ),
            patch.object(gui.messagebox, "askyesno", side_effect=[True, False]),
            patch.object(gui, "terminate_process_tree") as terminate,
        ):
            app.close()
        terminate.assert_not_called()
        assert not cancel.is_set() and not dynamic_attribute(app, "closed")
        app.process = None


def test_export_after_stopped_checks_measures_the_remaining_visuals() -> None:
    """Après Arrêter pendant la vérification, Générer relance les mesures."""
    with _hidden_app() as app:
        _install_virtual_items(app, _virtual_items(2))
        app.quality_enabled = True
        app.output_dir.set("out")
        stop = cast(Callable[[], None], dynamic_attribute(app, "_stop_visual_checks"))
        stop()
        with (
            patch.object(app, "_quality_findings", return_value=([], 2)),
            patch.object(app, "_refresh_print_quality"),
            patch.object(app, "_queue_item_quality") as queue,
        ):
            app.generate()
        assert queue.call_count == 2
        assert dynamic_attribute(app, "waiting_export_checks")


def test_restored_decks_share_one_fallback_catalog() -> None:
    """Sans catalogue de préparation, les recherches partagent un seul catalogue."""
    with _hidden_app() as app:
        catalog = Mock()
        with (
            patch.object(
                gui.generator, "GathererCatalog", return_value=catalog
            ) as make,
            patch.object(gui.generator, "metadata_session", side_effect=OSError("x")),
            patch.object(gui.generator, "scryfall_printings_for_name", return_value=[]),
            patch.object(gui.requests.Session, "close", autospec=True) as close,
        ):
            worker = cast(
                Callable[..., None],
                dynamic_attribute(app, "_placeholder_editions_worker"),
            )
            for _ in range(2):
                worker("card", 0, object(), "Forest", None)
        make.assert_called_once()
        assert close.call_count == 2
