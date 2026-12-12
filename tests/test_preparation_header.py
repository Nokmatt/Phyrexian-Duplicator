"""En-tête compact de l’onglet « Préparation » : place gagnée sans perte de fonction."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import pytest

import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _install_virtual_items,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)


@contextmanager
def _sized_app(width: int, height: int) -> Generator[gui.DeckPrintApp]:
    """Application affichée à une taille donnée, avec un deck préparé replié."""
    with _hidden_app() as app:
        if (
            app.root.winfo_screenwidth() < width
            or app.root.winfo_screenheight() < height
        ):
            pytest.skip(f"Écran plus petit que {width}×{height}.")
        # The ratios are calibrated for Windows at 100 % (Tk scaling 4/3).
        scaling = float(app.root.tk.call("tk", "scaling"))
        if abs(scaling - 4 / 3) > 0.05:
            pytest.skip(f"Mise à l’échelle Tk {scaling:.2f} : seuils non calibrés.")
        app.root.deiconify()
        app.root.geometry(f"{width}x{height}+0+0")
        _install_virtual_items(app, _virtual_items(24))
        app._set_settings_expanded(False)  # pyright: ignore[reportPrivateUsage]
        for _ in range(4):
            app.root.update()
        yield app


def _header_ratio(app: gui.DeckPrintApp) -> float:
    """Part de la fenêtre au-dessus de la zone des cartes, onglets compris."""
    top = app.preview_canvas.winfo_rooty() - app.root.winfo_rooty()
    return top / app.root.winfo_height()


def test_header_leaves_most_of_a_full_hd_window_to_the_cards() -> None:
    """À 1920×1080, l’en-tête prend au plus un quart de la hauteur (35 % avant)."""
    with _sized_app(1920, 1080) as app:
        assert _header_ratio(app) <= 0.25


def test_cards_start_to_show_at_1280_by_720() -> None:
    """À 1280×720, le canevas montre au moins le haut d’une rangée de cartes."""
    with _sized_app(1280, 720) as app:
        assert _header_ratio(app) <= 0.30
        assert app.preview_canvas.winfo_height() >= 300


def test_minimum_window_keeps_every_control_usable() -> None:
    """À la taille minimale, la barre passe sur deux lignes sans rien couper."""
    with _hidden_app() as app:
        app.root.deiconify()
        width, height = (int(value) for value in app.root.minsize())
        app.root.geometry(f"{width}x{height}+0+0")
        _install_virtual_items(app, _virtual_items(8))
        app._set_settings_expanded(False)  # pyright: ignore[reportPrivateUsage]
        for _ in range(4):
            app.root.update()

        assert app.preview_toolbar_wrapped
        right = app.root.winfo_rootx() + app.root.winfo_width()
        controls = (
            app.add_cards_button,
            app.preview_search_entry,
            app.preview_search_clear,
            app.filters_toggle_button,
            *app.preview_column_segments.winfo_children(),
            *app.preview_layout_segments.winfo_children(),
            app.clear_cache_button,
            app.save_deck_button,
            app.open_deck_button,
            app.settings_toggle_button,
            app.continue_button,
        )
        for widget in controls:
            assert widget.winfo_viewable(), widget
            assert widget.winfo_rootx() + widget.winfo_width() <= right + 2, widget
        assert app.preview_canvas.winfo_height() > 100

        if app.root.winfo_screenwidth() < 1600:
            return  # The screen caps the window: the unwrapped case cannot be shown.
        app.root.geometry("1600x900")
        for _ in range(4):
            app.root.update()
        assert not app.preview_toolbar_wrapped

        app.root.geometry(f"{width}x{height}")
        for _ in range(4):
            app.root.update()
        assert app.preview_toolbar_wrapped


def test_a_longer_folded_summary_wraps_the_toolbar_without_resizing() -> None:
    """Le résumé replié élargit la barre : elle repasse sur deux lignes seule."""
    with _hidden_app() as app:
        app.root.deiconify()
        app.root.geometry("1600x900+0+0")
        _install_virtual_items(app, _virtual_items(4))
        app._set_settings_expanded(False)  # pyright: ignore[reportPrivateUsage]
        for _ in range(4):
            app.root.update()
        if app.preview_toolbar_wrapped:
            pytest.skip("Barre déjà sur deux lignes à cette échelle.")
        toolbar = app.preview_toolbar
        needed = app._preview_toolbar_needed_width()  # pyright: ignore[reportPrivateUsage]
        margin = app.root.winfo_width() - toolbar.winfo_width()
        app.root.geometry(f"{needed + margin + 4}x900")
        for _ in range(4):
            app.root.update()
        assert not app.preview_toolbar_wrapped

        for variable in app.edition_filters:
            variable.set(True)
        app.edition_languages["en"].set(False)
        app._update_filters_badge()  # pyright: ignore[reportPrivateUsage]
        for _ in range(4):
            app.root.update()
        assert app.filters_summary.cget("text")
        assert app.preview_toolbar_wrapped


def test_settings_fold_into_a_summary_of_the_next_preparation() -> None:
    with _hidden_app() as app:
        app.deck_text.insert("1.0", "1 Forest\n\n2 Island\n")
        app.language_en.set(False)
        app.include_tokens.set(False)
        title = app.settings_title
        assert title.cget("text") == gui.SETTINGS_TITLE

        app.settings_toggle_button.invoke()
        assert app.settings_toggle_button.cget("text") == "Afficher les paramètres"
        assert title.cget("text") == (
            "Prochaine préparation : Decklist · 2 lignes · FR · sans tokens"
        )
        app.mode.set("moxfield")
        assert "URL du deck" in title.cget("text")

        app.settings_toggle_button.invoke()
        assert title.cget("text") == gui.SETTINGS_TITLE
        assert app.deck_text.get("1.0", "end-1c") == "1 Forest\n\n2 Island\n"


def test_deck_actions_are_labelled_icons_that_still_work(tmp_path: Path) -> None:
    """Les trois actions deviennent des icônes : libellé en infobulle, même commande."""
    with _hidden_app() as app:
        buttons = {
            "Supprimer le cache": app.clear_cache_button,
            "Enregistrer le deck": app.save_deck_button,
            "Ouvrir un deck": app.open_deck_button,
        }
        for label, button in buttons.items():
            assert button.cget("text") == label
            assert str(button.cget("compound")) == "image"
            assert "DeckAction" in button.bindtags()

        target = tmp_path / "deck.json"
        with (
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
            patch.object(gui.filedialog, "asksaveasfilename", return_value=str(target)),
        ):
            app.save_deck_button.invoke()
        assert target.is_file()
        with (
            patch.object(app, "_default_decks_directory", return_value=tmp_path),
            patch.object(gui.filedialog, "askopenfilename", return_value=str(target)),
            patch.object(app, "_restore_session_file") as restore,
        ):
            app.open_deck_button.invoke()
        restore.assert_called_once_with(target)
        with (
            patch.object(gui.messagebox, "askyesno", return_value=False) as confirm,
            patch.object(gui.messagebox, "showinfo") as busy,
        ):
            app.clear_cache_button.invoke()
        busy.assert_not_called()
        confirm.assert_called_once()


def test_every_preview_tool_is_still_reachable() -> None:
    """Recherche, ajout, affichage, colonnes et filtres restent utilisables."""
    with _hidden_app() as app:
        cards = _virtual_items(3)
        _install_virtual_items(app, cards)
        assert str(app.add_cards_button.cget("state")) == "normal"

        app.preview_search_entry.insert(0, str(cards[1]["name"]))
        assert app.preview_search_text.get() == cards[1]["name"]
        app.preview_search_clear.invoke()
        assert app.preview_search_text.get() == ""

        columns = cast(
            list[ttk.Radiobutton], app.preview_column_segments.winfo_children()
        )
        layouts = cast(
            list[ttk.Radiobutton], app.preview_layout_segments.winfo_children()
        )
        columns[0].invoke()
        assert int(app.preview_columns.get()) == 3
        layouts[1].invoke()
        assert app.preview_layout.get() == "list"
        assert app.list_hover_toggle.winfo_manager() == "pack"
        layouts[0].invoke()

        app.filters_toggle_button.invoke()
        panel = app.preview_filter_panel
        checks = [
            widget
            for widget in panel.winfo_children()[1].winfo_children()
            if isinstance(widget, ttk.Checkbutton)
        ]
        assert [check.cget("text") for check in checks] == [
            "Full art",
            "Foil",
            "200 DPI ou plus",
            "FR",
            "EN",
        ]
        checks[0].invoke()
        assert app.edition_filters[0].get()
        assert app.filters_toggle_button.cget("text") == "Filtres (1)"
        assert str(app.extension_picker.cget("values")[0]) == "Toutes les extensions"
        app.preview_type_buttons["Créatures"].invoke()
        assert app.active_preview_types == {"Créatures"}
        app.preview_all_types.invoke()
        assert not app.active_preview_types


def test_escape_closes_the_filter_panel_from_inside_only() -> None:
    with _hidden_app() as app:
        app.root.deiconify()
        _install_virtual_items(app, _virtual_items(2))
        app.filters_toggle_button.invoke()
        app.root.update()
        panel = app.preview_filter_panel
        close = app._close_filters_on_escape  # pyright: ignore[reportPrivateUsage]
        # The OS may refuse the real focus to a background window: fake it.
        with patch.object(app.root, "focus_get", return_value=app.extension_picker):
            assert close(panel) == "break"
        assert not app.filters_expanded and not panel.winfo_manager()

        app.filters_toggle_button.invoke()
        with patch.object(app.root, "focus_get", return_value=app.preview_search_entry):
            assert close(panel) is None
        assert app.filters_expanded

        app.filters_toggle_button.invoke()
        with patch.object(app.root, "focus_get", return_value=app.extension_picker):
            assert close(panel) is None  # Already folded: Escape is left alone.
        assert not app.filters_expanded
        assert app.root.bind_all("<Escape>")


def test_unticking_every_edition_language_is_not_a_filter() -> None:
    """Aucune langue cochée montre toutes les éditions : rien n’est compté."""
    with _hidden_app() as app:
        for variable in app.edition_languages.values():
            variable.set(False)
        app._update_filters_badge()  # pyright: ignore[reportPrivateUsage]
        assert app.filters_toggle_button.cget("text") == "Filtres"
        app.edition_languages["fr"].set(True)
        app._update_filters_badge()  # pyright: ignore[reportPrivateUsage]
        assert app.filters_toggle_button.cget("text") == "Filtres (1)"
        assert app.filters_summary.cget("text") == "Éditions FR"


def test_a_new_preparation_clears_the_extension_from_the_badge() -> None:
    with _hidden_app() as app:
        items = _virtual_items(2)
        for item in items:
            printing = cast(dict[str, object], item["selected"])
            printing.update(set="dom", set_name="Dominaria")
        _install_virtual_items(app, items)
        label = "Dominaria (DOM) · FR"
        assert label in app.extension_picker.cget("values")
        app.extension_picker.set(label)
        app.extension_picker.event_generate("<<ComboboxSelected>>")
        assert app.filters_toggle_button.cget("text") == "Filtres (1)"

        app._clear_preview()  # pyright: ignore[reportPrivateUsage]
        assert app.filters_toggle_button.cget("text") == "Filtres"
        assert app.filters_summary.cget("text") == ""


def test_folded_state_survives_a_new_deck_and_theme_changes() -> None:
    """Repli gardé pendant la session ; les couleurs suivent le thème."""
    with _hidden_app() as app:
        _install_virtual_items(app, _virtual_items(2))
        app.filters_toggle_button.invoke()
        _install_virtual_items(app, _virtual_items(3))
        assert (
            app.filters_expanded and app.preview_filter_panel.winfo_manager() == "grid"
        )

        style = ttk.Style(app.root)
        for _ in range(2):
            app.theme_button.invoke()
            colors = app.ui_colors
            assert style.lookup("PreviewTitle.TLabel", "foreground") == colors["accent"]
            assert (
                style.lookup("PreviewTitle.TLabel", "background") == colors["surface"]
            )
            assert app.filters_toggle_button.cget("image")


def test_labelled_actions_show_their_hint_on_keyboard_focus() -> None:
    with _hidden_app() as app:
        app.root.deiconify()
        app.root.update()
        app.save_deck_button.event_generate("<FocusIn>")
        assert dynamic_attribute(app, "action_hint_job") is not None
        show = cast(Callable[[], None], dynamic_attribute(app, "_show_action_hint"))
        show()
        hint = cast(tk.Toplevel | None, dynamic_attribute(app, "action_hint"))
        assert hint is not None and hint.winfo_exists()
        labels = [
            child.cget("text")
            for frame in hint.winfo_children()
            for child in frame.winfo_children()
        ]
        assert labels == ["Enregistrer le deck"]



@pytest.mark.parametrize("mode,source", [
    ("decklist", "1 Forest 1 Island"),
    ("moxfield", "https://moxfield.com/decks/abc texte"),
    ("moxfield", "https://moxfield.com/decks/abc\nhttps://moxfield.com/decks/def"),
    ("moxfield", "https://moxfield.com/decks/abc?url=https://evil.example/"),
])
def test_invalid_input_warns_before_preparation(mode: str, source: str) -> None:
    with _hidden_app() as app:
        app.mode.set(mode)
        if mode == "moxfield":
            app.moxfield_url.set(source)
        else:
            app.deck_text.insert("1.0", source)
        with (
            patch.object(gui.messagebox, "showwarning") as warning,
            patch.object(gui.messagebox, "showerror") as error,
            patch.object(app, "_start_preparation") as start,
        ):
            app.prepare()
        start.assert_not_called()
        assert warning.called if mode == "decklist" else error.called



def test_archidekt_plain_foil_list_starts_preparation() -> None:
    text = (
        "1x Witch-king of Angmar (hoc) 60 F [Creature]\n"
        "1x Worn Powerstone (ltc) 293 [Artifact]\n"
        "1x Xander's Lounge (snc) 260 [Land,Maybeboard{noDeck}{noPrice}]\n"
        "//commander\n1x Sauron, Lord of the Rings (ltc) 4 F [Commander{top}]"
    )
    with _hidden_app() as app:
        app.deck_text.insert("1.0", text)
        with (
            patch.object(gui.messagebox, "showwarning") as warning,
            patch.object(app, "_start_preparation") as start,
        ):
            app.prepare()
        warning.assert_not_called()
        start.assert_called_once()
