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
from edition_gallery import EditionGallery
from edition_picker import (
    MENU_OPACITY,
    EditionPicker,
    hover_preview_position,
    popup_geometry,
)
from src.app.core.edition_gallery import stack_faces
from tests.support import click_card_image, dynamic_attribute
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
            image = Image.new("RGB", size, "green")
            image.putpixel((0, 0), (1, 2, 3))
            image.save(folder / f"{digest}.img", "PNG")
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
            patch.object(gui, "PREVIEW_DIR", folder),
            _hidden_app() as app,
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
            wait_for(app.root, lambda: "image_widgets" in self.item)
            yield app

    def open_dialog(self, app: gui.DeckPrintApp) -> dict[str, object]:
        click_card_image(self.item)
        return cast(dict[str, object], dynamic_attribute(app, "copy_popup_state"))


def finish_dialog(state: dict[str, object], label: str) -> None:
    """Cliquer le bouton qui porte ce libellé, où qu’il soit dans la fenêtre."""
    pending: list[tk.Misc] = [cast(tk.Toplevel, state["window"])]
    while pending:
        widget = pending.pop()
        if isinstance(widget, ttk.Button) and widget.cget("text") == label:
            widget.invoke()
            return
        pending.extend(widget.winfo_children())
    raise AssertionError(f"Bouton absent : {label}")


def close_dialog(state: dict[str, object]) -> None:
    """Fermer la fenêtre des éditions : ses choix sont déjà appliqués."""
    window = cast(tk.Toplevel, state["window"])
    window.tk.call(window.protocol("WM_DELETE_WINDOW"))


def choose_edition(app: gui.DeckPrintApp, copy_index: int, index: int) -> None:
    """Choisir l’impression ``index`` d’un exemplaire, comme un clic dans la liste."""
    select = cast(
        Callable[[int, int], None], dynamic_attribute(app, "_select_copy_edition")
    )
    select(copy_index, index)


def popup_rows(state: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], state["rows"])


def shown(label: ttk.Label) -> str:
    """Nom de l’image affichée par un libellé ttk."""
    value: object = label.cget("image")
    if isinstance(value, tuple):
        names = cast(tuple[object, ...], value)
        return str(names[0]) if names else ""
    return str(value)


def photo_size(value: object) -> tuple[int, int]:
    photo = cast(ImageTk.PhotoImage, value)
    return photo.width(), photo.height()


@pytest.mark.parametrize("quantity", [1, 2])
def test_face_control_follows_physical_sides(tmp_path: Path, quantity: int) -> None:
    """A saved split card has two panel URLs but only one printable image."""
    deck = LocalDeck(tmp_path, quantity)
    deck.cards[0].update(
        compositeCard={"compositeType": "Split"},
        card_faces=deck.cards[1]["card_faces"],
    )
    deck.item["face_mode"] = "face2"
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        selector = cast(ttk.Combobox, state["face_choice"])
        app.root.update()
        assert deck.item["face_mode"] == "both"
        assert not selector.winfo_ismapped()
        choose_edition(app, 0, 1)
        wait_for(app.root, lambda: bool(selector.winfo_ismapped()))
        choose_edition(app, 0, 0)
        wait_for(app.root, lambda: not selector.winfo_ismapped())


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
        # Agrandie (environ 80 % de la fenêtre principale), centrée dans cet écran.
        size, x, y = str(geometry.call_args.args[1]).replace("+-", "+ -").split("+")
        width, height = map(int, size.split("x"))
        assert (width, height) >= gui.DIALOG_MIN_SIZE
        assert width <= 1200 - 24 and height <= 860 - 40
        assert int(x) - (-1400) == (1200 - width) // 2
        assert int(y) - 60 == (860 - height) // 2


def test_single_copy_footer_survives_minimum_size(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        window = cast(tk.Toplevel, state["window"])
        row = popup_rows(state)[0]
        wait_for(app.root, lambda: row.get("photo") is not None)
        # La carte et la liste côte à côte demandent plus que l’ancien 640 × 420.
        assert window.minsize() == gui.DIALOG_MIN_SIZE
        window.geometry("640x420")
        window.update()
        assert (window.winfo_width(), window.winfo_height()) == gui.DIALOG_MIN_SIZE
        pending: list[tk.Misc] = [cast(ttk.Frame, state["footer"])]
        buttons: list[ttk.Button] = []
        while pending:
            widget = pending.pop()
            if isinstance(widget, ttk.Button):
                buttons.append(widget)
            pending.extend(widget.winfo_children())
        # Each choice is kept at once: no « Appliquer » or « Annuler ».
        assert {button.cget("text") for button in buttons} == {
            "Carte suivante", "Carte précédente", "Passer à l’impression",
            "Retirer de l’impression…",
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
        image = cast(list[ttk.Label], deck.item["image_widgets"])[0]
        assert image.winfo_viewable() and str(image.cget("cursor")) == "hand2"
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
        window.geometry("800x540")
        wait_for(app.root, lambda: photo_size(row["photo"])[1] < height - 100)
        assert deck.item["candidate_dpi_errors"] == {2}

        # Les pastilles de la liste reprennent les états et couleurs des tuiles.
        gallery = cast(EditionGallery, state["gallery"])
        wait_for(app.root, lambda: gallery.entries[1].capsule.text != "… DPI")
        assert [entry.capsule.text for entry in gallery.entries][::2] == [
            "300 DPI",
            "DPI ?",
        ]
        assert gallery.entries[0].capsule.fill == "accent_soft"
        assert gallery.canvas.cget("background") == app.ui_colors["surface"]
        gallery.canvas.focus_force()
        app.root.update()
        gallery.canvas.event_generate("<Right>")
        wait_for(app.root, lambda: row["selected_id"] == "two")
        grab = cast(Callable[[], tk.Misc], dynamic_attribute(window, "grab_current"))
        assert grab() is window
        close_dialog(state)
        # The key press chose « two »: it is kept.
        assert cast(dict[str, object], deck.item["selected"])["id"] == "two"
        with patch.object(dynamic_attribute(app, "preview_jobs"), "put") as worker:
            state = deck.open_dialog(app)
            app.root.update()
            reopened = cast(EditionGallery, state["gallery"])
            assert reopened.entries[0].capsule.text == "300 DPI"
            # Les résolutions déjà mesurées ne relancent aucune mesure.
            assert not [
                call for call in worker.call_args_list
                if call.args[0][0] == "candidate_dpi"
            ]
        close_dialog(state)


@pytest.mark.parametrize("token", [False, True], ids=["carte", "jeton"])
def test_hover_previews_in_the_card_pane_and_choice_goes_to_the_copy(
    tmp_path: Path, token: bool
) -> None:
    """Le survol d’une édition l’affiche en grand ; le choix va à l’exemplaire actif.

    Remplace le zoom ×3 au survol : la grande image le rend inutile ici.
    """
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path, token=token) as app:
        state = deck.open_dialog(app)
        assert state["single"] is False
        a, b = popup_rows(state)
        wait_for(app.root, lambda: a.get("photo") is not None)
        image = cast(ttk.Label, state["image"])
        assert shown(image) == str(a["photo"])
        hover = cast(
            Callable[[int | None], None], dynamic_attribute(app, "_hover_copy_edition")
        )
        hover(1)
        wait_for(app.root, lambda: state.get("hover_photo") is not None)
        assert shown(image) == str(state["hover_photo"])
        assert a["selected_id"] == "front"
        hover(None)
        assert shown(image) == str(a["photo"])
        window = cast(tk.Toplevel, state["window"])
        texts: list[str] = []
        pending: list[tk.Misc] = [window]
        while pending:
            widget = pending.pop()
            if isinstance(widget, ttk.Checkbutton):
                texts.append(str(widget.cget("text")))
            pending.extend(widget.winfo_children())
        assert "Agrandir au survol (×3)" not in texts

        activate = cast(Callable[[int], None], dynamic_attribute(app, "_activate_copy"))
        activate(1)
        assert state["active_copy"] == 1
        gallery = cast(EditionGallery, state["gallery"])
        gallery.choose(1)
        assert [a["selected_id"], b["selected_id"]] == ["front", "two"]
        wait_for(app.root, lambda: b.get("photo") is not None)
        assert shown(image) == str(b["photo"])
        close_dialog(state)
        assert deck.item["copy_printing_ids"] == ["front", "two"]
        second = deck.open_dialog(app)
        assert popup_rows(second)[1]["selected_id"] == "two"
        close_dialog(second)


@pytest.mark.parametrize("quantity", [1, 2])
def test_large_card_shows_its_edition_resolution_and_image_size(
    tmp_path: Path,
    quantity: int,
) -> None:
    """Sous la grande carte : extension, DPI et taille de l’image, sans flèches."""
    deck = LocalDeck(tmp_path, quantity)
    deck.cards.pop()  # Deux éditions munies d’un aperçu local.
    deck.cards[0].update(set="dom", set_name="Dominaria")
    deck.cards[1].update(set="m19", set_name="Core Set 2019")
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        assert "previous_edition" not in state and "next_edition" not in state
        rows = popup_rows(state)
        last = len(rows) - 1
        activate = cast(Callable[[int], None], dynamic_attribute(app, "_activate_copy"))
        activate(last)
        row = rows[last]
        info = cast(ttk.Label, state["edition_info"])
        wait_for(app.root, lambda: row.get("photo") is not None)
        wait_for(app.root, lambda: "px" in str(info.cget("text")))
        assert info.cget("text") == "Dominaria (DOM) · 300 DPI · 750 × 1050 px"
        assert info.winfo_viewable()
        image = cast(ttk.Label, state["image"])
        assert info.winfo_rooty() >= image.winfo_rooty() + image.winfo_height()

        choose_edition(app, last, 1)
        wait_for(app.root, lambda: "1000 × 1400 px" in str(info.cget("text")))
        assert str(info.cget("text")).startswith("Core Set 2019 (M19) · ")
        assert str(info.cget("text")).endswith("1000 × 1400 px + 500 × 700 px")
        if quantity == 2:
            assert rows[0]["selected_id"] == "front"

        close_dialog(state)
        assert deck.item["copy_printing_ids"] == ["front"] * (quantity - 1) + ["two"]


def test_scrolled_edition_list_keeps_position_as_measurements_arrive(tmp_path: Path):
    """La liste défilée conserve sa position et le choix durant les mesures."""
    deck = LocalDeck(tmp_path, 2)
    # Réutiliser l'image locale de la première édition pour quinze autres éditions.
    deck.cards.extend(dict(deck.cards[0], id=f"other-{i}") for i in range(15))
    with (
        deck.visible(tmp_path, token=True) as app,
        patch.object(app, "_queue_next_candidate_dpi"),
    ):
        state = deck.open_dialog(app)
        gallery = cast(EditionGallery, state["gallery"])
        app.root.update()
        gallery.canvas.event_generate("<MouseWheel>", delta=-480)
        app.root.update()
        scroll_position = cast(
            Callable[[], tuple[float, float]],
            dynamic_attribute(gallery.canvas, "yview"),
        )
        scrolled = scroll_position()[0]
        assert scrolled > 0
        # Injecter un résultat après le scroll, indépendamment de la vitesse du disque.
        assert gallery.entries[-1].capsule.text == "… DPI"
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
        wait_for(app.root, lambda: gallery.entries[-1].capsule.text == "300 DPI")
        assert scroll_position()[0] == scrolled
        assert cast(gui.CopyChoice, popup_rows(state)[1]["choice"]).current() == 0
        close_dialog(state)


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
    """Le menu d’une tuile reçoit un clic complet et ne garde pas la saisie."""
    deck = LocalDeck(tmp_path, 2)
    deck.cards.extend(dict(deck.cards[0], id=f"copy-{i}") for i in range(497))
    with deck.visible(tmp_path) as app:
        picker = cast(EditionPicker, deck.item["choice_widget"])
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
        grab = cast(
            Callable[[], tk.Misc | None], dynamic_attribute(app.root, "grab_current")
        )
        assert grab() is None
        wait_for(app.root, lambda: deck.item["selected"] is deck.cards[1])


def test_edition_menu_releases_input_if_opening_fails(tmp_path: Path) -> None:
    deck = LocalDeck(tmp_path, 1)
    with deck.visible(tmp_path) as app:
        picker = cast(EditionPicker, deck.item["choice_widget"])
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
        assert grab() is None
        assert app.open_variant_choice is None
        assert picker.post() == "break"
        picker.dismiss()


def open_picker(app: gui.DeckPrintApp, deck: LocalDeck) -> EditionPicker:
    """Ouvrir la liste d’éditions d’une tuile (la fenêtre a sa propre galerie)."""
    picker = cast(EditionPicker, deck.item["choice_widget"])
    app.root.update()
    picker.event_generate("<ButtonPress-1>")
    app.root.update()
    assert picker.menu is not None and picker.menu.winfo_viewable()
    # Avec la capture du menu, Tk sous Windows attend l'entrée du pointeur
    # dans le canvas avant de lui transmettre le premier mouvement simulé.
    picker.canvas.event_generate("<Enter>", x=10, y=8)
    return picker


def close_open_dialog(app: gui.DeckPrintApp) -> None:
    """Refermer la fenêtre par exemplaire éventuellement ouverte par le test."""
    state = dynamic_attribute(app, "copy_popup_state")
    if state is not None:
        close_dialog(cast(dict[str, object], state))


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
        close_open_dialog(app)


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
        close_open_dialog(app)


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


def checkbuttons(state: dict[str, object]) -> dict[str, ttk.Checkbutton]:
    """Cases à cocher de la fenêtre, par libellé, où qu’elles soient."""
    found: dict[str, ttk.Checkbutton] = {}
    pending: list[tk.Misc] = [cast(tk.Toplevel, state["window"])]
    while pending:
        widget = pending.pop()
        if isinstance(widget, ttk.Checkbutton):
            found[str(widget.cget("text"))] = widget
        pending.extend(widget.winfo_children())
    return found


def gallery_ids(state: dict[str, object], deck: LocalDeck) -> list[str]:
    """Impressions que la liste de la fenêtre affiche, dans l’ordre."""
    gallery = cast(EditionGallery, state["gallery"])
    return [str(deck.cards[entry.candidate]["id"]) for entry in gallery.entries]


@pytest.mark.parametrize("quantity", [1, 2])
def test_popup_filter_union_and_inclusive_dpi(tmp_path: Path, quantity: int) -> None:
    deck = LocalDeck(tmp_path, quantity)
    deck.cards[0]["full_art"] = True
    deck.cards[2]["finishes"] = ["foil"]
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        controls = checkbuttons(state)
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
            assert gallery_ids(state, deck) == expected
            count = cast(ttk.Label, state["count"]).cget("text")
            plural = "1 édition" if len(expected) == 1 else f"{len(expected)} éditions"
            assert count == plural


@pytest.mark.parametrize("quantity", [1, 2])
def test_language_choices_filter_grid_arrows_and_dialog(
    tmp_path: Path, quantity: int,
) -> None:
    deck = LocalDeck(tmp_path, quantity)
    with deck.visible(tmp_path) as app:
        grid_picker = cast(EditionPicker, deck.item["choice_widget"])
        state = deck.open_dialog(app)
        controls = checkbuttons(state)
        for label, expected in (
            ("EN", ["front"]),
            ("FR", ["front", "two", "broken"]),
            ("EN", ["two", "broken"]),
            ("FR", ["front", "two", "broken"]),
        ):
            controls[label].invoke()
            rows = grid_picker.filtered_rows()
            assert [entry.printing_id for entry in rows] == expected
            assert grid_picker.current() == 0
            assert gallery_ids(state, deck) == expected
            assert all(
                cast(gui.CopyChoice, row["choice"]).current() == 0
                for row in popup_rows(state)
            )
        assert deck.item["selected"] is deck.cards[0]
        assert app.language_fr.get() and app.language_en.get()


@pytest.mark.usefixtures("large_screen")
def test_large_image_follows_resize_and_the_copy_being_edited(tmp_path: Path) -> None:
    """La grande carte suit la taille du panneau et l’exemplaire choisi."""
    deck = LocalDeck(tmp_path, 2)
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        first, second = popup_rows(state)
        wait_for(app.root, lambda: first.get("photo") is not None)
        assert second.get("photo") is None  # Seul l’exemplaire affiché est rendu.
        window = cast(tk.Toplevel, state["window"])
        image = cast(ttk.Label, state["image"])
        window.geometry("1400x950")
        wait_for(app.root, lambda: photo_size(first["photo"])[1] > 600)
        width, height = photo_size(first["photo"])
        assert width <= image.winfo_width() and height <= image.winfo_height()
        assert abs(width / height - 5 / 7) < 0.01

        activate = cast(Callable[[int], None], dynamic_attribute(app, "_activate_copy"))
        activate(1)
        choose_edition(app, 1, 1)
        assert [first["selected_id"], second["selected_id"]] == ["front", "two"]
        wait_for(app.root, lambda: second.get("photo") is not None)
        assert shown(image) == str(second["photo"])
        # A narrow card pane can stack the faces even in an enlarged window.
        width, height = photo_size(second["photo"])
        bounds = image.winfo_width() - 8, image.winfo_height() - 8
        assert (width < height) == stack_faces(bounds, 2)

        window.geometry(f"{gui.DIALOG_MIN_SIZE[0]}x{gui.DIALOG_MIN_SIZE[1]}")
        wait_for(
            app.root,
            lambda: (
                second.get("photo") is not None
                and photo_size(second["photo"])[0] <= image.winfo_width()
                and photo_size(second["photo"])[1] <= image.winfo_height()
                and shown(image) == str(second["photo"])
            ),
        )
        close_dialog(state)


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
        assert popup_rows(state)[0]["selected_id"] == "two"
        popup.geometry("790x540")
        popup.update()
        close_dialog(state)

        reopened = deck.open_dialog(app)
        popup = cast(tk.Toplevel, reopened["window"])
        popup.update()
        assert (popup.winfo_width(), popup.winfo_height()) == (790, 540)
        close_dialog(reopened)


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

        choose_edition(app, 0, 1)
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
        close_dialog(state)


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


def test_art_crop_thumbnail_shows_only_the_illustration(tmp_path: Path) -> None:
    card = Image.new("RGB", (488, 680), "white")
    # The illustration frame, a little wider than the crop, is red.
    card.paste((200, 30, 30), (30, 60, 458, 400))
    path = tmp_path / "card.png"
    card.save(path)
    with gui.render_art_crop(path, (56, 41)) as thumbnail:
        assert thumbnail.size == (56, 41)
        colors = cast(list[tuple[int, tuple[int, int, int]]], thumbnail.getcolors())
        assert colors == [(56 * 41, (200, 30, 30))]


def test_edition_dialog_replaces_uniform_cached_card(tmp_path: Path) -> None:
    """La fenêtre affiche le visuel rechargé lorsqu’un ancien cache est bleu."""
    from tests.test_image_cache import FakeImageResponse

    deck = LocalDeck(tmp_path, 1)
    uri = "https://images.invalid/front.png"
    cached = tmp_path / f"{hashlib.sha256(uri.encode()).hexdigest()}.img"
    original = cached.read_bytes()
    Image.new("RGB", (400, 560), "blue").save(cached, format="PNG")
    with deck.visible(tmp_path) as app:
        with patch(
            "requests.Session.get", return_value=FakeImageResponse(original)
        ) as request:
            state = deck.open_dialog(app)
            (row,) = popup_rows(state)
            wait_for(app.root, lambda: row.get("photo") is not None)
            assert cached.read_bytes() == original
            assert request.called
