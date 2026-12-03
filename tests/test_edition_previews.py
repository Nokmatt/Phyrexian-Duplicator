"""Interaction tests with real Tk widgets and deterministic local card images."""

from __future__ import annotations

import hashlib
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
from edition_picker import EditionPicker, popup_geometry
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


@pytest.mark.parametrize("token", [False, True], ids=["carte", "jeton"])
@pytest.mark.parametrize("dark", [False, True], ids=["clair", "sombre"])
def test_popup_measures_both_faces_before_opening_grid_and_resizes(
    tmp_path: Path, token: bool, dark: bool,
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
        assert fill("bg0", "fill") == ("#483B27" if dark else "#fff2cc")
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
        grid = cast(EditionPicker, deck.item["choice_widget"])
        with patch.object(dynamic_attribute(app, "preview_jobs"), "put") as worker:
            grid.focus_force()
            app.root.update()
            grid.event_generate("<F4>")
            assert grid.entries[1].dpi == "200 dpi"
            worker.assert_not_called()
            grid.dismiss()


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
        wait_for(app.root, lambda: "zoom_photo" in state)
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
    tmp_path: Path, quantity: int,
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
        grid = cast(EditionPicker, deck.item["choice_widget"])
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
        finish_dialog(state, "Annuler")

        select_with_mouse(grid)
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
