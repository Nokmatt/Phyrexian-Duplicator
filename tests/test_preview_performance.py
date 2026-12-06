"""Regression checks for the preview’s hot paths, independent of CPU speed."""

import io
from collections.abc import Callable
from typing import cast
from unittest.mock import patch

from PIL import Image, ImageTk

import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import (
    _sync_virtual_tiles_now,  # pyright: ignore[reportPrivateUsage] - Shared Tk fixture.
    _virtual_items,  # pyright: ignore[reportPrivateUsage] - Shared Tk fixture.
)
from tests.test_list_view import Item, preview, view_button


def test_recycling_reuses_the_rendered_image_and_leaves_filters_alone() -> None:
    cards = _virtual_items(100)
    first = cards[0]
    printing = cast(Item, first["selected"])
    printing.update(set="tst", set_name="Test")
    with preview(cards) as app:
        view_button(app, "Liste").invoke()
        _sync_virtual_tiles_now(app)
        with Image.new("RGB", (200, 280), "red") as thumbnail:
            data = io.BytesIO()
            thumbnail.save(data, format="PNG")
        raw = data.getvalue()
        uri = "https://images.example/0.png"
        path = gui.generator.preview_image_path(gui.PREVIEW_DIR, uri)
        receive = cast(
            Callable[..., None], dynamic_attribute(app, "_show_preview")
        )
        receive(
            "card", 0, 0, str(path), raw, None, 300, gui.compact_preview_thumbnail(raw),
        )
        key = ("card", 0, 0)
        refs = app.photo_refs
        original = refs[key]

        with patch.object(app, "_populate_extensions") as populate:
            app.preview_canvas.yview_moveto(1)
            _sync_virtual_tiles_now(app)
            assert key not in refs
            app.preview_canvas.yview_moveto(0)
            _sync_virtual_tiles_now(app)
            assert refs[key] is original
            populate.assert_not_called()

        with Image.new("RGB", (200, 280), "blue") as thumbnail:
            data = io.BytesIO()
            thumbnail.save(data, format="PNG")
        replacement = data.getvalue()
        receive("card", 0, 0, str(path), replacement, None, 310,
                gui.compact_preview_thumbnail(replacement))
        assert refs[key] is not original
        assert ImageTk.getimage(refs[key]).getpixel((0, 0)) == (0, 0, 255, 255)


def test_viewport_sync_does_not_move_unchanged_windows() -> None:
    with preview(_virtual_items(5)) as app:
        _sync_virtual_tiles_now(app)
        with (
            patch.object(app.preview_canvas, "coords") as coordinates,
            patch.object(app.preview_canvas, "itemconfigure") as configuration,
        ):
            _sync_virtual_tiles_now(app)
        coordinates.assert_not_called()
        configuration.assert_not_called()
