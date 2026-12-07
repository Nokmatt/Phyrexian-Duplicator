"""Interaction tests with real Tk widgets and deterministic local card images."""

from __future__ import annotations

import hashlib
import io
import queue
import time
import tkinter as tk
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import pytest
from PIL import Image, ImageTk

import gui
from edition_picker import (
    MENU_OPACITY,
    EditionPicker,
    hover_preview_position,
    popup_geometry,
)
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]

Printing = dict[str, object]


def wait_for(root: tk.Tk, condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        root.update()
        if condition():
            return
        time.sleep(0.012)
    raise AssertionError("La fenêtre Tk n’a pas reçu le résultat attendu.")


TWO_FACE_URIS = (
    "https://images.invalid/large.png",
    "https://images.invalid/small.png",
)


class LocalDeck:
    def __init__(self, folder: Path, quantity: int):
        def image_uri(name: str, dpi: int) -> dict[str, str]:
            uri = f"https://images.invalid/{name}.png"
            digest = hashlib.sha256(uri.encode()).hexdigest()
            size = (round(2.5 * dpi), round(3.5 * dpi))
            Image.new("RGB", size, "green").save(folder / f"{digest}.img", "PNG")
            return {"png": uri}

        self.cards: list[Printing] = [
            {"id": "front", "lang": "fr", "image_uris": image_uri("front", 300)},
            {
                "id": "two",
                "lang": "en",
                "card_faces": [
                    {"image_uris": image_uri("large", 400)},
                    {"image_uris": image_uri("small", 200)},
                ],
            },
            {"id": "broken", "lang": "en", "image_uris": {"small": "no-print-uri"}},
        ]
        self.item: dict[str, object] = {
            "name": "Test",
            "quantity": quantity,
            "candidates": self.cards,
            "selected": self.cards[0],
            "warning": "",
        }

    @contextmanager
    def visible(self, folder: Path, token: bool = False) -> Generator[gui.DeckPrintApp]:
        with (
            _hidden_app() as app,
            patch.object(gui, "PREVIEW_DIR", folder),
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
            patch.object(app, "_notify_completion_async"),
            patch(
                "requests.Session.get",
                side_effect=AssertionError("Accès réseau inattendu"),
            ),
        ):
            app.root.deiconify()
            app.root.update()
            install = cast(
                Callable[[dict[str, object]], None],
                dynamic_attribute(app, "_install_preparation"),
            )
            install(
                {
                    "rows": [{"quantity": self.item["quantity"]}],
                    "cards": [] if token else [self.item],
                    "tokens": [self.item] if token else [],
                    "languages": ["fr", "en"],
                    "include_tokens": token,
                    "source": "Test",
                    "is_url": False,
                }
            )
            wait_for(app.root, lambda: "copy_choice_button" in self.item)
            yield app

    def open_dialog(self, app: gui.DeckPrintApp) -> dict[str, object]:
        cast(ttk.Button, self.item["copy_choice_button"]).invoke()
        return cast(dict[str, object], dynamic_attribute(app, "copy_popup_state"))


def finish_dialog(state: dict[str, object], label: str) -> None:
    window = cast(tk.Toplevel, state["window"])
    footer = window.winfo_children()[0].winfo_children()[-1]
    for button in footer.winfo_children():
        if isinstance(button, ttk.Button) and button.cget("text") == label:
            button.invoke()
            return
    raise AssertionError(f"Bouton absent : {label}")


def popup_rows(state: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], state["rows"])


def photo_size(value: object) -> tuple[int, int]:
    photo = cast(ImageTk.PhotoImage, value)
    return photo.width(), photo.height()


def test_edit_dialog_uses_main_windows_monitor(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    monitor = (-1400, 60, -200, 920)
    with (
        deck.visible(tmp_path) as app,
        patch.object(gui, "monitor_work_area", return_value=monitor) as work,
        patch.object(tk.Toplevel, "geometry", autospec=True) as geometry,
    ):
        deck.open_dialog(app)
        work.assert_called_once_with(app.root)
        assert geometry.call_args.args[1] == "860x700+-1230+140"


def test_single_copy_footer_survives_minimum_size(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        row = popup_rows(state)[0]
        wait_for(app.root, lambda: row.get("photo") is not None)
        window.geometry("640x420")
        window.update()
        footer = window.winfo_children()[0].winfo_children()[-1]
        buttons = footer.winfo_children()
        assert {button.cget("text") for button in buttons} == {
            "Annuler", "Appliquer", "Appliquer et passer à la carte suivante",
            "Carte précédente", "Passer à l’impression", "Retirer de l’impression…",
        }
        for button in buttons:
            assert button.winfo_viewable()
            x = button.winfo_rootx() - window.winfo_rootx()
            y = button.winfo_rooty() - window.winfo_rooty()
            assert 0 <= x < x + button.winfo_width() <= window.winfo_width()
            assert 0 <= y < y + button.winfo_height() <= window.winfo_height()
        assert cast(ttk.Button, state["apply_previous"]).instate(["disabled"])
        assert cast(ttk.Button, state["apply_next"]).instate(["disabled"])
        cast(ttk.Button, state["apply_print"]).invoke()
        app.root.update()
        assert app.pdf_tab.winfo_ismapped()
        assert not window.winfo_exists()


@pytest.mark.parametrize("token", [False, True], ids=["carte", "jeton"])
@pytest.mark.parametrize("dark", [False, True], ids=["clair", "sombre"])
def test_popup_measures_both_faces_before_opening_grid_and_resizes(
    tmp_path: Path,
    token: bool,
    dark: bool,
) -> None:
    """Ouvrir directement la fenêtre doit suffire à mesurer les éditions en cache."""
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path, token=token) as app:
        if app.dark_mode != dark:
            app.theme_button.invoke()
        button = cast(ttk.Button, deck.item["copy_choice_button"])
        assert button.winfo_viewable()
        state = deck.open_dialog(app)
        assert state["single"] is True
        (row,) = popup_rows(state)
        wait_for(
            app.root,
            lambda: set(cast(dict[int, float], deck.item["candidate_dpis"])) == {0, 1},
        )
        wait_for(app.root, lambda: row.get("photo") is not None)
        width, height = photo_size(row["photo"])
        assert height > 400 and abs(width / height - 5 / 7) < 0.01
        window = cast(tk.Toplevel, state["window"])
        window.geometry("700x450")
        wait_for(app.root, lambda: photo_size(row["photo"])[1] < height - 100)
        assert deck.item["candidate_dpi_errors"] == {2}

        picker = cast(EditionPicker, row["choice"])
        picker.event_generate("<ButtonPress-1>")
        assert [r.dpi for r in picker.entries] == [
            "300 dpi",
            "200 dpi",
            "DPI indisponibles",
        ]
        assert picker.canvas.coords("dpi0")[1] > picker.canvas.coords("title0")[1]
        assert picker.title_font.cget("size") - picker.dpi_font.cget("size") == 2
        assert picker.title_font.cget("weight") == "bold"
        fill = cast(
            Callable[[str, str], str], dynamic_attribute(picker.canvas, "itemcget")
        )
        assert fill("bg0", "fill") == ("#4A3826" if dark else "#F6E9D2")
        assert picker.canvas.cget("background") == app.ui_colors["surface"]
        assert fill("title0", "fill") == app.ui_colors["text"]
        app.root.update()
        picker.canvas.event_generate("<Down>")
        picker.canvas.event_generate("<Return>")
        wait_for(app.root, lambda: row["selected_id"] == "two")
        grab = cast(Callable[[], tk.Misc], dynamic_attribute(window, "grab_current"))
        assert grab() is window
        finish_dialog(state, "Annuler")
        assert deck.item["selected"] is deck.cards[0]
        state = deck.open_dialog(app)
        reopened = cast(EditionPicker, popup_rows(state)[0]["choice"])
        with patch.object(dynamic_attribute(app, "preview_jobs"), "put") as worker:
            reopened.focus_force()
            app.root.update()
            reopened.event_generate("<F4>")
            assert reopened.entries[1].dpi == "200 dpi"
            worker.assert_not_called()
            reopened.dismiss()
        finish_dialog(state, "Annuler")


@pytest.mark.parametrize("token", [False, True], ids=["carte", "jeton"])
def test_zoom_tracks_hover_toggle_and_applied_copy(tmp_path: Path, token: bool) -> None:
    """Le zoom suit le survol et applique le choix à l’exemplaire concerné."""
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path, token=token) as app:
        state = deck.open_dialog(app)
        assert state["single"] is False
        a, b = popup_rows(state)
        wait_for(app.root, lambda: all(r.get("photo") for r in (a, b)))
        label = cast(ttk.Label, b["preview"])
        label.event_generate("<Enter>")

        def zoom_matches_thumbnail() -> bool:
            # Un redimensionnement peut remplacer la miniature : le zoom suit alors.
            return "zoom_photo" in state and photo_size(state["zoom_photo"])[0] == (
                photo_size(b["photo"])[0] * 3
            )

        wait_for(app.root, zoom_matches_thumbnail)
        width, height = photo_size(b["photo"])
        zoom_width, zoom_height = photo_size(state["zoom_photo"])
        # Le respect des proportions de la source peut arrondir la hauteur d’un pixel.
        assert zoom_width == width * 3
        assert abs(zoom_height - height * 3) <= 1
        label.event_generate("<Leave>")
        assert "zoom_window" not in state

        window = cast(tk.Toplevel, state["window"])
        outer = window.winfo_children()[0]
        toggle = next(
            w for w in outer.winfo_children() if isinstance(w, ttk.Checkbutton)
        )
        label.event_generate("<Enter>")
        assert toggle.cget("text") == "Agrandir au survol (×3)"
        toggle.invoke()
        assert "hover_index" not in state
        assert not app.hover_zoom_enabled.get()
        label.event_generate("<Enter>")
        assert "hover_index" not in state

        picker = cast(EditionPicker, b["choice"])
        picker.current(1)
        picker.event_generate("<<ComboboxSelected>>")
        finish_dialog(state, "Appliquer")
        assert deck.item["copy_printing_ids"] == ["front", "two"]
        second = deck.open_dialog(app)
        assert not app.hover_zoom_enabled.get()
        assert popup_rows(second)[1]["selected_id"] == "two"
        finish_dialog(second, "Annuler")


@pytest.mark.parametrize("quantity", [1, 2])
def test_arrows_browse_only_the_current_copy_and_follow_the_picker(
    tmp_path: Path,
    quantity: int,
) -> None:
    deck = LocalDeck(tmp_path, quantity)
    deck.cards.pop()  # Deux éditions munies d’un aperçu local.
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        rows = popup_rows(state)
        row = rows[-1]
        previous = cast(ttk.Button, row["previous_edition"])
        following = cast(ttk.Button, row["next_edition"])
        picker = cast(EditionPicker, row["choice"])
        wait_for(app.root, lambda: row.get("photo") is not None)
        assert previous.winfo_viewable() and following.winfo_viewable()
        assert previous.instate(["disabled"])
        assert following.instate(["!disabled"])

        following.invoke()
        assert picker.current() == 1
        assert row["selected_id"] == "two"
        assert following.instate(["disabled"])
        assert previous.instate(["!disabled"])
        wait_for(app.root, lambda: row.get("photo") is not None)
        assert deck.item["selected"] is deck.cards[0]
        if quantity == 2:
            assert rows[0]["selected_id"] == "front"

        picker.current(0)
        picker.event_generate("<<ComboboxSelected>>")
        assert previous.instate(["disabled"])
        assert following.instate(["!disabled"])
        following.invoke()
        previous.invoke()
        assert row["selected_id"] == "front"
        following.invoke()

        finish_dialog(state, "Appliquer")
        assert deck.item["copy_printing_ids"] == ["front"] * (quantity - 1) + ["two"]


def test_scrolled_token_menu_keeps_position_as_measurements_arrive(tmp_path: Path):
    """Une liste ouverte conserve son défilement et son choix durant les mesures."""
    deck = LocalDeck(tmp_path, 2)
    # Réutiliser l'image locale de la première édition pour quinze autres éditions.
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(15))
    with (
        deck.visible(tmp_path, token=True) as app,
        patch.object(app, "_queue_next_candidate_dpi"),
    ):
        state = deck.open_dialog(app)
        picker = cast(EditionPicker, popup_rows(state)[1]["choice"])
        app.root.update_idletasks()
        picker.event_generate("<ButtonPress-1>")
        app.root.update()
        picker.canvas.event_generate("<MouseWheel>", delta=-480)
        scroll_position = cast(
            Callable[[], tuple[float, float]], dynamic_attribute(picker.canvas, "yview")
        )
        scrolled = scroll_position()[0]
        assert scrolled > 0
        # Injecter un résultat après le scroll, indépendamment de la vitesse du disque.
        assert picker.entries[-1].dpi == "Mesure en cours…"
        events = cast(queue.Queue[tuple[str, object]], dynamic_attribute(app, "events"))
        events.put(
            (
                "candidate_dpi",
                (
                    "token",
                    deck.item["grid_index"],
                    deck.item["dpi_scan_token"],
                    len(deck.cards) - 1,
                    0,
                    300.0,
                ),
            )
        )
        wait_for(app.root, lambda: picker.entries[-1].dpi == "300 dpi")
        assert scroll_position()[0] == scrolled
        assert picker.current() == 0
        # Les lignes sorties de la fenêtre sont libérées pendant le défilement.
        visible_row = int(picker.canvas.canvasy(0) // picker.row_height)
        assert (
            picker.canvas.coords(f"dpi{visible_row}")[0]
            > picker.canvas.coords(f"title{visible_row}")[0]
        )
        picker.canvas.event_generate("<Escape>")
        assert picker.menu is None
        finish_dialog(state, "Annuler")


def test_popup_geometry_uses_the_fields_monitor_and_available_height() -> None:
    """Les coordonnées négatives sont absolues et la liste remonte en bas d’écran."""
    assert (
        popup_geometry((2880, 300, 520, 28), (2560, 0, 4480, 1040), 500, 300)
        == "520x300+2880+328"
    )
    assert (
        popup_geometry((-364, 833, 200, 28), (-1920, -200, 0, 880), 520, 300)
        == "520x300+-520+533"
    )


def test_edition_menu_stays_above_owner_until_mouse_selection(tmp_path: Path) -> None:
    """Une liste visible reçoit un clic complet et rend le grab à son propriétaire."""
    deck = LocalDeck(tmp_path, 2)
    deck.cards.extend(dict(deck.cards[0], id=f"copy-{i}") for i in range(497))
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        row = popup_rows(state)[0]
        dialog_picker = cast(EditionPicker, row["choice"])
        owner = cast(tk.Toplevel, state["window"])

        def select_with_mouse(picker: EditionPicker) -> None:
            app.root.update()
            picker.event_generate("<ButtonPress-1>", x=12, y=8)
            picker.event_generate("<ButtonRelease-1>", x=12, y=8)
            app.root.update()
            menu = picker.menu
            assert menu is not None and menu.winfo_viewable()
            assert (
                str(
                    app.root.tk.call(
                        "wm",
                        "stackorder",
                        str(menu),
                        "isabove",
                        str(picker.winfo_toplevel()),
                    )
                )
                == "1"
            )
            # Une seule page de huit lignes est rendue, même avec 500 éditions.
            assert picker.canvas.coords("title1")
            assert not picker.canvas.coords("title499")
            y = picker.row_height + 10
            picker.canvas.event_generate("<ButtonPress-1>", x=10, y=y)
            picker.canvas.event_generate("<ButtonRelease-1>", x=10, y=y)
            assert picker.menu is None
            assert picker.current() == 1

        select_with_mouse(dialog_picker)
        assert row["selected_id"] == "two"
        grab = cast(
            Callable[[], tk.Misc | None], dynamic_attribute(app.root, "grab_current")
        )
        assert grab() is owner
        finish_dialog(state, "Appliquer")
        assert grab() is None
        assert deck.item["selected"] is deck.cards[1]


def test_edition_menu_releases_input_if_opening_fails(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        owner = cast(tk.Toplevel, state["window"])
        picker = cast(EditionPicker, popup_rows(state)[0]["choice"])
        app.root.update()
        with (
            patch.object(picker, "on_open", side_effect=tk.TclError("Test")),
            pytest.raises(tk.TclError, match="Test"),
        ):
            picker.post()
        assert picker.menu is None
        grab = cast(
            Callable[[], tk.Misc | None], dynamic_attribute(app.root, "grab_current")
        )
        assert grab() is owner
        assert app.open_variant_choice is None
        assert picker.post() == "break"
        picker.dismiss()
        finish_dialog(state, "Annuler")


def open_picker(app: gui.DeckPrintApp, deck: LocalDeck) -> EditionPicker:
    """Ouvrir la liste dans la fenêtre de choix de l’édition."""
    picker = cast(EditionPicker, popup_rows(deck.open_dialog(app))[0]["choice"])
    app.root.update()
    picker.event_generate("<ButtonPress-1>")
    app.root.update()
    assert picker.menu is not None and picker.menu.winfo_viewable()
    # Avec la capture du menu, Tk sous Windows attend l'entrée du pointeur
    # dans le canvas avant de lui transmettre le premier mouvement simulé.
    picker.canvas.event_generate("<Enter>", x=10, y=8)
    return picker


def close_dialog(app: gui.DeckPrintApp) -> None:
    """Refermer la fenêtre par exemplaire éventuellement ouverte par le test."""
    state = dynamic_attribute(app, "copy_popup_state")
    if state is not None:
        finish_dialog(cast(dict[str, object], state), "Annuler")


def test_hover_preview_sits_beside_the_list_inside_the_screen() -> None:
    """L’aperçu se place à droite, sinon à gauche, sinon reste dans l’écran."""
    screen = (0, 0, 1920, 1040)
    assert hover_preview_position((100, 200, 400, 300), (252, 352), screen) == (
        508,
        200,
    )
    assert hover_preview_position((1500, 900, 400, 300), (252, 352), screen) == (
        1240,
        688,
    )
    assert hover_preview_position((10, 0, 300, 300), (252, 352), (0, 0, 560, 1040)) == (
        308,
        0,
    )
    # Un écran secondaire à gauche a des coordonnées négatives.
    assert hover_preview_position(
        (-1500, 100, 400, 300), (252, 352), (-1920, 0, 0, 1040)
    ) == (-1092, 100)


def test_open_edition_list_lets_the_cards_show_through(tmp_path: Path) -> None:
    """La liste ouverte est translucide pour laisser voir les cartes derrière."""
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        picker = open_picker(app, deck)
        menu = cast(tk.Toplevel, picker.menu)
        attribute = cast(Callable[[str], float], dynamic_attribute(menu, "attributes"))
        assert 0 < MENU_OPACITY < 1
        assert attribute("-alpha") == pytest.approx(MENU_OPACITY)
        picker.canvas.event_generate("<Escape>")
        assert picker.menu is None
        close_dialog(app)


def test_hovering_an_edition_previews_that_printing(tmp_path: Path) -> None:
    """Le survol d’une édition affiche sa carte à côté de la liste, sans la masquer."""
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        picker = open_picker(app, deck)
        menu = cast(tk.Toplevel, picker.menu)
        canvas = picker.canvas
        row_height = picker.row_height

        # Passer vite sur une ligne annule sa demande d’aperçu.
        canvas.event_generate("<Motion>", x=10, y=row_height + 10)
        skipped = app.edition_hover_request
        assert skipped is not None and picker.hovered == 1
        canvas.event_generate("<Motion>", x=10, y=10)
        assert skipped[0].is_set() and picker.hovered == 0

        def previewed() -> object:
            return dynamic_attribute(picker, "_preview_image")

        wait_for(app.root, lambda: previewed() is not None)
        assert photo_size(previewed()) == (250, 350)
        assert (
            ("https://images.invalid/front.png",),
            picker.preview_bounds,
        ) in app.edition_hover_thumbnails
        preview = cast(tk.Toplevel, picker.preview)
        label = cast(tk.Label, preview.nametowidget("frame.image"))
        app.root.update()
        assert preview.winfo_viewable()
        menu_left = menu.winfo_rootx()
        menu_right = menu_left + menu.winfo_width()
        left = preview.winfo_rootx()
        assert left + preview.winfo_width() <= menu_left or left >= menu_right

        # Une édition sans visuel exploitable le signale, et sa ligne est marquée.
        canvas.event_generate("<Motion>", x=10, y=2 * row_height + 10)
        assert label.cget("text") == "Aucun visuel disponible"
        assert not label.cget("image") and previewed() is None
        item_option = cast(
            Callable[[str, str], str], dynamic_attribute(canvas, "itemcget")
        )
        assert item_option("bg2", "fill") == app.ui_colors["tab_hover"]

        # Revenir sur une édition déjà vue réutilise immédiatement son aperçu.
        canvas.event_generate("<Motion>", x=10, y=10)
        assert label.cget("image") and app.edition_hover_request is None

        canvas.event_generate("<Leave>", x=-5, y=-5)
        app.root.update()
        assert picker.hovered is None and not preview.winfo_ismapped()

        canvas.event_generate("<Enter>", x=10, y=10)
        canvas.event_generate("<Motion>", x=10, y=10)
        canvas.event_generate("<Escape>")
        assert picker.menu is None and picker.preview is None
        assert not preview.winfo_exists() and app.edition_hover_request is None
        close_dialog(app)


def test_scrolling_under_a_still_pointer_previews_the_new_row(tmp_path: Path) -> None:
    """La molette fait défiler les lignes sous le curseur et suit la ligne survolée."""
    deck = LocalDeck(tmp_path, 1)
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(15))
    with deck.visible(tmp_path) as app:
        picker = open_picker(app, deck)
        canvas = picker.canvas
        canvas.event_generate("<Motion>", x=10, y=10)
        assert picker.hovered == 0
        canvas.event_generate(
            "<MouseWheel>",
            delta=-120,
            rootx=canvas.winfo_rootx() + 10,
            rooty=canvas.winfo_rooty() + 10,
        )
        assert picker.hovered == 1
        assert picker.entries[1].printing_id == "two"
        canvas.event_generate("<Escape>")
        assert picker.menu is None


def test_filtered_menu_and_preparation_arrows_use_original_indices(
    tmp_path: Path,
) -> None:
    deck = LocalDeck(tmp_path, 2)
    deck.cards[1].update(full_art=True, finishes=["foil"])
    with deck.visible(tmp_path) as app:
        app.edition_filters[0].set(True)
        app.edition_filters[1].set(True)
        deck.item["candidate_dpis"] = {0: 300, 1: 200}
        picker = open_picker(app, deck)
        assert [entry.printing_id for entry in picker.entries] == ["two"]
        # La première ligne visible correspond ici à la deuxième impression du deck.
        picker.canvas.event_generate("<Motion>", x=10, y=8)
        wait_for(
            app.root,
            lambda: any(
                uris == TWO_FACE_URIS for uris, _bounds in app.edition_hover_thumbnails
            ),
        )
        picker.dismiss()
        tile = cast(ttk.Frame, deck.item["tile"])
        step = cast(
            Callable[[ttk.Frame, int], None],
            dynamic_attribute(app, "_step_tile_edition"),
        )
        step(tile, 1)
        assert deck.item["selected"] is deck.cards[1]
        tile_selection = cast(EditionPicker, deck.item["choice_widget"])
        app.edition_filters[0].set(False)
        app.edition_filters[1].set(False)
        app.edition_filters[2].set(True)
        assert tile_selection.neighbor(-1) == 0
        assert tile_selection.neighbor(1) is None


@pytest.mark.parametrize("quantity", [1, 2])
def test_popup_filter_union_and_inclusive_dpi(tmp_path: Path, quantity: int) -> None:
    deck = LocalDeck(tmp_path, quantity)
    deck.cards[0]["full_art"] = True
    deck.cards[2]["finishes"] = ["foil"]
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        outer = window.winfo_children()[0]
        controls = {
            button.cget("text"): button
            for frame in outer.winfo_children()
            for button in frame.winfo_children()
            if isinstance(button, ttk.Checkbutton)
        }
        picker = cast(EditionPicker, popup_rows(state)[0]["choice"])
        deck.item["candidate_dpis"] = {0: 199, 1: 200}
        for label, expected in (
            ("Foil", ["broken"]),
            ("Full art", ["front", "broken"]),
            ("200 DPI ou plus", ["front", "two", "broken"]),
            ("Foil", ["front", "two"]),
            ("Full art", ["two"]),
            ("200 DPI ou plus", ["front", "two", "broken"]),
        ):
            controls[label].invoke()
            assert [row.printing_id for row in picker.filtered_rows()] == expected


@pytest.mark.parametrize("quantity", [1, 2])
def test_language_choices_filter_grid_arrows_and_dialog(
    tmp_path: Path, quantity: int,
) -> None:
    deck = LocalDeck(tmp_path, quantity)
    with deck.visible(tmp_path) as app:
        grid_picker = cast(EditionPicker, deck.item["choice_widget"])
        state = deck.open_dialog(app)
        popup_picker = cast(EditionPicker, popup_rows(state)[0]["choice"])
        outer = cast(tk.Toplevel, state["window"]).winfo_children()[0]
        controls = {
            button.cget("text"): button
            for frame in outer.winfo_children()
            for button in frame.winfo_children()
            if isinstance(button, ttk.Checkbutton)
        }
        for label, expected in (
            ("EN", ["front"]),
            ("FR", ["front", "two", "broken"]),
            ("EN", ["two", "broken"]),
            ("FR", ["front", "two", "broken"]),
        ):
            controls[label].invoke()
            for picker in (grid_picker, popup_picker):
                visible = [entry.printing_id for entry in picker.filtered_rows()]
                assert visible == expected
                assert picker.current() == 0
        assert deck.item["selected"] is deck.cards[0]
        assert app.language_fr.get() and app.language_en.get()


def test_multi_resize_stable_preview_and_replacing_detail(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        first, second = popup_rows(state)
        wait_for(app.root, lambda: all(row.get("photo") for row in (first, second)))
        window = cast(tk.Toplevel, state["window"])
        window.geometry("1100x850")
        wait_for(app.root, lambda: photo_size(second["photo"])[0] > 115)
        label = cast(ttk.Label, second["preview"])
        height = label.winfo_height()
        previous = cast(ttk.Button, second["next_edition"])
        previous.invoke()
        assert second["photo"] is not None
        assert label.winfo_height() == height
        label.event_generate("<Button-1>")
        wait_for(app.root, lambda: state.get("detail_photo") is not None)
        assert state["detail_index"] == 1
        panel = cast(tk.Canvas, state["detail_canvas"])
        old_photo = state["detail_photo"]
        cast(ttk.Label, first["preview"]).event_generate("<Button-1>")
        wait_for(
            app.root,
            lambda: (
                state.get("detail_photo") is not None
                and state["detail_photo"] is not old_photo
            ),
        )
        assert state["detail_canvas"] is panel
        assert state["detail_index"] == 0
        width, height = photo_size(state["detail_photo"])
        assert photo_size(first["photo"])[0] < width <= panel.winfo_width()
        assert height <= panel.winfo_height()
        assert abs(width / height - 5 / 7) < 0.01
        assert panel.master.winfo_children() == [panel]

        window.geometry("760x480")
        wait_for(
            app.root,
            lambda: (
                state.get("detail_photo") is not None
                and photo_size(state["detail_photo"])[1] < height
                and photo_size(state["detail_photo"])[0] <= panel.winfo_width() - 16
                and photo_size(state["detail_photo"])[1] <= panel.winfo_height() - 16
            ),
        )


@pytest.mark.parametrize("quantity", [1, 2])
def test_extension_and_random_selection_survive_dialog_resize(
    tmp_path: Path, quantity: int
) -> None:
    deck = LocalDeck(tmp_path, quantity)
    deck.cards[0].update(set="tarkir", set_name="Tarkir", lang="fr")
    deck.cards[1].update(set="tarkir", set_name="Tarkir", lang="en")
    deck.cards[2].update(set="tarkir", set_name="Tarkir", lang="fr")
    with deck.visible(tmp_path) as app:
        expected = (
            "Toutes les extensions",
            "Tarkir (TARKIR) · EN",
            "Tarkir (TARKIR) · FR",
        )
        deck_picker = app.extension_picker
        assert tuple(deck_picker.cget("values")) == expected
        deck_picker.current(1)
        deck_picker.event_generate("<<ComboboxSelected>>")
        assert deck.item["selected"] is deck.cards[1]

        state = deck.open_dialog(app)
        popup = cast(tk.Toplevel, state["window"])
        extension = cast(ttk.Combobox, state["extension"])
        assert extension.current() == 1
        randomize = cast(
            Callable[[], None], dynamic_attribute(app, "_randomize_copy_editions")
        )
        randomize()
        assert [row["selected_id"] for row in popup_rows(state)] == ["two"] * quantity
        popup.geometry("790x540")
        popup.update()
        finish_dialog(state, "Annuler")

        reopened = deck.open_dialog(app)
        popup = cast(tk.Toplevel, reopened["window"])
        popup.update()
        assert (popup.winfo_width(), popup.winfo_height()) == (790, 540)
        finish_dialog(reopened, "Annuler")


def test_deck_extension_preserves_matching_copy_choices(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 3)
    deck.cards[0].update(set="tarkir", lang="fr")
    deck.cards[1].update(set="tarkir", lang="en")
    deck.cards[2].update(set="tarkir", lang="fr")
    deck.item["copy_printing_ids"] = ["front", "broken", "two"]
    with deck.visible(tmp_path) as app:
        picker = app.extension_picker
        picker.set("TARKIR (TARKIR) · FR")
        picker.event_generate("<<ComboboxSelected>>")
        assert deck.item["copy_printing_ids"] == ["front", "broken", "front"]


def test_two_faces_render_side_by_side_with_a_transparent_gap(tmp_path: Path) -> None:
    """Les deux faces sont mises à la même hauteur, côte à côte, dans la boîte."""
    front, back = tmp_path / "front.png", tmp_path / "back.png"
    Image.new("RGB", (500, 700), "red").save(front)
    Image.new("RGB", (1000, 1400), "blue").save(back)
    bounds = gui.faces_bounds((100, 140), 2)

    with Image.open(
        io.BytesIO(gui.render_copy_popup_thumbnail((front, back), bounds))
    ) as sheet:
        width, height = sheet.size
        assert bounds == (204, 140) and height == 140 and 200 <= width <= 204
        rgba = sheet.convert("RGBA")

        def pixel(x: int) -> tuple[int, int, int, int]:
            return cast(tuple[int, int, int, int], rgba.getpixel((x, 70)))

        assert pixel(10)[:3] == (255, 0, 0)
        assert pixel(width - 10)[:3] == (0, 0, 255)
        assert pixel(width // 2)[3] == 0


def test_choose_edition_window_shows_both_faces(tmp_path: Path) -> None:
    """La fenêtre de choix d’édition montre les deux faces d’une carte recto verso."""
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        (row,) = popup_rows(state)
        wait_for(app.root, lambda: row.get("photo") is not None)
        width, height = photo_size(row["photo"])
        assert width < height  # Une seule face pour l’édition « front ».

        picker = cast(EditionPicker, row["choice"])
        picker.current(1)
        picker.event_generate("<<ComboboxSelected>>")
        wait_for(
            app.root,
            lambda: (
                row.get("selected_id") == "two"
                and row.get("photo") is not None
                and photo_size(row["photo"])[0] > photo_size(row["photo"])[1]
            ),
        )
        width, height = photo_size(row["photo"])
        assert abs(width / height - 2 * 5 / 7 - gui.FACE_GAP_RATIO) < 0.02
        finish_dialog(state, "Annuler")


def test_hovering_a_double_faced_edition_previews_both_faces(tmp_path: Path) -> None:
    """Au survol de la liste, une édition recto verso s’affiche en entier."""
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        picker = open_picker(app, deck)
        assert picker.entries[1].printing_id == "two"
        picker.canvas.event_generate("<Motion>", x=10, y=picker.row_height + 10)

        def previewed() -> object:
            return dynamic_attribute(picker, "_preview_image")

        wait_for(app.root, lambda: previewed() is not None)
        bounds = gui.faces_bounds(picker.preview_bounds, 2)
        assert (TWO_FACE_URIS, bounds) in app.edition_hover_thumbnails
        width, height = photo_size(previewed())
        assert height == bounds[1] and width > 2 * picker.preview_bounds[0] - 10
        frame = cast(tk.Toplevel, picker.preview).nametowidget("frame")
        assert int(frame.cget("width")) == bounds[0]
        picker.canvas.event_generate("<Escape>")
