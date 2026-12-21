"""Réglages utilisateur, validation sur disque et navigation entre cartes."""

from collections.abc import Callable
from pathlib import Path
from tkinter import Toplevel, ttk
from typing import cast
from unittest.mock import patch

import pytest

import gui
from src.app.infra import cache_cleanup, storage
from tests.support import dynamic_attribute
from tests.test_edition_dialog_two_panes import gallery_of
from tests.test_edition_previews import wait_for
from tests.test_gui_behaviors import _virtual_items  # pyright: ignore[reportPrivateUsage]
from tests.test_list_view import Item, copy_dialog, open_editions, preview


def test_storage_round_trip_and_inheritance(tmp_path: Path) -> None:
    config = tmp_path / "prefs" / "folders.json"
    assert not storage.load(config)
    choices = {k: tmp_path / "Été" / k for k in storage.LABELS}
    storage.save(config, choices, "decks")
    assert storage.load(config) == choices
    assert storage.locations({}, choices) == choices
    defaults = {"work": tmp_path}
    folders = storage.locations(defaults, {"cache": tmp_path / "new"})
    assert folders["gatherer"] == tmp_path / "new" / "gatherer"
    assert folders["images"] == tmp_path / "images"
    with pytest.raises(ValueError):
        storage.save(config, {"work": Path("relative")}, "work")
    with pytest.raises(OSError):
        storage.save(config, {"work": config}, "work")
    assert storage.load(config) == choices


def test_only_downloads_are_removed_in_configured_folders(tmp_path: Path) -> None:
    (tmp_path / "carte.png").touch()
    (tmp_path / "deck.json").touch()
    (tmp_path / ("a" * 64 + ".img")).touch()
    assert cache_cleanup.clear_downloads([tmp_path]).files == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["carte.png", "deck.json"]


def test_settings_visible_on_each_tab_and_save_on_selection(tmp_path: Path) -> None:
    file = tmp_path / "settings.json"
    with (
        preview(_virtual_items(1)) as app,
        patch.object(gui, "SETTINGS_FILE", file),
        patch.object(gui.filedialog, "askdirectory", return_value=str(tmp_path)),
    ):
        select = cast(Callable[[int], None], dynamic_attribute(app.notebook, "select"))
        for tab in range(4):
            select(tab)
            app.root.update()
            assert app.folders_button.winfo_ismapped()
        app.folders_button.invoke()
        app.root.update()
        grabbed = cast(
            Callable[[], Toplevel], dynamic_attribute(app.root, "grab_current")
        )
        dialog = grabbed()
        panel = dialog.winfo_children()[0]
        choose = cast(ttk.Button, panel.grid_slaves(row=3, column=2)[0])
        choose.invoke()
        wait_for(app.root, lambda: choose.instate(["!disabled"]))
        assert storage.load(file)["decks"] == tmp_path
        dialog.destroy()


def test_next_and_previous_card_always_start_at_top() -> None:
    cards = _virtual_items(2)
    for item in cards:
        original = cast(Item, item["selected"])
        variants = [dict(original, id=f"version-{i}") for i in range(45)]
        item.update(candidates=variants, selected=variants[-1])
    with preview(cards) as app:
        open_editions(cards[0])
        for action in ("apply_next", "apply_previous"):
            state = copy_dialog(app)
            gallery_of(state).canvas.yview_moveto(0.6)
            cast(ttk.Button, state[action]).invoke()
            app.root.update()
            fresh = copy_dialog(app)
            assert fresh["item"] is not state["item"]
            canvas = gallery_of(fresh).canvas
            assert canvas.canvasy(int(canvas.cget("highlightthickness"))) == 0


def test_custom_paths_export_cached_original_without_network(tmp_path: Path) -> None:
    """L’export doit réutiliser les octets de l’aperçu au nouvel emplacement."""
    import hashlib
    import json
    import sys

    from PIL import Image

    import gatherer

    paths = {key: tmp_path / key for key in storage.LABELS}
    uri = (tmp_path / "source.png").as_uri()
    digest = hashlib.sha256(uri.encode()).hexdigest()
    paths["previews"].mkdir()
    preview_file = paths["previews"] / f"{digest}.img"
    Image.new("RGB", (750, 1050), "purple").save(preview_file, "PNG")
    card = {"id": "local", "name": "Test", "lang": "fr", "image_uris": {"png": uri}}
    deck, choices = tmp_path / "deck.json", tmp_path / "choices.json"
    deck.write_text(json.dumps([{"input_name": "Test", "quantity": 1}]))
    choices.write_text(
        json.dumps({"cards": {"0": "local"}, "printings": {"local": card}})
    )
    pdf = paths["downloads"] / "export.pdf"
    pdf.parent.mkdir()
    args = [
        "prototype.py",
        "--out",
        str(paths["work"]),
        "--pdf-path",
        str(pdf),
        "--prepared-deck",
        str(deck),
        "--selections",
        str(choices),
    ]
    for key in ("cache", "images", "previews", "gatherer", "scryfall"):
        args.extend([f"--{key}-dir", str(paths[key])])
    with (
        patch.object(sys, "argv", args),
        patch("requests.Session.request", side_effect=AssertionError),
    ):
        assert gatherer.main() == 0
    assert (paths["images"] / f"{digest}.png").read_bytes() == preview_file.read_bytes()
    assert pdf.read_bytes().startswith(b"%PDF")
    assert (paths["work"] / "summary.json").is_file()
    assert paths["gatherer"].is_dir()
    assert (paths["cache"] / "api.log").is_file()
    assert not (paths["work"] / "images").exists()


def test_forbid_storing_decks_or_assets_in_a_purgeable_cache(tmp_path: Path) -> None:
    paths = storage.locations({"work": tmp_path}, {})
    storage.check_layout(paths)
    for folder in ("decks", "assets", "session"):
        with pytest.raises(ValueError):
            storage.check_layout(paths | {folder: paths["images"] / "precious"})
    with pytest.raises(ValueError):
        storage.check_layout(paths | {"images": tmp_path / "mon_deck_assets"})
