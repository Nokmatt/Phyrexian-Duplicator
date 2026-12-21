from __future__ import annotations

from collections.abc import Callable
from typing import cast
from unittest.mock import patch

import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _install_virtual_items,  # pyright: ignore[reportPrivateUsage]
    _sync_virtual_tiles_now,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)

Item = dict[str, object]


def _make_card(item: Item, name: str, type_line: str) -> None:
    item["name"] = name
    cast(Item, item["selected"]).update(name=name, type_line=type_line)


def _visible_items(app: gui.DeckPrintApp) -> set[int]:
    sections = cast(list[Item], dynamic_attribute(app, "preview_layout_sections"))
    return {
        id(item)
        for section in sections
        for _, item in cast(list[tuple[str, Item]], section.get("matching", []))
    }


def _search(app: gui.DeckPrintApp, text: str) -> None:
    app.preview_search_text.set(text)
    apply = cast(Callable[[], None], dynamic_attribute(app, "_apply_preview_search"))
    apply()


def test_type_filter_row_exists_before_the_first_window_layout() -> None:
    """Une préparation précoce réserve la place de la première pastille."""
    with _hidden_app() as app:
        assert app.preview_filters.winfo_manager() == "grid"
        assert app.preview_type_hint.winfo_manager() == "grid"
        assert not app.preview_type_buttons

        _install_virtual_items(app, _virtual_items(1))
        creature = app.preview_type_buttons["Créatures"]
        assert creature.winfo_manager() == "place"
        assert app.preview_type_hint.winfo_manager() == ""
        assert int(app.preview_tag_bar.cget("height")) >= creature.winfo_reqheight()
        # The icon sits beside the label: the row stays short.
        assert str(creature.cget("compound")) == "left"
        assert bool(creature.cget("image"))
        assert not creature.instate(["selected"])


def test_type_tags_filter_the_grid_without_removing_cards() -> None:
    """Les tags agissent avec la recherche et gardent les choix d’impression."""
    with _hidden_app() as app:
        cards = _virtual_items(3)
        _make_card(cards[0], "Gobelin de bronze", "Artifact Creature — Goblin")
        _make_card(cards[1], "Golem des quais", "Artefact")
        _make_card(cards[2], "Île", "Terrain")
        tokens = _virtual_items(1, kind="token")
        _install_virtual_items(app, cards, tokens)
        buttons = app.preview_type_buttons

        assert list(buttons) == ["Créatures", "Artefacts", "Terrains", "Tokens"]
        assert all(not button.instate(["selected"]) for button in buttons.values())
        assert _visible_items(app) == {id(item) for item in [*cards, *tokens]}

        creature = buttons["Créatures"]
        creature.invoke()
        assert creature.instate(["selected"])
        assert _visible_items(app) == {id(cards[0])}
        _search(app, "gobelin")
        assert _visible_items(app) == {id(cards[0])}
        assert not app.generate_button.instate(["disabled"])
        creature.invoke()
        assert not creature.instate(["selected"])
        assert _visible_items(app) == {id(cards[0])}
        rows = cast(list[Item], dynamic_attribute(app, "rows"))
        inventory = cast(list[Item], dynamic_attribute(app, "card_items"))
        assert len(gui.printable_card_entries(rows, inventory)) == 3

        creature.invoke()
        _install_virtual_items(app, _virtual_items(1))
        assert list(app.preview_type_buttons) == ["Créatures"]
        assert not app.preview_type_buttons["Créatures"].instate(["selected"])


def test_quality_dialog_shows_one_or_all_items_and_restores_deck_filters() -> None:
    """La vue qualité inclut les jetons et contourne les filtres du deck."""
    with _hidden_app() as app:
        cards = _virtual_items(3)
        _make_card(cards[0], "Nom partagé", "Creature")
        _make_card(cards[1], "Nom partagé", "Artefact")
        _make_card(cards[2], "Visuel manquant", "Terrain")
        tokens = _virtual_items(1, kind="token")
        cast(Item, tokens[0]["selected"])["image_uris"] = {
            "png": "https://images.example/token.png"
        }
        _install_virtual_items(app, cards, tokens)
        app.image_dpis = {
            "https://images.example/0.png": 135,
            "https://images.example/1.png": 300,
            "https://images.example/2.png": None,
            "https://images.example/token.png": 160,
        }
        app.preview_type_buttons["Artefacts"].invoke()
        _search(app, "Nom")
        assert _visible_items(app) == {id(cards[1])}

        open_details = cast(
            Callable[[], None], dynamic_attribute(app, "_open_quality_details")
        )
        open_details()
        table = app.quality_table
        dialog = app.quality_dialog
        assert table is not None and dialog is not None
        table.selection_set(str(id(cards[0])))
        one = next(
            child
            for frame in dialog.winfo_children()
            for child in frame.winfo_children()
            if isinstance(child, gui.ttk.Button)
            and child.cget("text") == "Voir la carte"
        )
        one.invoke()
        assert _visible_items(app) == {id(cards[0])}

        open_details()
        all_findings = app.quality_all_button
        assert all_findings is not None
        all_findings.invoke()
        assert _visible_items(app) == {id(cards[0]), id(cards[2]), id(tokens[0])}

        app.image_dpis["https://images.example/0.png"] = 297
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        with (
            patch.object(app, "_format_fallbacks"),
            patch.object(app, "_maybe_search_placeholder_editions"),
            patch.object(app, "_schedule_variant_scan"),
        ):
            refresh()
        assert _visible_items(app) == {id(cards[2]), id(tokens[0])}

        app.preview_review_exit.invoke()
        assert app.preview_search_text.get() == "Nom"
        assert app.preview_type_buttons["Artefacts"].instate(["selected"])
        assert _visible_items(app) == {id(cards[1])}


def test_preparation_and_pdf_durations_remain_visible() -> None:
    """Le compteur actif et les deux durées terminées utilisent minutes et secondes."""
    with _hidden_app() as app:
        start = cast(Callable[..., None], dynamic_attribute(app, "_start_progress"))
        finish = cast(Callable[..., None], dynamic_attribute(app, "_end_progress"))
        with patch.object(gui.time, "monotonic", return_value=10):
            start("Lecture du deck", phase="Préparation")
        assert app.progress_clock.get() == "Temps écoulé 0 min 00 s"
        with patch.object(gui.time, "monotonic", return_value=87):
            finish("Préparation terminée", success=True)
        assert app.progress_clock.get() == "Préparation 1 min 17 s"

        with patch.object(gui.time, "monotonic", return_value=100):
            start("Export", phase="PDF")
        with patch.object(gui.time, "monotonic", return_value=108):
            finish("PDF prêt", success=True)
        assert app.progress_clock.get() == "Préparation 1 min 17 s · PDF 0 min 08 s"


def test_filters_stay_visible_and_several_types_combine() -> None:
    """Filtres toujours affichés ; plusieurs types montrent leurs cartes ensemble."""
    with _hidden_app() as app:
        cards = _virtual_items(3)
        _make_card(cards[1], "Anneau", "Artifact")
        _make_card(cards[2], "Île", "Land")
        _install_virtual_items(app, cards)
        app.root.update()
        assert app.preview_filter_panel.winfo_manager() == "grid"
        everything = app.preview_all_types
        assert not everything.winfo_manager()

        app.preview_type_buttons["Créatures"].invoke()
        app.preview_type_buttons["Artefacts"].invoke()
        assert app.active_preview_types == {"Créatures", "Artefacts"}
        assert _visible_items(app) == {id(cards[0]), id(cards[1])}
        assert all(
            app.preview_type_buttons[label].instate(["selected"])
            for label in ("Créatures", "Artefacts")
        )
        # The clear-filters button appears first: a funnel icon, its label as a hint.
        assert everything.winfo_manager() == "place"
        assert str(everything.cget("style")) == "PreviewType.TButton"
        assert bool(everything.cget("image"))
        assert not everything.cget("text")
        assert str(everything.cget("compound")) == "image"
        assert vars(everything)["action_hint_text"] == "Retirer les filtres de type"
        assert "DeckAction" in everything.bindtags()
        app.root.update()
        # First in reading order: the types may wrap onto a second row at x = 0.
        assert (everything.winfo_y(), everything.winfo_x()) < min(
            (button.winfo_y(), button.winfo_x())
            for button in app.preview_type_buttons.values()
        )

        app.preview_type_buttons["Créatures"].invoke()
        assert app.active_preview_types == {"Artefacts"}
        everything.invoke()
        assert not app.active_preview_types
        assert not everything.winfo_manager()
        assert _visible_items(app) == {id(item) for item in cards}


def test_search_cross_sits_inside_the_field_only_while_searching() -> None:
    with _hidden_app() as app:
        app.root.deiconify()
        _install_virtual_items(app, _virtual_items(2))
        app.root.update()
        entry, clear = app.preview_search_entry, app.preview_search_clear
        assert not clear.winfo_manager()

        entry.insert(0, "test")
        app.root.update()
        assert clear.winfo_manager() == "place"
        assert str(entry.cget("style")) == "Searching.TEntry"
        # Small, inside the field, on its left.
        assert clear.winfo_width() < 24
        assert entry.winfo_rootx() < clear.winfo_rootx() < entry.winfo_rootx() + 12
        assert entry.winfo_rooty() <= clear.winfo_rooty()
        assert (
            clear.winfo_rooty() + clear.winfo_height()
            <= entry.winfo_rooty() + entry.winfo_height()
        )

        clear.invoke()
        app.root.update()
        assert app.preview_search_text.get() == ""
        assert not clear.winfo_manager()
        assert str(entry.cget("style")) == "TEntry"


def test_preview_starts_with_six_columns_and_switches_using_the_segments() -> None:
    with _hidden_app() as app:
        cards = _virtual_items(7)
        _install_virtual_items(app, cards)
        three, four, five, six, seven, eight = (
            cast(gui.ttk.Radiobutton, child)
            for child in app.preview_column_segments.winfo_children()
        )
        assert app.preview_columns.get() == 6
        assert six.instate(["selected"])
        assert not four.instate(["selected"])
        assert str(four.cget("style")) == "Columns.TRadiobutton"
        initial_rows = [
            cast(tuple[int, int, int, int], card["virtual_rect"])[1] for card in cards
        ]
        assert initial_rows[0] == initial_rows[5] < initial_rows[6]
        assert not any(
            button.instate(["selected"]) for button in (three, five, seven, eight)
        )
        three.invoke()
        assert app.preview_columns.get() == 3
        assert three.instate(["selected"])
        rows = [
            cast(tuple[int, int, int, int], card["virtual_rect"])[1] for card in cards
        ]
        assert rows[0] == rows[2] < rows[3]
        four.invoke()
        assert app.preview_columns.get() == 4


def test_quality_action_shows_its_warning_icon_and_label() -> None:
    with _hidden_app() as app:
        action = app.quality_details
        assert action.cget("text") == "Voir les visuels à vérifier"
        assert str(action.cget("compound")) == "left"
        assert bool(action.cget("image"))
        style = gui.ttk.Style(app.root)
        assert (
            style.lookup("Quality.TButton", "background")
            == app.ui_colors["warning_soft"]
        )


def test_bulk_filter_restores_types_without_clearing_search() -> None:
    with _hidden_app() as app:
        cards = _virtual_items(2)
        _make_card(cards[1], "Anneau", "Artifact")
        _install_virtual_items(app, cards)
        action = app.preview_all_types
        assert not action.winfo_manager()
        app.preview_type_buttons["Créatures"].invoke()
        _search(app, "Anneau")
        assert not _visible_items(app)
        action.invoke()
        assert app.preview_search_text.get() == "Anneau"
        assert _visible_items(app) == {id(cards[1])}
        assert all(
            not button.instate(["selected"])
            for button in app.preview_type_buttons.values()
        )


def test_preview_summary_stays_visible_and_counts_printable_copies() -> None:
    with _hidden_app() as app:
        cards = _virtual_items(3)
        _make_card(cards[1], str(cards[0]["name"]), "Creature")
        cards[0]["quantity"] = 4
        cards[2]["quantity"] = 0
        tokens = _virtual_items(1, kind="token")
        tokens[0]["quantity"] = 3
        _install_virtual_items(app, cards, tokens)
        # Les statistiques sont désormais dans le titre du cadre d’aperçu
        # (en-tête compact) : elles y restent visibles sans occuper une ligne.
        assert app.preview_summary.winfo_manager() == "pack"
        assert app.preview_summary.cget("text") == (
            "5 cartes hors jetons · 8 avec jetons · 1 carte différente"
        )
        app.preview_all_types.invoke()
        assert "5 cartes hors jetons" in app.preview_summary.cget("text")


def test_missing_printings_lead_the_summary_and_its_hint() -> None:
    """Fenêtre étroite : l’avertissement passe en tête, le texte complet au survol."""
    with _hidden_app() as app:
        cards = _virtual_items(2)
        cards[1]["selected"] = None
        _install_virtual_items(app, cards)
        text = str(app.preview_summary.cget("text"))
        assert text.startswith("1 impression(s) introuvable(s) · ")
        # None: the hint always repeats the text currently shown.
        assert dynamic_attribute(app.preview_summary, "action_hint_text") is None
        assert "DeckAction" in app.preview_summary.bindtags()


def test_search_can_take_input_before_and_after_install() -> None:
    with _hidden_app() as app:
        search = app.preview_search_entry
        search.insert(0, "avant")
        assert app.preview_search_text.get() == "avant"
        cards = _virtual_items(1)
        _install_virtual_items(app, cards)
        search.insert(0, str(cards[0]["name"]))
        assert app.preview_search_text.get() == cards[0]["name"]
        apply = cast(
            Callable[[], None], dynamic_attribute(app, "_apply_preview_search")
        )
        apply()
        assert _visible_items(app) == {id(cards[0])}


def test_quality_action_is_hidden_when_all_visuals_pass() -> None:
    with _hidden_app() as app:
        _install_virtual_items(app, _virtual_items(1))
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        assert app.quality_details.winfo_manager() == ""
        app.image_dpis["https://images.example/0.png"] = 150
        with patch.object(app, "_maybe_search_placeholder_editions"):
            refresh()
        assert app.quality_details.winfo_manager() == "grid"
        app.image_dpis["https://images.example/0.png"] = 300
        refresh()
        assert app.quality_details.winfo_manager() == ""


def test_pdf_actions_are_large_and_the_quality_check_comes_first() -> None:
    with _hidden_app() as app:
        buttons = {
            app.generate_button: (
                "Générer le PDF d’impression",
                "Large.Accent.TButton",
            ),
            app.open_pdf_button: ("Ouvrir le PDF généré", "Large.TButton"),
            app.open_folder_button: ("Ouvrir le dossier du PDF", "Large.TButton"),
            app.quality_details: (
                "Voir les visuels à vérifier",
                "Large.Quality.TButton",
            ),
        }
        style = gui.ttk.Style(app.root)
        for button, (text, name) in buttons.items():
            assert (button.cget("text"), str(button.cget("style"))) == (text, name)
            assert str(button.cget("compound")) == "left"
            assert style.lookup(name, "font") != style.lookup("TButton", "font")
        assert (
            style.lookup("Large.Quality.TButton", "background")
            == app.ui_colors["warning_soft"]
        )

        def row_in_tab(widget: gui.ttk.Button) -> int:
            parent = app.root.nametowidget(widget.winfo_parent())
            return int(parent.grid_info()["row"])

        assert row_in_tab(app.quality_details) < row_in_tab(app.generate_button)


def test_quality_review_returns_to_the_pdf_once_nothing_is_left() -> None:
    with _hidden_app() as app:
        cards = _virtual_items(2)
        _install_virtual_items(app, cards)
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        review = cast(
            Callable[..., None], dynamic_attribute(app, "_show_preview_review")
        )
        notebook = cast(gui.ttk.Notebook, dynamic_attribute(app, "notebook"))

        def current() -> str:
            return str(notebook.tk.call(str(notebook), "select"))

        app.image_dpis["https://images.example/0.png"] = 150
        app.image_dpis["https://images.example/1.png"] = 150
        _search(app, "texte gardé")
        with patch.object(app, "_maybe_search_placeholder_editions"):
            refresh()
            review([cards[0], cards[1]], update_findings=True)
            assert current() == str(app.prep_tab)
            assert _visible_items(app) == {id(cards[0]), id(cards[1])}

            # One fixed: the filter follows, the preparation screen stays.
            app.image_dpis["https://images.example/0.png"] = 300
            refresh()
            assert _visible_items(app) == {id(cards[1])}
            assert current() == str(app.prep_tab)

            # None left: the filter goes and the PDF screen comes back.
            app.image_dpis["https://images.example/1.png"] = 300
            refresh()
        assert current() == str(app.pdf_tab)
        assert dynamic_attribute(app, "preview_review_items") is None
        assert app.preview_search_text.get() == "texte gardé"


def test_continuing_to_pdf_exits_single_card_quality_review() -> None:
    """Après correction d’un visuel, revenir à Préparation restaure le deck."""
    with _hidden_app() as app:
        cards = _virtual_items(3)
        _make_card(cards[0], "Arena of the Ancients", "Artefact")
        _make_card(cards[1], "Autre artefact", "Artefact")
        _make_card(cards[2], "Île", "Terrain")
        _install_virtual_items(app, cards)
        app.preview_type_buttons["Artefacts"].invoke()
        app.image_dpis["https://images.example/0.png"] = 79
        review = cast(
            Callable[..., None], dynamic_attribute(app, "_show_preview_review")
        )
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        notebook = cast(gui.ttk.Notebook, dynamic_attribute(app, "notebook"))
        with patch.object(app, "_maybe_search_placeholder_editions"):
            review([cards[0]], update_findings=False)
            assert _visible_items(app) == {id(cards[0])}
            assert app.preview_review_exit.cget("text") == "Quitter la vue qualité"
            assert str(app.preview_review_exit.cget("compound")) == "left"

            app.image_dpis["https://images.example/0.png"] = 297
            refresh()
            app.continue_button.invoke()
            assert str(notebook.tk.call(str(notebook), "select")) == str(app.pdf_tab)

        notebook.tk.call(str(notebook), "select", str(app.prep_tab))
        assert _visible_items(app) == {id(cards[0]), id(cards[1])}
        assert app.preview_type_buttons["Artefacts"].instate(["selected"])
        assert not app.preview_review_exit.winfo_manager()


def test_filter_bar_labels_share_the_panel_background() -> None:
    """« Extension », « Langues des éditions » et les cases ont le fond du panneau."""
    with _hidden_app() as app:
        style = gui.ttk.Style(app.root)
        bar = app.extension_picker.master
        panel = style.lookup(str(cast(gui.ttk.Frame, bar).cget("style")), "background")
        assert panel == app.ui_colors["surface"]
        widgets = [
            child
            for child in bar.winfo_children()
            if isinstance(child, gui.ttk.Label | gui.ttk.Checkbutton)
        ]
        texts = {str(widget.cget("text")) for widget in widgets}
        assert {"Extension", "Langues des éditions", "Foil"} <= texts
        for widget in widgets:
            assert style.lookup(str(widget.cget("style")), "background") == panel


def test_tiles_open_the_edition_window_from_the_image_only() -> None:
    """Plus de bouton « Choisir l’édition » sous le visuel : l’image suffit."""
    with _hidden_app() as app:
        cards = _virtual_items(1)
        _install_virtual_items(app, cards)
        _sync_virtual_tiles_now(app)
        tile = cast(gui.ttk.Frame, cards[0]["tile"])
        pending: list[gui.tk.Misc] = [tile]
        labels: list[str] = []
        while pending:
            widget = pending.pop()
            if isinstance(widget, gui.ttk.Button):
                labels.append(str(widget.cget("text")))
            pending.extend(widget.winfo_children())
        assert not any("Choisir l’édition" in label for label in labels)
        # The removal shows the card crossed out, the cross in the theme's error colour.
        remove = cast(gui.ttk.Button, cards[0]["remove_button"])
        icons = cast(
            dict[gui.ttk.Button, tuple[str, str, int]],
            dynamic_attribute(app, "action_button_icons"),
        )
        icon, foreground, _size = icons[remove]
        assert (icon, foreground) == ("remove-card", "muted")
        with patch.object(app, "_open_copy_editions") as open_editions:
            cast(list[gui.ttk.Label], cards[0]["image_widgets"])[0].event_generate(
                "<Button-1>"
            )
        open_editions.assert_called_once_with("card", cards[0]["grid_index"])


def test_preparation_texts_have_no_band_behind_them() -> None:
    """Chaque libellé et case de l’écran Préparation a le fond de son conteneur."""
    with _hidden_app() as app:
        _install_virtual_items(app, _virtual_items(2))
        app.root.update()
        style = gui.ttk.Style(app.root)

        def background(widget: gui.ttk.Widget) -> str:
            name = str(widget.cget("style")) or widget.winfo_class()
            return str(style.lookup(name, "background", widget.state()))

        prep_tab = cast(gui.ttk.Frame, dynamic_attribute(app, "prep_tab"))
        pending: list[gui.tk.Misc] = [prep_tab]
        checked: list[str] = []
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            if not isinstance(widget, gui.ttk.Label | gui.ttk.Checkbutton):
                continue
            if not widget.winfo_manager():
                continue
            parent = widget.nametowidget(widget.winfo_parent())
            if not isinstance(parent, gui.ttk.Frame | gui.ttk.Labelframe):
                continue  # A placeholder drawn over a text field.
            assert background(widget) == background(parent), widget.cget("text")
            checked.append(str(widget.cget("text")))
        assert {"Types de carte", gui.SETTINGS_TITLE, "Foil"} <= set(checked)
