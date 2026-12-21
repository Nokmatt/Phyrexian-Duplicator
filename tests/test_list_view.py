"""Exercise the actual Tk preview layouts and the edition dialog without HTTP."""

from __future__ import annotations

import hashlib
import tkinter as tk
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from tkinter import Canvas, Toplevel, ttk
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import pytest
from PIL import Image, ImageTk

import gui
from edition_gallery import EditionGallery
from edition_picker import EditionPicker, hover_preview_position
from tests.support import click_card_image, dynamic_attribute
from tests.test_edition_previews import (
    choose_edition,
    close_dialog,
    finish_dialog,
    wait_for,
)
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _install_virtual_items,  # pyright: ignore[reportPrivateUsage]
    _sync_virtual_tiles_now,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)

Item = dict[str, object]
Rect = tuple[int, int, int, int]


@contextmanager
def preview(
    cards: list[Item],
    *,
    hover_cache: Path | None = None,
    geometry: str = "1100x800",
) -> Generator[gui.DeckPrintApp]:
    with _hidden_app() as app:
        queue_preview = app.preview_jobs.put

        def enqueue(job: tuple[object, ...], *, priority: int = 0) -> None:
            if hover_cache is not None and job[0] == "edition_hover_image":
                queue_preview(job, priority=priority)

        with (
            patch.object(gui, "PREVIEW_DIR", hover_cache or gui.PREVIEW_DIR),
            patch.object(app.preview_jobs, "put", side_effect=enqueue),
            patch.object(app, "_maybe_search_placeholder_editions"),
            patch.object(app, "_schedule_variant_scan"),
        ):
            app.root.geometry(geometry)
            app.root.deiconify()
            app.root.update()
            _install_virtual_items(app, cards)
            collapse = cast(
                Callable[[bool], None], dynamic_attribute(app, "_set_settings_expanded")
            )
            collapse(False)
            app.root.update()
            _sync_virtual_tiles_now(app)
            app.root.update()
            yield app


def view_button(app: gui.DeckPrintApp, label: str) -> ttk.Radiobutton:
    return next(
        button
        for button in app.preview_layout_segments.winfo_children()
        if isinstance(button, ttk.Radiobutton) and button.cget("text") == label
    )


def rect(item: Item) -> Rect:
    return cast(Rect, item["virtual_rect"])


@pytest.mark.usefixtures("large_screen")
@pytest.mark.parametrize("columns", [5, 6, 7, 8])
def test_grid_can_fit_more_cards_per_row(columns: int) -> None:
    cards = _virtual_items(max(7, columns + 1))
    geometry = "2048x1080" if columns >= 7 else "1600x850"
    with preview(cards, geometry=geometry) as app:
        control = next(
            button
            for button in app.preview_column_segments.winfo_children()
            if isinstance(button, ttk.Radiobutton)
            and button.cget("text") == str(columns)
        )
        assert rect(cards[6])[1] > rect(cards[0])[1]
        control.invoke()
        app.root.update()

        row = [rect(card) for card in cards[:columns]]
        assert all(cell[1] == row[0][1] for cell in row)
        assert row[-1][0] + row[-1][2] <= app.preview_canvas.winfo_width()
        assert rect(cards[columns])[1] > row[0][1]
        assert not app.preview_horizontal_scrollbar.winfo_manager()

        app.root.geometry("1100x800")
        app.root.update()
        assert app.preview_horizontal_scrollbar.winfo_manager()
        # At minimum width, the tile still has room for a 220 px image.
        assert rect(cards[0])[2] - 5 - 2 - 2 >= 220


def test_horizontal_scrollbar_follows_the_canvas_view() -> None:
    cards = _virtual_items(40)
    with preview(cards) as app:
        control = next(
            button
            for button in app.preview_column_segments.winfo_children()
            if isinstance(button, ttk.Radiobutton) and button.cget("text") == "8"
        )
        control.invoke()
        app.root.update()
        canvas = app.preview_canvas
        scrollbar = app.preview_horizontal_scrollbar
        xview = cast(
            Callable[[], tuple[float, float]], dynamic_attribute(canvas, "xview")
        )
        assert scrollbar.winfo_manager()
        for fraction in (0.2, 0.0, 0.1):
            canvas.xview_moveto(fraction)
            app.root.update()
            expected = xview()
            # A vertical scroll reports the unchanged horizontal view again.
            canvas.yview_scroll(120, "units")
            app.root.update()
            assert scrollbar.get() == pytest.approx(expected)
            assert xview() == pytest.approx(expected)


def test_list_keeps_the_row_compact_and_moves_details_into_the_dialog() -> None:
    cards = _virtual_items(5)
    item = cards[0]
    first = cast(Item, item["selected"])
    first.pop("image_uris")
    first["card_faces"] = [
        {"image_uris": {"png": "https://images.example/front.png"}},
        {"image_uris": {"png": "https://images.example/back.png"}},
    ]
    alternate = dict(first, id="alternate")
    for card in cards[3:]:
        cast(Item, card["selected"])["type_line"] = "Sorcery"
    item.update(
        quantity=2,
        candidates=[first, alternate],
        copy_printing_ids=[str(first["id"]), "alternate"],
        face_mode="both",
        warning="Visuel signalé",
        resolution_message="Résolution : 160 dpi",
        show_scryfall_link=True,
    )
    with preview(cards) as app:
        grid = view_button(app, "Grille")
        listed = view_button(app, "Liste")
        assert grid.instate(["selected"])
        assert app.preview_columns_control.winfo_ismapped()
        original_tile = cast(ttk.Frame, item["tile"])
        grid_rect = rect(item)
        assert rect(cards[1])[1] == grid_rect[1]

        listed.invoke()
        assert listed.instate(["selected"])
        assert not app.preview_columns_control.winfo_manager()
        _sync_virtual_tiles_now(app)
        app.root.update()
        assert not original_tile.winfo_exists()
        tile = cast(ttk.Frame, item["tile"])
        left, right, lone, next_left, next_right = map(rect, cards)
        assert left[0] == lone[0] == next_left[0] < right[0] == next_right[0]
        assert left[1] == right[1] < lone[1] < next_left[1] == next_right[1]
        assert all(cell[2] == left[2] for cell in (right, lone, next_left, next_right))
        assert right[0] + right[2] <= app.preview_canvas.winfo_width()
        assert 42 <= left[3] <= 52 < grid_rect[3]
        faces = cast(list[ttk.Label], item["image_widgets"])
        assert len(faces) == 2 and all(face.winfo_ismapped() for face in faces)
        assert faces[0].winfo_rootx() < faces[1].winfo_rootx()
        assert faces[0].winfo_rooty() == faces[1].winfo_rooty()

        # The two faces and a single-face card each keep a snug individual border.
        (single,) = cast(list[ttk.Label], cards[1]["image_widgets"])
        with Image.new("RGB", (28, 39), "red") as image:
            photo = ImageTk.PhotoImage(image, master=app.root)
        for thumbnail in (*faces, single):
            thumbnail.configure(image=photo, text="")
        app.root.update_idletasks()
        for thumbnail in (*faces, single):
            container = cast(ttk.Frame, thumbnail.master)
            assert container.cget("style") == "ListRow.TFrame"
            assert thumbnail.cget("style") == "ListThumbnail.TLabel"
            assert 0 < thumbnail.winfo_width() - photo.width() <= 4
            assert 0 < thumbnail.winfo_height() - photo.height() <= 4
            assert thumbnail.winfo_width() == thumbnail.winfo_reqwidth()
            assert thumbnail.winfo_height() == thumbnail.winfo_reqheight()

        title = cast(ttk.Button, item["list_title"])
        assert title.winfo_rootx() > faces[1].winfo_rootx()
        assert str(title.cget("text")).startswith(str(item["name"]))
        for field in ("quantity_minus", "quantity_plus", "remove_button"):
            assert cast(ttk.Widget, item[field]).winfo_ismapped(), field
        assert not cast(ttk.Widget, item["choice_widget"]).winfo_manager()
        assert item["face_mode_widget"] is None

        open_editions(item)
        state = copy_dialog(app)
        label = cast(ttk.Label, state["details_label"])
        assert "Visuel signalé" in str(label.cget("text"))
        assert "160 dpi" in str(label.cget("text"))
        assert cast(ttk.Button, state["details_link"]).winfo_manager() == "pack"
        face_mode = cast(ttk.Combobox, state["face_choice"])
        assert face_mode.winfo_manager() == "pack"
        face_mode.current(2)
        close_dialog(state)
        # Closing keeps the choice: there is no « Annuler » any more.
        assert item["face_mode"] == "face2"
        open_editions(item)
        state = copy_dialog(app)
        cast(ttk.Combobox, state["face_choice"]).current(2)
        close_dialog(state)
        assert not faces[0].winfo_manager() and faces[1].winfo_manager()
        grid.invoke()
        _sync_virtual_tiles_now(app)
        assert not tile.winfo_exists()
        assert app.preview_columns_control.winfo_manager() == "pack"
        assert item["face_mode"] == "face2"
        assert item["selected"] is first and item["quantity"] == 2

        # A selected face uses the full grid preview height without clipping.
        _, visible_face = cast(list[ttk.Label], item["image_widgets"])
        with Image.new("RGB", (220, 308), "blue") as image:
            photo = ImageTk.PhotoImage(image, master=app.root)
        visible_face.configure(image=photo, text="")
        app.root.update_idletasks()
        frame = cast(ttk.Frame, visible_face.master)
        assert visible_face.winfo_ismapped()
        edge = visible_face.winfo_y() + visible_face.winfo_height()
        assert edge <= frame.winfo_height()
        assert item["copy_printing_ids"] == [str(first["id"]), "alternate"]


def test_compact_grid_shares_the_printing_summary_and_keeps_quick_actions() -> None:
    cards = _virtual_items(1)
    item = cards[0]
    printing = cast(Item, item["selected"])
    printing.update(
        set_name="Première extension",
        collector_number="42",
        mana_cost="{2}{B}",
    )
    alternate = dict(
        printing,
        id="alternate",
        set_name="Deuxième extension",
        mana_cost="{G}",
    )
    item.update(candidates=[printing, alternate], warning="Image à vérifier")

    with preview(cards) as app:
        name = cast(ttk.Entry, item["name_entry"])
        mana = cast(ttk.Label, item["mana_label"])
        selection = cast(EditionPicker, item["choice_widget"])
        caption = cast(ttk.Label, item["grid_edition_label"])
        assert name.get() == item["name"]
        assert caption.cget("text") == "Première extension #42 · FR"
        assert caption.winfo_rooty() >= name.winfo_rooty() + name.winfo_height()
        assert caption.winfo_rootx() >= name.winfo_rootx()
        first_mana = mana.cget("image")
        assert first_mana and name.instate(["readonly"])
        assert not selection.winfo_manager()
        assert rect(item)[3] < 470
        for field in (
            "quantity_plus",
            "quantity_minus",
            "remove_button",
        ):
            assert cast(ttk.Button, item[field]).winfo_ismapped()

        open_editions(item)
        state = copy_dialog(app)
        assert cast(tk.Widget, state["gallery"]).winfo_manager()
        notes = cast(ttk.Label, state["details_label"])
        assert "Image à vérifier" in str(notes.cget("text"))
        close_dialog(state)

        next_button = next(
            widget
            for frame in selection.master.winfo_children()
            if isinstance(frame, ttk.Frame)
            for widget in frame.winfo_children()
            if isinstance(widget, ttk.Button)
            and widget.cget("text") == "Édition suivante"
        )
        old_height = rect(item)[3]
        next_button.invoke()
        assert name.get() == item["name"]
        assert caption.cget("text") == "Deuxième extension #42 · FR"
        assert mana.cget("image") and mana.cget("image") != first_mana
        assert rect(item)[3] == old_height


def test_list_keeps_the_scroll_anchor_and_a_bounded_tile_pool() -> None:
    cards = _virtual_items(250)
    with preview(cards) as app:
        anchor = cast(
            Callable[[], tuple[Item | None, float]],
            dynamic_attribute(app, "_preview_scroll_anchor"),
        )
        app.preview_canvas.yview_moveto(0.45)
        item, _ = anchor()
        assert item is not None
        view_button(app, "Liste").invoke()
        _sync_virtual_tiles_now(app)
        app.root.update()
        moved, _ = anchor()
        assert moved is item or moved is cards[max(0, cards.index(item) - 1)]
        for position in (0.25, 0.75, 1.0):
            app.preview_canvas.yview_moveto(position)
            _sync_virtual_tiles_now(app)
        assert len(app.preview_tile_windows) < 30


def copy_dialog(app: gui.DeckPrintApp) -> Item:
    return cast(Item, dynamic_attribute(app, "copy_popup_state"))


def open_editions(item: Item) -> None:
    title = item.get("list_title")
    if title is None:
        click_card_image(item)
    else:
        cast(ttk.Button, title).invoke()


def test_apply_next_obeys_search_sections_and_skips_unprintable_entries() -> None:
    current, hidden, unavailable, zero, last = cards = _virtual_items(5)
    for item in (current, unavailable, zero, last):
        item["name"] = f"Visible {item['name']}"
    unavailable.update(candidates=[], selected=None)
    zero.update(quantity=0, show_zero_quantity=True)
    # This card must come after all creature entries despite its source order.
    cast(Item, last["selected"])["type_line"] = "Sorcery"
    cards[:] = [last, current, hidden, unavailable, zero]
    printing = cast(Item, current["selected"])
    current["candidates"] = [printing, dict(printing, id="new-printing")]
    with preview(cards) as app:
        view_button(app, "Liste").invoke()
        app.preview_search_text.set("Visible")
        apply_search = cast(
            Callable[[], None], dynamic_attribute(app, "_apply_preview_search")
        )
        apply_search()
        _sync_virtual_tiles_now(app)
        open_editions(current)
        state = copy_dialog(app)
        assert not cast(ttk.Button, state["apply_print"]).winfo_manager()
        choose_edition(app, 0, 1)
        cast(ttk.Button, state["apply_next"]).invoke()
        assert current["copy_printing_ids"] == ["new-printing"]
        assert cast(Item, current["selected"])["id"] == "new-printing"
        assert copy_dialog(app)["item"] is last
        assert cast(ttk.Button, copy_dialog(app)["apply_next"]).instate(["disabled"])
        top = app.preview_canvas.canvasy(0)
        assert top <= rect(last)[1] < top + app.preview_canvas.winfo_height()
        state = copy_dialog(app)
        assert cast(ttk.Button, state["apply_print"]).winfo_manager()
        cast(ttk.Button, state["apply_previous"]).invoke()
        assert copy_dialog(app)["item"] is current
        previous = cast(ttk.Button, copy_dialog(app)["apply_previous"])
        assert previous.instate(["disabled"])


def test_popup_removal_keeps_remaining_choices_and_opens_next_card() -> None:
    first, following = cards = _virtual_items(2)
    printing = cast(Item, first["selected"])
    first.update(quantity=2, candidates=[printing, dict(printing, id="alternate")])
    with preview(cards) as app:
        open_editions(first)
        state = copy_dialog(app)
        choose_edition(app, 0, 1)
        label = "Retirer de l’impression…"
        with patch.object(gui.simpledialog, "askinteger", return_value=None):
            finish_dialog(state, label)
        assert first["quantity"] == 2 and copy_dialog(app) is state
        with patch.object(gui.simpledialog, "askinteger", return_value=1) as confirm:
            finish_dialog(state, label)
        assert confirm.call_args.kwargs["parent"] is state["window"]
        assert first["copy_printing_ids"] == ["alternate"]
        assert len(cast(list[Item], copy_dialog(app)["rows"])) == 1
        with patch.object(gui.messagebox, "askyesno", return_value=True):
            finish_dialog(copy_dialog(app), label)
        assert first["quantity"] == 0
        assert copy_dialog(app)["item"] is following


def test_apply_next_keyboard_and_single_visible_card() -> None:
    cards = _virtual_items(2)
    with preview(cards) as app:
        open_editions(cards[0])
        popup = cast(Toplevel, copy_dialog(app)["window"])
        popup.update()
        popup.focus_force()
        popup.event_generate("<Control-Return>")
        assert copy_dialog(app)["item"] is cards[1]
        close = cast(
            Callable[[bool], None], dynamic_attribute(app, "_close_copy_popup")
        )
        close(False)
        app.preview_search_text.set(str(cards[0]["name"]))
        apply_search = cast(
            Callable[[], None], dynamic_attribute(app, "_apply_preview_search")
        )
        apply_search()
        _sync_virtual_tiles_now(app)
        open_editions(cards[0])
        assert cast(ttk.Button, copy_dialog(app)["apply_next"]).instate(["disabled"])


def test_grid_face_selector_keeps_expected_wheel_behavior() -> None:
    cards = _virtual_items(20)
    first = cards[0]
    printing = cast(Item, first["selected"])
    printing.pop("image_uris")
    printing["card_faces"] = [
        {"image_uris": {"png": "https://images.example/front.png"}},
        {"image_uris": {"png": "https://images.example/back.png"}},
    ]
    first["candidates"] = [dict(printing, id=f"variant-{index}") for index in range(14)]
    first["selected"] = first["candidates"][0]
    with preview(cards) as app:
        _sync_virtual_tiles_now(app)
        app.root.update()
        view = cast(
            Callable[[], tuple[float, float]],
            dynamic_attribute(app.preview_canvas, "yview"),
        )
        face_choice = cast(ttk.Combobox, first["face_mode_widget"])
        canvas = app.preview_canvas
        relative_y = face_choice.winfo_rooty() - canvas.winfo_rooty()
        if relative_y >= canvas.winfo_height():
            canvas.yview_moveto(
                (relative_y - canvas.winfo_height() / 2) / app.preview_content_height
            )
            app.root.update()
        before = view()
        face_choice.event_generate(
            "<MouseWheel>",
            delta=-120,
            x=5,
            y=5,
            rootx=face_choice.winfo_rootx() + 5,
            rooty=face_choice.winfo_rooty() + 5,
        )
        wait_for(app.root, lambda: view()[0] > before[0])
        assert face_choice.current() == 0

        app.root.tk.call("ttk::combobox::Post", str(face_choice))
        app.root.update()
        grab = app.root.tk.call("grab", "current", str(app.root))
        assert app.root.tk.call("winfo", "class", grab) == "ComboboxPopdown"
        before = view()
        app.root.tk.call(
            "event",
            "generate",
            f"{face_choice}.popdown.f.l",
            "<MouseWheel>",
            "-delta",
            -120,
            "-rootx",
            face_choice.winfo_rootx() + 5,
            "-rooty",
            face_choice.winfo_rooty() + 5,
        )
        assert view() == before
        app.root.tk.call("ttk::combobox::Unpost", str(face_choice))


def test_double_face_zoom_fits_to_either_side_of_cursor() -> None:
    work = (-640, -12, 0, 288)
    size = gui.list_hover_bounds(work, 2)
    assert size[0] <= 320 - 16
    for point in ((-638, -10), (-340, 140), (-2, 286)):
        x, y = point
        px, py = hover_preview_position((x, y, 1, 1), size, work)
        assert work[0] <= px < px + size[0] <= work[2]
        assert work[1] <= py < py + size[1] <= work[3]
        assert x < px or x >= px + size[0]


def test_hover_zoom_uses_both_faces_and_hides_on_menu_scroll_and_disable(
    tmp_path: Path,
) -> None:
    cards = _virtual_items(20)
    first = cards[0]
    # The test needs free space after the title even with large Windows fonts.
    first["name"] = "Fog"
    printing = cast(Item, first["selected"])
    printing["name"] = first["name"]
    printing.pop("image_uris")
    faces: list[Item] = []
    for color in ("red", "blue"):
        uri = f"https://images.example/{color}.png"
        digest = hashlib.sha256(uri.encode()).hexdigest()
        with Image.new("RGB", (240, 336), color) as image:
            image.putpixel((0, 0), (1, 2, 3))
            image.save(tmp_path / f"{digest}.img", "PNG")
        faces.append({"image_uris": {"png": uri}})
    printing["card_faces"] = faces

    with preview(cards, hover_cache=tmp_path) as app:
        view_button(app, "Liste").invoke()
        _sync_virtual_tiles_now(app)
        app.root.update()
        tile = cast(ttk.Frame, first["tile"])
        name = cast(ttk.Button, first["list_title"])

        def hover(widget: ttk.Widget = name, *, x: int = 2) -> None:
            widget.event_generate(
                "<Motion>",
                x=x,
                y=2,
                rootx=widget.winfo_rootx() + x,
                rooty=widget.winfo_rooty() + 2,
            )

        # The title leaves empty space before the controls.
        slot = cast(ttk.Frame, name.master)
        assert name.winfo_width() < slot.winfo_width()
        hover(slot, x=name.winfo_width() + 3)
        assert app.list_hover_job is None and app.list_hover_window is None
        for widget in (tile, cast(ttk.Button, first["quantity_plus"])):
            hover(widget)
            assert app.list_hover_job is None and app.list_hover_window is None
        hover()
        assert app.list_hover_job is not None and app.list_hover_window is None
        wait_for(app.root, lambda: app.list_hover_window is not None)
        window = app.list_hover_window
        assert window is not None
        label = window.children["image"]
        photo = cast(ImageTk.PhotoImage, dynamic_attribute(label, "photo"))
        pixels = ImageTk.getimage(photo)
        assert pixels.getpixel((4, 4)) == (255, 0, 0, 255)
        assert pixels.getpixel((pixels.width - 4, 4)) == (0, 0, 255, 255)

        name.event_generate("<Leave>")
        assert app.list_hover_window is None
        face = cast(list[ttk.Label], first["image_widgets"])[0]
        hover(face)
        wait_for(app.root, lambda: app.list_hover_window is not None)
        face.event_generate("<Leave>")
        hover(cast(ttk.Button, first["remove_button"]))
        assert app.list_hover_window is None and app.list_hover_job is None
        hover()
        wait_for(app.root, lambda: app.list_hover_window is not None)

        picker = cast(EditionPicker, first["choice_widget"])
        picker.post()
        assert app.list_hover_window is None
        picker.dismiss()
        hover()
        wait_for(app.root, lambda: app.list_hover_window is not None)
        app.preview_canvas.yview_scroll(10, "units")
        app.root.update()
        assert app.list_hover_window is None

        hover()
        assert app.list_hover_job is not None
        app.list_hover_toggle.invoke()
        assert app.list_hover_job is None
        assert not app.hover_zoom_enabled.get()
        hover()
        assert app.list_hover_job is None
        assert tile.winfo_exists()


def test_preview_click_requires_a_printable_quantity_and_editions() -> None:
    candidates = [{"id": "p"}]
    assert gui.preview_can_choose_edition({"quantity": 2, "candidates": candidates})
    assert not gui.preview_can_choose_edition({"quantity": 0, "candidates": candidates})
    assert not gui.preview_can_choose_edition({"quantity": 1, "candidates": []})


@pytest.mark.parametrize("layout", ["Grille", "Liste"])
def test_click_opens_editions_for_each_face_after_rebuild_and_recycle(
    layout: str,
) -> None:
    cards = _virtual_items(70)
    item = cards[0]
    single = cast(Item, item["selected"])
    double = {k: v for k, v in single.items() if k != "image_uris"}
    double.update(
        id="double",
        card_faces=[
            {"image_uris": {"png": "https://images.example/front.png"}},
            {"image_uris": {"png": "https://images.example/back.png"}},
        ],
    )
    item["candidates"] = [single, double]
    with preview(cards) as app:
        view_button(app, layout).invoke()
        _sync_virtual_tiles_now(app)
        app.root.update()

        choice = cast(ttk.Combobox, item["choice_widget"])
        choice.current(1)
        choice.event_generate("<<ComboboxSelected>>")
        app.root.update()

        def click_faces() -> None:
            labels = cast(list[ttk.Label], item["image_widgets"])
            assert len(labels) == 2
            for label in labels:
                assert str(label.cget("cursor")) == "hand2"
                label.event_generate("<Button-1>")
                state = copy_dialog(app)
                assert state["item"] is item
                assert app.list_hover_job is None and app.list_hover_window is None
                close_dialog(state)

        click_faces()
        tile = cast(ttk.Frame, item["tile"])
        app.preview_canvas.yview_moveto(1)
        _sync_virtual_tiles_now(app)
        assert getattr(tile, "preview_item", None) is not item
        app.preview_canvas.yview_moveto(0)
        _sync_virtual_tiles_now(app)
        app.root.update()
        click_faces()

        cast(ttk.Button, item["quantity_minus"]).invoke()
        app.root.update()
        assert item["quantity"] == 0
        for label in cast(list[ttk.Label], item["image_widgets"]):
            assert not label.cget("cursor")
            label.event_generate("<Button-1>")
            assert dynamic_attribute(app, "copy_popup_state") is None


def test_placeholder_without_editions_does_not_open_dialog() -> None:
    cards = _virtual_items(1)
    item = cards[0]
    item.update(candidates=[], selected=None)
    with preview(cards) as app:
        (label,) = cast(list[ttk.Label], item["image_widgets"])
        assert not label.cget("cursor")
        label.event_generate("<Button-1>")
        assert dynamic_attribute(app, "copy_popup_state") is None


def test_compact_row_updates_edition_and_mana_and_removes_all_copies() -> None:
    cards = _virtual_items(2)
    item = cards[0]
    printing = cast(Item, item["selected"])
    printing.update(
        set_name="Première extension",
        collector_number="42",
        mana_cost="{2}{B}",
    )
    alternate = dict(
        printing,
        id="alternate",
        set_name="Deuxième extension",
        mana_cost="{X}{B/R}{R/P}",
    )
    item.update(quantity=2, candidates=[printing, alternate])

    with preview(cards, geometry="800x620") as app:
        view_button(app, "Liste").invoke()
        _sync_virtual_tiles_now(app)
        app.root.update()
        assert not app.preview_horizontal_scrollbar.winfo_ismapped()
        right = rect(cards[1])
        assert right[0] > rect(item)[0]
        assert right[0] + right[2] <= app.preview_canvas.winfo_width()
        title = cast(ttk.Button, item["list_title"])
        assert "Première extension #42" in str(title.cget("text"))
        mana = cast(ttk.Label, item["mana_label"])
        initial_icon = mana.cget("image")
        assert initial_icon and not mana.cget("text")

        # The arrows share the current choice with the full edition dialog.
        picker = cast(EditionPicker, item["choice_widget"])
        next_button = next(
            widget
            for widget in picker.master.winfo_children()
            if isinstance(widget, ttk.Button)
            and widget.cget("text") == "Édition suivante"
        )
        next_button.invoke()
        assert "Deuxième extension" in str(title.cget("text"))
        assert mana.cget("image") and mana.cget("image") != initial_icon
        assert item["copy_printing_ids"] == ["alternate", "alternate"]

        cast(ttk.Button, item["quantity_plus"]).invoke()
        assert item["quantity"] == 3
        cast(ttk.Button, item["quantity_minus"]).invoke()
        assert item["quantity"] == 2
        with patch.object(gui.messagebox, "askyesno", return_value=True):
            cast(ttk.Button, item["remove_button"]).invoke()
        _sync_virtual_tiles_now(app)
        assert item["quantity"] == 0
        assert not item.get("show_zero_quantity")
        assert "tile" not in item


@pytest.mark.parametrize("keyboard", [False, True])
def test_apply_next_shortcut_with_focus_inside_edition_list(keyboard: bool) -> None:
    cards = _virtual_items(2)
    first = cards[0]
    selected = cast(Item, first["selected"])
    first["candidates"] = [selected, dict(selected, id="alternate")]
    with preview(cards) as app:
        open_editions(first)
        state = copy_dialog(app)
        gallery = cast(EditionGallery, state["gallery"])
        gallery.canvas.focus_force()
        app.root.update()
        canvas = str(gallery.canvas)
        assert str(gallery.canvas.tk.call("focus", "-lastfor", canvas)) == canvas
        if keyboard:
            gallery.canvas.event_generate("<Right>")
        else:
            gallery.choose(1)
        gallery.canvas.event_generate("<Control-Return>")
        assert copy_dialog(app)["item"] is cards[1]
        assert first["copy_printing_ids"] == ["alternate"]


def test_apply_next_scrolls_horizontally_to_the_next_grid_card() -> None:
    cards = _virtual_items(5)
    third, fourth = cards[3:]
    with preview(cards, geometry="800x620") as app:
        canvas = app.preview_canvas
        assert rect(fourth)[0] >= canvas.canvasx(canvas.winfo_width())
        open_editions(third)
        cast(ttk.Button, copy_dialog(app)["apply_next"]).invoke()
        assert copy_dialog(app)["item"] is fourth
        app.root.update()
        x, _, width, _ = rect(fourth)
        inset = sum(
            canvas.winfo_pixels(canvas.cget(option))
            for option in ("borderwidth", "highlightthickness")
        )
        assert canvas.canvasx(inset) <= x
        assert canvas.canvasx(canvas.winfo_width() - inset) >= x + width


@pytest.mark.parametrize("layout", ["Grille", "Liste"])
def test_dpi_capsule_follows_printed_faces_and_theme(layout: str) -> None:
    card = _virtual_items(1)[0]
    printing = cast(Item, card["selected"])
    printing.pop("image_uris")
    front, back = "https://images.example/front.png", "https://images.example/back.png"
    printing["card_faces"] = [{"image_uris": {"png": uri}} for uri in (front, back)]
    with preview([card]) as app:
        view_button(app, layout).invoke()
        _sync_virtual_tiles_now(app)
        capsule = cast(Canvas, card["dpi_capsule"])
        paint = cast(
            Callable[[Item], None], dynamic_attribute(app, "_refresh_dpi_capsule")
        )
        dpis = cast(dict[str, float | None], dynamic_attribute(app, "image_dpis"))

        item_option = cast(
            Callable[[int, str], str], dynamic_attribute(capsule, "itemcget")
        )

        def badge_text() -> str:
            return item_option(capsule.find_all()[-1], "text")

        assert badge_text() == "… DPI"
        dpis.update({front: 315, back: 150})
        paint(card)
        assert badge_text() == "150 DPI !"
        card["face_mode"] = "face1"
        paint(card)
        assert badge_text() == "315 DPI"
        background = capsule.cget("background")
        app.theme_button.invoke()
        assert capsule.cget("background") != background
        dpis[front] = None
        paint(card)
        assert badge_text() == "DPI ?"
        assert "scryfall_button" not in card


@pytest.mark.parametrize("columns", [6, 7, 8])
def test_long_grid_edition_fits_and_preserves_full_name(columns: int) -> None:
    card = _virtual_items(1)[0]
    printing = cast(Item, card["selected"])
    printing["set_name"] = "Commander Legends: Battle for Baldur's Gate" * 2
    with preview([card], geometry="800x620") as app:
        for button in app.preview_column_segments.winfo_children():
            if isinstance(button, ttk.Radiobutton):
                if button.cget("text") == str(columns):
                    button.invoke()
        app.root.update()
        caption = cast(ttk.Label, card["grid_edition_label"])
        shown = str(caption.cget("text"))
        assert shown.endswith("…")
        assert "Baldur" in str(dynamic_attribute(caption, "action_hint_text"))


def test_wheel_over_a_dialog_does_not_scroll_the_preview_behind_it() -> None:
    """La molette dans une boîte posée sur l’aperçu ne fait pas défiler la grille."""
    with _hidden_app() as app:
        _install_virtual_items(app, _virtual_items(4))
        dialog = tk.Toplevel(app.root)
        text = tk.Text(dialog)
        handler = cast(
            Callable[[object], str | None],
            dynamic_attribute(app, "_on_preview_mousewheel"),
        )
        canvas = app.preview_canvas
        with (
            patch.object(canvas, "winfo_viewable", return_value=True),
            patch.object(canvas, "winfo_rootx", return_value=0),
            patch.object(canvas, "winfo_rooty", return_value=0),
            patch.object(canvas, "winfo_width", return_value=800),
            patch.object(canvas, "winfo_height", return_value=600),
        ):
            event = SimpleNamespace(
                widget=text, delta=-120, num=0, x_root=10, y_root=10
            )
            assert handler(event) is None
            assert dynamic_attribute(app, "preview_wheel_job") is None
            event = SimpleNamespace(
                widget=canvas, delta=-120, num=0, x_root=10, y_root=10
            )
            assert handler(event) == "break"
        dialog.destroy()
