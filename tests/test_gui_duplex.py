"""Le choix recto verso est transmis au processus d'export."""

import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import pytest

import gatherer
import gui
from tests.quality_guards import pdfium
from tests.test_end_to_end import (
    PRINTINGS,
    fake_catalog,
    fake_download_image,
    no_scryfall,
)
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]  # Shared Tk fixture.
)


@pytest.mark.parametrize("duplex", [False, True])
def test_gui_passes_duplex_only_when_selected(tmp_path: Path, duplex: bool) -> None:
    with _hidden_app() as app:
        app.prepared = True
        app.prepared_languages = frozenset({"fr", "en"})
        app.output_dir.set(str(tmp_path))
        app.rows = [{"input_name": "Test Card", "quantity": 1}]
        app.card_items = [{"selected": {"id": "printing-1"}, "quantity": 1}]
        app.token_items = []
        assert not app.pdf_duplex.get()
        app.pdf_duplex.set(duplex)
        commands: list[list[str]] = []

        class CapturedThread:
            def __init__(
                self,
                *,
                target: object,
                args: tuple[object, ...],
                daemon: bool,
                kwargs: dict[str, object] | None = None,
            ) -> None:
                commands.append(cast(list[str], args[0]))

            def start(self) -> None:
                pass

        with patch.object(gui.threading, "Thread", CapturedThread):
            app.generate()
        assert len(commands) == 1
        assert ("--duplex" in commands[0]) is duplex


def test_duplex_cli_generates_cards_and_reuses_cached_back(tmp_path: Path) -> None:
    deck = tmp_path / "deck.txt"
    deck.write_text("1 Alpha Card\n1 Double Card\n", encoding="utf-8")
    output = tmp_path / "output"
    cache = output / "cache"
    cache.mkdir(parents=True)
    from PIL import Image

    back = Image.new("RGB", (745, 1040), "blue")
    back.putpixel((0, 0), (1, 2, 3))
    back.save(cache / "magic-card-back.png")
    command = [
        "prototype.py",
        str(deck),
        "--out",
        str(output),
        "--languages",
        "fr",
        "--duplex",
    ]
    catalog = fake_catalog()
    catalog.prefetch_printings.return_value = (
        {name.casefold(): cards for name, cards in PRINTINGS.items()},
        {},
    )
    actual_download = gatherer.__dict__["download_image"]

    def download(uri: str, dest: Path, *args: object, **kwargs: object) -> str | None:
        if "backs.scryfall.io" in uri:
            return cast(str | None, actual_download(uri, dest, *args, **kwargs))
        return fake_download_image(uri, dest, *args, **kwargs)

    with (
        patch.object(sys, "argv", command),
        patch.object(gatherer, "GathererCatalog", return_value=catalog),
        patch.object(gatherer, "scryfall_printings_for_name", no_scryfall),
        patch.object(gatherer, "prefetch_scryfall_printings", no_scryfall),
        patch.object(gatherer, "download_image", download),
    ):
        assert cast(int, gatherer.__dict__["main"]()) == 0
    doc = pdfium.PdfDocument(str(output / "deck-a4.pdf"))
    assert len(doc) == 2
    doc.close()


def test_back_controls_only_appear_when_duplex_is_enabled() -> None:
    with _hidden_app() as app:
        pending: list[tk.Misc] = [app.pdf_tab]
        buttons: dict[str, ttk.Button] = {}
        while pending:
            widget = pending.pop()
            if isinstance(widget, ttk.Button):
                buttons[str(widget.cget("text"))] = widget
            pending.extend(widget.winfo_children())
        custom = buttons["Choisir un dos personnalisé"]
        magic = buttons["Dos Magic"]
        frame = custom.master
        assert frame is not None
        assert not frame.winfo_manager()
        app.pdf_duplex.set(True)
        assert frame.winfo_manager() == "grid"
        app.pdf_duplex.set(False)
        assert not frame.winfo_manager()
        assert magic.master is frame


def test_selected_back_is_visibly_marked_and_cancel_keeps_choice() -> None:
    with _hidden_app() as app:
        pending: list[tk.Misc] = [app.pdf_tab]
        buttons: dict[str, ttk.Button] = {}
        while pending:
            widget = pending.pop()
            if isinstance(widget, ttk.Button):
                buttons[str(widget.cget("text"))] = widget
            pending.extend(widget.winfo_children())
        magic = buttons["Dos Magic"]
        custom = buttons["Choisir un dos personnalisé"]
        app.pdf_duplex.set(True)
        assert magic.cget("style") == "Accent.TButton"
        assert custom.cget("style") == "TButton"

        with patch.object(
            app, "_choose_custom_image", return_value=("file:///C:/back.png", 300.0)
        ):
            custom.invoke()
        assert custom.cget("style") == "Accent.TButton"
        assert magic.cget("style") == "TButton"

        with patch.object(app, "_choose_custom_image", return_value=None):
            custom.invoke()
        assert custom.cget("style") == "Accent.TButton"
        app.pdf_duplex.set(False)
        app.pdf_duplex.set(True)
        assert custom.cget("style") == "Accent.TButton"

        magic.invoke()
        assert not app.custom_back_uri.get()
        assert magic.cget("style") == "Accent.TButton"
        assert custom.cget("style") == "TButton"
