"""Fenêtre « Choisir l’édition » en deux panneaux : carte à gauche, liste à droite.

Vrai Tk masqué, aucun accès réseau : les images viennent du dossier
temporaire de ``LocalDeck`` ou d’un téléchargement simulé.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import pytest
from PIL import Image

import gui
from edition_gallery import CopyList, CopyRow, EditionGallery
from tests.support import dynamic_attribute
from tests.test_edition_previews import (
    LocalDeck,
    close_dialog,
    photo_size,
    popup_rows,
    shown,
    wait_for,
)

State = dict[str, object]


def gallery_of(state: State) -> EditionGallery:
    return cast(EditionGallery, state["gallery"])


def copy_list_of(state: State) -> CopyList:
    return cast(CopyList, state["copy_list"])


def row_point(copies: CopyList, copy_index: int) -> tuple[int, int]:
    """Coordonnées (fenêtre du canvas) du milieu d’une ligne d’exemplaire."""
    left, top, right, bottom = copies.row_box(copy_index)
    offset = copies.canvas.canvasy(0)
    return round((left + right) / 2), round((top + bottom) / 2 - offset)


def drawn_texts(canvas: tk.Canvas, tag: str) -> list[str]:
    return [
        item_option(canvas, item, "text")
        for item in canvas.find_withtag(tag)
        if item_type(canvas, item) == "text"
    ]


def cell_point(gallery: EditionGallery, position: int) -> tuple[int, int]:
    """Coordonnées (fenêtre du canvas) du milieu d’une cellule visible."""
    left, top, right, bottom = gallery.cell_box(position)
    offset = gallery.canvas.canvasy(0)
    return round((left + right) / 2), round((top + bottom) / 2 - offset)


def sash(panes: ttk.PanedWindow, position: int | None = None) -> int:
    """Position du séparateur, éventuellement déplacé avant lecture."""
    sashpos = cast(Callable[..., int], dynamic_attribute(panes, "sashpos"))
    if position is not None:
        sashpos(0, position)
    return sashpos(0)


def pane_count(panes: ttk.PanedWindow) -> int:
    return len(cast(Callable[[], tuple[str, ...]], dynamic_attribute(panes, "panes"))())


def item_type(canvas: tk.Canvas, item: int) -> str:
    return cast(Callable[[int], str], dynamic_attribute(canvas, "type"))(item)


def item_option(canvas: tk.Canvas, item: int, option: str) -> str:
    itemcget = cast(Callable[[int, str], str], dynamic_attribute(canvas, "itemcget"))
    return itemcget(item, option)


def scrolled(gallery: EditionGallery) -> float:
    """Part de la liste masquée au-dessus de la vue."""
    yview = cast(
        Callable[[], tuple[float, float]], dynamic_attribute(gallery.canvas, "yview")
    )
    return yview()[0]


def drawn_items(gallery: EditionGallery) -> int:
    return len(gallery.canvas.find_withtag("cell"))


@pytest.mark.usefixtures("large_screen")
def test_two_panes_share_the_width_and_remember_the_sash(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        panes = cast(ttk.PanedWindow, state["panes"])
        app.root.update()
        assert str(panes.cget("orient")) == "horizontal"
        assert pane_count(panes) == 2
        ratio = sash(panes) / panes.winfo_width()
        assert ratio == pytest.approx(gui.LEFT_PANE_SHARE, abs=0.02)
        # Plus grande que l’ancienne fenêtre (860 × 700), et centrée sur l’écran.
        assert window.winfo_width() >= 1000 and window.winfo_height() >= 700

        # Un séparateur poussé trop loin est ramené ; la proportion est retenue.
        sash(panes, panes.winfo_width() - 20)
        panes.event_generate("<ButtonRelease-1>")
        assert sash(panes) / panes.winfo_width() == pytest.approx(0.75, abs=0.01)
        sash(panes, round(panes.winfo_width() * 0.5))
        panes.event_generate("<ButtonRelease-1>")
        window.geometry("1000x720")
        window.update()
        close_dialog(state)
        assert cast(
            dict[bool, tuple[int, int]], dynamic_attribute(app, "copy_popup_sizes")
        )[True] == (1000, 720)
        assert cast(dict[bool, float], dynamic_attribute(app, "copy_popup_ratios"))[
            True
        ] == pytest.approx(0.5, abs=0.01)

        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        panes = cast(ttk.PanedWindow, state["panes"])
        window.update()
        assert (window.winfo_width(), window.winfo_height()) == (1000, 720)
        assert sash(panes) / panes.winfo_width() == pytest.approx(0.5, abs=0.02)
        close_dialog(state)


def test_click_selects_and_hover_previews_until_the_pointer_leaves(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        (row,) = popup_rows(state)
        gallery = gallery_of(state)
        image = cast(ttk.Label, state["image"])
        wait_for(app.root, lambda: row.get("photo") is not None)
        selected_photo = row["photo"]

        x, y = cell_point(gallery, 1)
        # Tk sous Windows attend l’entrée du pointeur avant un mouvement simulé.
        gallery.canvas.event_generate("<Enter>", x=x, y=y)
        gallery.canvas.event_generate("<Motion>", x=x, y=y)
        assert gallery.hovered == 1
        wait_for(app.root, lambda: state.get("hover_photo") is not None)
        assert shown(image) == str(state["hover_photo"])
        assert photo_size(state["hover_photo"])[0] > photo_size(selected_photo)[1] / 2
        assert row["selected_id"] == "front"

        gallery.canvas.event_generate("<Leave>")
        assert shown(image) == str(selected_photo)
        assert state["hover_index"] is None

        gallery.canvas.event_generate("<Button-1>", x=x, y=y)
        assert row["selected_id"] == "two" and gallery.selected == 1
        wait_for(app.root, lambda: row.get("photo") is not selected_photo)
        assert shown(image) == str(row["photo"])
        close_dialog(state)
        assert deck.item["copy_printing_ids"] == ["two"]


def test_selected_cell_is_marked_by_more_than_color(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        app.root.update()
        canvas = gallery.canvas
        marks = [
            item
            for item in canvas.find_withtag("cell")
            if item_type(canvas, item) == "text"
            and item_option(canvas, item, "text") == "✓"
        ]
        assert len(marks) == 1
        borders = {
            float(item_option(canvas, item, "width"))
            for item in canvas.find_withtag("cell")
            if item_type(canvas, item) == "rectangle"
            and item_option(canvas, item, "outline") == app.ui_colors["accent"]
        }
        assert borders == {3.0}
        close_dialog(state)


def test_sources_are_told_apart_by_text_and_tint(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards[1]["scryfall_uri"] = "https://scryfall.com/card/two"
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        sources = [entry.source for entry in gallery.entries]
        assert sources[:2] == ["Gatherer", "Scryfall"]
        assert [entry.scryfall for entry in gallery.entries][:2] == [False, True]
        close_dialog(state)


@pytest.mark.parametrize("dark", [False, True], ids=["clair", "sombre"])
def test_dpi_capsules_use_the_theme_colors(tmp_path: Path, dark: bool) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.item["candidate_dpis"] = {0: 300.0, 1: 150.0}
    deck.item["candidate_dpi_errors"] = {2}
    with deck.visible(tmp_path) as app:
        if app.dark_mode != dark:
            app.theme_button.invoke()
        with patch.object(app, "_schedule_variant_scan"):
            state = deck.open_dialog(app)
        gallery = gallery_of(state)
        app.root.update()
        colors = app.ui_colors
        canvas = gallery.canvas
        captions = {
            item_option(canvas, item, "text"): item_option(canvas, item, "fill")
            for item in canvas.find_withtag("cell")
            if item_type(canvas, item) == "text"
            and "DPI" in item_option(canvas, item, "text")
        }
        assert captions == {
            "300 DPI": colors["accent_pressed"],
            "150 DPI !": colors["warning"],
            "DPI ?": colors["muted"],
        }
        close_dialog(state)


def test_five_hundred_printings_open_fast_with_bounded_widgets(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards.extend(dict(deck.cards[0], id=f"copy-{i}") for i in range(497))
    with deck.visible(tmp_path) as app:
        jobs: list[tuple[object, ...]] = []

        def record(job: tuple[object, ...], *, priority: int = 0) -> None:
            del priority
            jobs.append(job)

        with (
            patch.object(app.preview_jobs, "put", side_effect=record),
            patch.object(app, "_schedule_variant_scan"),
        ):
            started = time.perf_counter()
            state = deck.open_dialog(app)
            app.root.update()
            elapsed = time.perf_counter() - started
            gallery = gallery_of(state)
            assert len(gallery.entries) == 500
            assert elapsed < 2.0
            window = cast(tk.Toplevel, state["window"])
            widgets: list[tk.Misc] = [window]
            count = 0
            while widgets:
                widget = widgets.pop()
                count += 1
                widgets.extend(widget.winfo_children())
            assert count < 80
            assert len(gallery.drawn) <= 18
            assert drawn_items(gallery) < 18 * 12
            # Seules les miniatures dessinées restent demandées ; celles des
            # mises en page intermédiaires de l’ouverture sont annulées.
            thumbnails = [job for job in jobs if job[0] == "gallery_thumbnail"]
            assert 0 < len(thumbnails) < 3 * len(gallery.drawn)
            live = {
                cast(int, job[3])
                for job in thumbnails
                if not cast(threading.Event, job[2]).is_set()
            }
            drawn = {gallery.entries[i].candidate for i in gallery.drawn}
            assert live and live <= drawn

            # Défiler annule les demandes sorties de l’écran.
            first_tickets = dict(cast(dict[int, object], state["thumb_tickets"]))
            gallery.canvas.yview_moveto(0.5)
            gallery.repaint()
            assert all(
                cast(tuple[object, threading.Event], entry)[1].is_set()
                for index, entry in first_tickets.items()
                if index not in cast(dict[int, object], state["thumb_tickets"])
            )
            assert len(gallery.drawn) <= 18
        close_dialog(state)


def test_thumbnail_downloads_the_reduced_scryfall_image(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    small = "https://cards.scryfall.io/small/front/x/new.jpg"
    deck.cards.append(
        {
            "id": "new",
            "lang": "fr",
            "scryfall_uri": "https://scryfall.com/card/new",
            "image_uris": {
                "png": "https://cards.scryfall.io/png/front/x/new.png",
                "small": small,
            },
        }
    )
    downloads: list[str] = []

    def fake_download(uri: str, path: Path, _session: object) -> bool:
        downloads.append(uri)
        Image.new("RGB", (146, 204), "purple").save(path, "PNG")
        return False

    with deck.visible(tmp_path) as app:
        with (
            patch.object(app, "_download_preview_file", side_effect=fake_download),
            patch.object(app, "_schedule_variant_scan"),
        ):
            state = deck.open_dialog(app)
            gallery = gallery_of(state)
            wait_for(app.root, lambda: gallery.photos.get(3) is not None)
        # The large preview of the selected printing may load as well: only
        # the new printing's downloads tell how its thumbnail was fetched.
        assert [uri for uri in downloads if "/x/new." in uri] == [small]
        width, height = photo_size(gallery.photos[3])
        assert width <= 146 and height <= 204
        close_dialog(state)


def test_keyboard_moves_are_kept_and_escape_closes(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        (row,) = popup_rows(state)
        gallery = gallery_of(state)
        canvas = gallery.canvas
        canvas.focus_force()
        app.root.update()
        # Le focus que la fenêtre donne à la liste, même si une autre application
        # garde le focus du système pendant les tests.
        assert str(canvas.tk.call("focus", "-lastfor", str(canvas))) == str(canvas)
        assert int(canvas.cget("highlightthickness")) > 0  # Focus visible.
        canvas.event_generate("<End>")
        assert row["selected_id"] == "broken"
        canvas.event_generate("<Home>")
        assert row["selected_id"] == "front"
        canvas.event_generate("<Right>")
        assert row["selected_id"] == "two"
        canvas.event_generate("<Escape>")
        assert dynamic_attribute(app, "copy_popup_state") is None
        assert deck.item["copy_printing_ids"] == ["two"]

        state = deck.open_dialog(app)
        canvas = gallery_of(state).canvas
        canvas.focus_force()
        app.root.update()
        canvas.event_generate("<Left>")
        canvas.event_generate("<Return>")
        assert dynamic_attribute(app, "copy_popup_state") is None
        assert deck.item["copy_printing_ids"] == ["front"]


def _last_option(options: list[int]) -> int:
    return options[-1]


def test_enter_on_a_focused_button_presses_that_button(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        button = next(
            widget
            for widget in cast(ttk.Frame, state["list_pane"]).winfo_children()
            for widget in (widget, *widget.winfo_children())
            if isinstance(widget, ttk.Button) and widget.cget("text") == "Aléatoire"
        )
        button.focus_force()
        app.root.update()
        with patch.object(gui.random, "choice", side_effect=_last_option):
            button.event_generate("<Return>")
        # The button ran: the window stays open on the new printing.
        assert dynamic_attribute(app, "copy_popup_state") is state
        assert popup_rows(state)[0]["selected_id"] == "broken"
        close_dialog(state)


def test_wheel_over_the_list_pane_scrolls_the_list(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(30))
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        window = cast(tk.Toplevel, state["window"])
        app.root.update()
        count = cast(ttk.Label, state["count"])
        assert count.cget("text") == "33 éditions"
        x, y = count.winfo_rootx() + 4, count.winfo_rooty() + 4
        with patch.object(window, "winfo_containing", return_value=count):
            count.event_generate("<MouseWheel>", delta=-120, rootx=x, rooty=y)
        assert scrolled(gallery) > 0
        top = scrolled(gallery)
        image = cast(ttk.Label, state["image"])
        with patch.object(window, "winfo_containing", return_value=image):
            image.event_generate("<MouseWheel>", delta=-120)
        assert scrolled(gallery) == top
        close_dialog(state)


@pytest.mark.usefixtures("large_screen")
@pytest.mark.parametrize("size", [(760, 520), (860, 700), (1600, 900)])
def test_every_size_keeps_the_card_the_list_and_the_footer_visible(
    tmp_path: Path, size: tuple[int, int]
) -> None:
    deck = LocalDeck(tmp_path, 3)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        window.geometry(f"{size[0]}x{size[1]}")
        first = popup_rows(state)[0]
        image = cast(ttk.Label, state["image"])

        def fitted() -> bool:
            photo = first.get("photo")
            return photo is not None and (
                photo_size(photo)[0] <= image.winfo_width()
                and photo_size(photo)[1] <= image.winfo_height()
            )

        wait_for(app.root, fitted)
        gallery = gallery_of(state)
        assert 1 <= gallery.columns <= 3
        if size[0] >= 1600:
            assert gallery.columns == 3
        assert gallery.winfo_viewable() and gallery.canvas.winfo_height() > 100
        copies = copy_list_of(state)
        assert copies.winfo_viewable() and copies.canvas.winfo_height() > 100
        # The list stays left of the large image, inside the card pane.
        assert copies.winfo_rootx() + copies.winfo_width() <= image.winfo_rootx()
        pending: list[tk.Misc] = [cast(ttk.Frame, state["footer"])]
        while pending:
            widget = pending.pop()
            if isinstance(widget, ttk.Button) and widget.winfo_manager():
                x = widget.winfo_rootx() - window.winfo_rootx()
                y = widget.winfo_rooty() - window.winfo_rooty()
                assert x + widget.winfo_width() <= window.winfo_width()
                assert y + widget.winfo_height() <= window.winfo_height()
            pending.extend(widget.winfo_children())
        close_dialog(state)


def test_apply_all_gives_every_copy_the_active_edition(tmp_path: Path) -> None:
    """« Appliquer à tous » change les exemplaires ; le deck suit à la fermeture."""
    deck = LocalDeck(tmp_path, 3)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        copies = copy_list_of(state)
        app.root.update()
        x, y = row_point(copies, 2)
        copies.canvas.event_generate("<Button-1>", x=x, y=y)
        gallery_of(state).choose(1)
        button = cast(ttk.Button, state["apply_all"])
        assert button.winfo_viewable()
        button.invoke()
        app.root.update()
        assert state["active_copy"] == 2
        assert [row.candidate for row in copies.rows] == [1, 1, 1]
        assert [row["selected_id"] for row in popup_rows(state)] == ["two"] * 3
        assert dynamic_attribute(app, "copy_popup_state") is state
        close_dialog(state)
        assert deck.item["copy_printing_ids"] == ["two"] * 3


def test_single_copy_needs_no_apply_all_button(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        assert deck.open_dialog(app)["apply_all"] is None


def test_copy_list_edits_one_copy_at_a_time(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 3)
    deck.cards[0].update(set="dom")
    deck.cards[1].update(set="m19")
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        copies = copy_list_of(state)
        app.root.update()
        assert copies.title.cget("text") == "Exemplaires (3)"
        assert [(row.candidate, row.code) for row in copies.rows] == [(0, "DOM")] * 3
        # Each row: the copy's number alone in its badge, then the set code.
        texts = drawn_texts(copies.canvas, "row")
        assert texts[::2] == ["1", "2", "3"]
        assert all(text.startswith("DOM · ") for text in texts[1::2])

        x, y = row_point(copies, 2)
        copies.canvas.event_generate("<Button-1>", x=x, y=y)
        assert state["active_copy"] == 2 and copies.selected == 2
        gallery = gallery_of(state)
        gallery.choose(1)
        assert [row["selected_id"] for row in popup_rows(state)] == [
            "front",
            "front",
            "two",
        ]
        app.root.update()
        assert copies.rows[2].candidate == 1 and copies.rows[2].code == "M19"
        assert drawn_texts(copies.canvas, "row")[-2] == "3"
        assert drawn_texts(copies.canvas, "row")[-1].startswith("M19 · ")

        # The keyboard moves in the list; Left and Right do not.
        copies.canvas.focus_force()
        app.root.update()
        copies.canvas.event_generate("<Home>")
        assert state["active_copy"] == 0 and gallery.selected == 0
        copies.canvas.event_generate("<Down>")
        assert state["active_copy"] == 1
        copies.canvas.event_generate("<Right>")
        assert state["active_copy"] == 1
        close_dialog(state)
        assert deck.item["copy_printing_ids"] == ["front", "front", "two"]


def test_copy_list_shows_the_thumbnail_of_each_chosen_printing(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        copies = copy_list_of(state)
        wait_for(app.root, lambda: bool(copies.photos.get(0)))
        width, height = photo_size(copies.photos[0])
        # The illustration alone, filling the art-shaped box.
        assert (width, height) == (56, 41)
        images = [
            item
            for item in copies.canvas.find_withtag("row")
            if item_type(copies.canvas, item) == "image"
        ]
        assert len(images) == 2
        # Another printing for one copy brings its own thumbnail.
        gallery_of(state).choose(1)
        wait_for(app.root, lambda: bool(copies.photos.get(1)))
        close_dialog(state)


def test_wheel_over_the_copy_list_scrolls_it_not_the_gallery(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 30)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        copies = copy_list_of(state)
        gallery = gallery_of(state)
        app.root.update()
        before = scrolled(gallery)
        with patch.object(window, "winfo_containing", return_value=copies.canvas):
            copies.canvas.event_generate("<MouseWheel>", delta=-120)
        yview = cast(
            Callable[[], tuple[float, float]], dynamic_attribute(copies.canvas, "yview")
        )
        assert yview()[0] > 0
        assert scrolled(gallery) == before
        # Selecting the last copy keeps its row in view.
        copies.canvas.focus_force()
        app.root.update()
        copies.canvas.event_generate("<End>")
        assert state["active_copy"] == 29
        assert yview()[1] > 0.99
        close_dialog(state)


def test_a_single_copy_has_no_list(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        assert state["copy_list"] is None
        close_dialog(state)


def test_filters_update_the_list_and_its_count(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards[1]["isFoil"] = True
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        count = cast(ttk.Label, state["count"])
        assert count.cget("text") == "3 éditions"
        foil = next(
            widget
            for widget in cast(list[ttk.Checkbutton], state["switches"])
            if widget.cget("text") == "Foil"
        )
        foil.invoke()
        assert count.cget("text") == "1 édition"
        assert [entry.candidate for entry in gallery_of(state).entries] == [1]
        foil.invoke()
        assert count.cget("text") == "3 éditions"
        close_dialog(state)


def hover(app: gui.DeckPrintApp) -> Callable[[int | None], None]:
    return cast(
        Callable[[int | None], None], dynamic_attribute(app, "_hover_copy_edition")
    )


def test_new_printings_during_a_hover_end_that_hover(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        (row,) = popup_rows(state)
        wait_for(app.root, lambda: row.get("photo") is not None)
        hover(app)(2)  # Survol en attente sur la dernière impression.
        deck.cards.pop()  # La recherche d’éditions raccourcit la liste.
        refresh = cast(
            Callable[[dict[str, object]], None],
            dynamic_attribute(app, "_refresh_copy_popup_candidates"),
        )
        refresh(deck.item)
        assert state["hover_index"] is None and state["hover_job"] is None
        time.sleep(0.15)
        app.root.update()  # Aucun aperçu périmé ni IndexError différé.
        assert shown(cast(ttk.Label, state["image"])) == str(row["photo"])
        close_dialog(state)


def test_leaving_the_list_restores_the_status_of_a_choice_without_image(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.item["selected"] = deck.cards[2]  # « broken » : aucun visuel.
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        image = cast(ttk.Label, state["image"])
        assert image.cget("text") == "Aucun visuel disponible"
        hover(app)(0)
        wait_for(app.root, lambda: state.get("hover_photo") is not None)
        hover(app)(None)
        assert not shown(image)
        assert image.cget("text") == "Aucun visuel disponible"
        close_dialog(state)


def test_keyboard_choice_replaces_the_hovered_image(tmp_path: Path) -> None:
    """Choisir au clavier pendant que le pointeur reste sur une autre case."""
    deck = LocalDeck(tmp_path, 1)
    deck.cards.insert(1, dict(deck.cards[0], id="same-visual"))
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        (row,) = popup_rows(state)
        gallery = gallery_of(state)
        image = cast(ttk.Label, state["image"])
        wait_for(app.root, lambda: row.get("photo") is not None)
        front_photo = row["photo"]
        x, y = cell_point(gallery, 2)
        gallery.canvas.event_generate("<Enter>", x=x, y=y)
        gallery.canvas.event_generate("<Motion>", x=x, y=y)
        assert gallery.hovered == 2
        wait_for(app.root, lambda: state.get("hover_photo") is not None)
        hovered_photo = state["hover_photo"]
        assert shown(image) == str(hovered_photo)
        gallery.canvas.focus_force()
        gallery.canvas.event_generate("<Right>")  # Choisit la case 1, avec visuel.
        assert row["selected_id"] == "same-visual"
        # Avant la fin du rendu, l’image du choix précédent revient, pas la survolée.
        assert shown(image) == str(front_photo)
        assert gallery.hovered is None
        wait_for(app.root, lambda: row.get("photo") is not front_photo)
        assert shown(image) == str(row["photo"])
        close_dialog(state)


def test_wheel_over_the_scrollbar_scrolls_the_list(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(30))
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        app.root.update()
        gallery.scrollbar.event_generate("<MouseWheel>", delta=-120)
        app.root.update()
        assert scrolled(gallery) > 0
        close_dialog(state)


def test_a_measurement_changing_the_filtered_list_keeps_the_scroll(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(30))
    dpis = {index: 300.0 for index in range(len(deck.cards))}
    del dpis[20]
    deck.item["candidate_dpis"] = dpis
    with deck.visible(tmp_path) as app:
        with patch.object(app, "_schedule_variant_scan"):
            state = deck.open_dialog(app)
        gallery = gallery_of(state)
        app.edition_filters[2].set(True)
        refresh = cast(
            Callable[..., None], dynamic_attribute(app, "_refresh_copy_gallery")
        )
        refresh(state, reset=True)
        app.root.update()
        gallery.canvas.yview_moveto(0.6)
        gallery.repaint()
        before = scrolled(gallery)
        assert before > 0.3
        dpis[20] = 300.0  # Une mesure fait entrer une impression dans le filtre.
        apply = cast(
            Callable[[dict[str, object]], None],
            dynamic_attribute(app, "_apply_dpi_highlights"),
        )
        apply(deck.item)
        assert len(gallery.entries) == len(deck.cards)
        assert scrolled(gallery) == pytest.approx(before, abs=0.1)
        app.edition_filters[2].set(False)
        close_dialog(state)


def test_a_failed_thumbnail_is_not_downloaded_again(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    deck.cards.append(
        {
            "id": "offline",
            "lang": "fr",
            "image_uris": {"png": "https://cards.scryfall.io/png/front/x/off.png"},
        }
    )
    attempts: list[str] = []

    def unreachable(uri: str, _path: Path, _session: object) -> bool:
        if "off.png" in uri:
            attempts.append(uri)
        raise RuntimeError("Hors ligne")

    with deck.visible(tmp_path) as app:
        with (
            patch.object(app, "_download_preview_file", side_effect=unreachable),
            patch.object(app, "_schedule_variant_scan"),
        ):
            state = deck.open_dialog(app)
            gallery = gallery_of(state)
            wait_for(app.root, lambda: 3 in gallery.photos)
            assert gallery.photos[3] is None
            tried = len(attempts)
            gallery.canvas.yview_moveto(0.0)
            gallery.clear_thumbnails()
            gallery.repaint()
            time.sleep(0.2)
            app.root.update()
            assert len(attempts) == tried
            assert gallery.photos.get(3, "absent") is None
        close_dialog(state)


@pytest.mark.parametrize("quantity", [1, 3])
def test_dpi_results_preserve_visible_gallery_position(
    tmp_path: Path, quantity: int
) -> None:
    deck = LocalDeck(tmp_path, quantity)
    deck.cards[:] = [
        {"id": f"card-{index}", "lang": "fr", "image_uris": {"small": "no-print-uri"}}
        for index in range(600)
    ]
    deck.item["selected"] = deck.cards[0]
    deck.item["candidate_dpis"] = {index: 300 for index in range(1, 600, 2)}
    with deck.visible(tmp_path) as app, patch.object(app, "_schedule_variant_scan"):
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        app.edition_filters[2].set(True)
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_copy_gallery")
        )
        refresh()
        app.root.update()
        gallery.canvas.yview_moveto(0.5)
        gallery.repaint()
        app.root.update()
        # A partial row makes a jump to its top visible even when its index survives.
        gallery.canvas.yview_scroll(3, "units")
        gallery.repaint()
        before_top = gallery.canvas.canvasy(0)
        visible = [
            entry.candidate
            for position, entry in enumerate(gallery.entries)
            if gallery.cell_box(position)[3] > before_top
            and gallery.cell_box(position)[1]
            < before_top + gallery.canvas.winfo_height()
        ]
        anchor = visible[0]
        before = gallery.cell_box(gallery.positions[anchor])[1] - before_top
        dpis = cast(dict[int, float], deck.item["candidate_dpis"])
        # Several DPI results become available ahead of the viewport.
        for index in (0, 2, 4, 6, 8, 10):
            dpis[index] = 300
            refresh()
            app.root.update()
            offset = gallery.cell_box(gallery.positions[anchor])[
                1
            ] - gallery.canvas.canvasy(0)
            assert offset == pytest.approx(before, abs=1)
        # When the first visible card is removed, keep another visible card stable.
        next_anchor = visible[-1]
        before = gallery.cell_box(gallery.positions[next_anchor])[
            1
        ] - gallery.canvas.canvasy(0)
        dpis[anchor] = 100
        refresh()
        app.root.update()
        offset = gallery.cell_box(gallery.positions[next_anchor])[
            1
        ] - gallery.canvas.canvasy(0)
        assert offset == pytest.approx(before, abs=1)
        close_dialog(state)


def test_custom_edition_applies_to_one_copy_and_keeps_dpi(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    image = tmp_path / "custom.png"
    Image.new("RGB", (750, 1050), "blue").save(image)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        with patch.object(
            app, "_choose_custom_image", return_value=(image.as_uri(), 300.0)
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_add_custom_edition"))()
        rows = popup_rows(state)
        assert str(rows[0]["selected_id"]).startswith("custom-")
        assert rows[1]["selected_id"] == "front"
        copies = copy_list_of(state)
        assert copies.rows[0].dpi == "300 DPI"
        window = cast(tk.Toplevel, state["window"])
        close_dialog(state)
        assert not window.winfo_exists()
        assert dynamic_attribute(app, "copy_popup_state") is None
        assert (
            cast(dict[str, object], deck.item["selected"])["id"]
            == rows[0]["selected_id"]
        )
        assert cast(list[str], deck.item["copy_printing_ids"])[0].startswith("custom-")


def test_each_copy_shows_its_own_measured_dpi(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    deck.cards[0]["set"] = "dom"
    deck.cards[1]["set"] = "m19"
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        rows = popup_rows(state)
        cast(
            Callable[[int, int], None], dynamic_attribute(app, "_select_copy_edition")
        )(1, 1)
        faces = cast(
            Callable[[dict[str, object]], tuple[str, ...]],
            dynamic_attribute(gui, "card_face_uris"),
        )
        uris = faces(deck.cards[1])
        for uri in uris:
            app.image_dpis[uri] = 220.0
        app.image_dpis[faces(deck.cards[0])[0]] = 300.0
        cast(
            Callable[..., None],
            dynamic_attribute(app, "_refresh_copy_popup_candidates"),
        )(deck.item)
        copies = copy_list_of(state)
        assert [row.dpi for row in copies.rows] == ["300 DPI", "220 DPI"]
        assert rows[1]["selected_id"] == "two"
        close_dialog(state)



def test_custom_image_wide_transparent_can_be_selected(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    image = tmp_path / "capture.png"
    Image.new("RGBA", (1085, 268), (20, 50, 90, 100)).save(image)
    with (
        deck.visible(tmp_path) as app,
        patch.object(gui, "WORK_DIR", tmp_path),
        patch.object(gui.filedialog, "askopenfilename", return_value=str(image)),
    ):
        state = deck.open_dialog(app)
        cast(Callable[[], None], dynamic_attribute(app, "_add_custom_edition"))()
        wait_for(app.root, lambda: popup_rows(state)[0].get("photo") is not None)
        assert str(popup_rows(state)[0]["selected_id"]).startswith("custom-")
        close_dialog(state)
        assert cast(list[str], deck.item["copy_printing_ids"])[0].startswith("custom-")


def test_custom_image_error_keeps_edition_window_usable(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    image = tmp_path / "capture.png"
    Image.new("RGB", (1085, 268), "blue").save(image)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        with (
            patch.object(
                app, "_choose_custom_image", return_value=(image.as_uri(), 76.0)
            ),
            patch.object(app, "_select_copy_edition", side_effect=ValueError("test")),
            patch.object(gui.messagebox, "showerror") as warning,
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_add_custom_edition"))()
        warning.assert_called_once()
        assert len(deck.cards) == 3
        assert popup_rows(state)[0]["selected_id"] == "front"
        close_dialog(state)


def test_failed_apply_keeps_window_open_and_cancel_works(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        cast(
            Callable[[int, int], None], dynamic_attribute(app, "_select_copy_edition")
        )(0, 1)
        window = cast(tk.Toplevel, state["window"])
        with (
            patch.object(app, "_variant_changed", side_effect=tk.TclError("index")),
            patch.object(gui.messagebox, "showerror") as warning,
        ):
            close_dialog(state)
        warning.assert_called_once()
        assert window.winfo_exists()
        assert dynamic_attribute(app, "copy_popup_state") is state
        close_dialog(state)
        assert not window.winfo_exists()


def test_custom_image_apply_and_next_closes_and_navigates(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    image = tmp_path / "capture.png"
    Image.new("RGBA", (1085, 268), (20, 50, 90, 100)).save(image)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        with patch.object(
            app, "_choose_custom_image", return_value=(image.as_uri(), 76.0)
        ):
            cast(Callable[[], None], dynamic_attribute(app, "_add_custom_edition"))()
        target = {"virtual_rect": (0, 0, 100, 100)}
        with (
            patch.object(app, "_adjacent_visible_edition_item", return_value=target),
            patch.object(app, "_show_edition_item") as next_card,
        ):
            cast(Callable[[], str], dynamic_attribute(app, "_apply_copy_and_next"))()
        next_card.assert_called_once_with(target)
        assert not cast(tk.Toplevel, state["window"]).winfo_exists()
        assert str(cast(dict[str, object], deck.item["selected"])["id"]).startswith(
            "custom-"
        )


def test_copy_list_dpi_text_fits_in_row(tmp_path: Path) -> None:
    """Le code d’extension et les DPI restent visibles dans la ligne."""
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        copies = copy_list_of(state)
        app.root.update()
        copies.set_row(0, CopyRow(candidate=0, code="TRK", dpi="297 DPI"))
        copies.repaint()
        canvas = copies.canvas
        item_type = cast(Callable[[int], str], dynamic_attribute(canvas, "type"))
        item_text = cast(
            Callable[[int, str], str], dynamic_attribute(canvas, "itemcget")
        )
        label = next(
            item for item in canvas.find_withtag("row")
            if item_type(item) == "text" and item_text(item, "text") == "TRK · 297 DPI"
        )
        assert canvas.bbox(label)[2] <= copies.row_box(0)[2]


def test_switches_sit_beside_the_custom_visual_and_removal_is_a_large_icon(
    tmp_path: Path,
) -> None:
    """Interrupteurs à côté de « Visuel personnalisé » ; corbeille agrandie."""
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        app.root.update()
        switches = cast(list[ttk.Checkbutton], state["switches"])
        assert [switch.cget("text") for switch in switches] == [
            "Full art", "Foil", "200 DPI ou plus", "FR", "EN",
        ]
        styles = {str(switch.cget("style")) for switch in switches}
        assert styles == {"Switch.TCheckbutton"}
        summary = cast(ttk.Frame, state["summary"])
        custom = next(
            widget
            for widget in summary.winfo_children()
            if isinstance(widget, ttk.Button)
            and widget.cget("text") == "+ Visuel personnalisé"
        )
        assert all(switch.master is summary for switch in switches)
        # First switch on the custom visual's line, right after it.
        first = switches[0]
        assert first.winfo_rootx() > custom.winfo_rootx() + custom.winfo_width()
        assert abs(
            (first.winfo_rooty() + first.winfo_height() / 2)
            - (custom.winfo_rooty() + custom.winfo_height() / 2)
        ) <= 2
        for switch in switches:
            assert switch.winfo_viewable()
        switches[1].invoke()
        assert app.edition_filters[1].get()
        switches[1].invoke()

        remove = cast(ttk.Button, state["remove_copies"])
        previous = cast(ttk.Button, state["apply_previous"])
        assert remove.cget("text") == "Retirer de l’impression…"
        assert str(remove.cget("compound")) == "image"
        icon = str(remove.cget("image")[0])
        assert int(remove.tk.call("image", "height", icon)) == gui.COPY_REMOVE_ICON_SIZE
        # A little taller than the icons beside it.
        assert 0 < gui.COPY_REMOVE_ICON_SIZE - gui.ACTION_ICON_SIZE <= 4
        assert abs(remove.winfo_height() - previous.winfo_height()) <= 2
        close_dialog(state)


@pytest.mark.parametrize("quantity", [1, 3])
def test_open_at_first_row_even_when_last_printing_is_selected(
    tmp_path: Path, quantity: int
) -> None:
    deck = LocalDeck(tmp_path, quantity)
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(40))
    deck.item["selected"] = deck.cards[-1]
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        app.root.update()
        assert gallery.selected == len(deck.cards) - 1
        assert scrolled(gallery) == 0
        gallery.canvas.yview_moveto(0.7)
        close_dialog(state)
        reopened = deck.open_dialog(app)
        app.root.update()
        assert scrolled(gallery_of(reopened)) == 0
        close_dialog(reopened)


def test_short_gallery_never_scrolls_above_first_row(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        gallery = gallery_of(state)
        canvas = gallery.canvas
        app.root.update()
        entries = gallery.entries
        gallery.update_entries(entries[:1])
        inset = int(canvas.cget("highlightthickness"))
        for direction in (-1, 1, -1):
            canvas.yview_scroll(direction * 50, "units")
            app.root.update()
            assert canvas.canvasy(inset) == 0
        gallery.update_entries(entries)
        assert canvas.canvasy(inset) == 0
        close_dialog(state)
