from __future__ import annotations

import gc
import io
import queue
import threading
import tkinter as tk
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from typing import NotRequired, TypedDict, cast
from unittest import SkipTest
from unittest.mock import Mock, patch

import pytest
import requests
from PIL import Image

import gui
from tests.support import dynamic_attribute


class CardFace(TypedDict):
    image_uris: dict[str, str]


class Card(TypedDict, total=False):
    id: str
    name: NotRequired[str]
    lang: NotRequired[str]
    released_at: NotRequired[str]
    set: NotRequired[str]
    set_name: NotRequired[str]
    collector_number: NotRequired[str]
    image_uris: NotRequired[dict[str, str]]
    card_faces: NotRequired[list[CardFace]]
    oracleName: NotRequired[str]
    oracle_id: NotRequired[str]
    layout: NotRequired[str]
    printed_name: NotRequired[str]


class PreparedResult(TypedDict):
    rows: list[dict[str, object]]
    cards: list[dict[str, object]]
    tokens: list[dict[str, object]]
    include_tokens: bool
    languages: list[str]
    source: str
    is_url: bool


@contextmanager
def _hidden_app() -> Generator[gui.DeckPrintApp]:
    """Démarrer une vraie interface Tk masquée et toujours détruire sa fenêtre."""
    try:
        root = tk.Tk()
        root.withdraw()
    except tk.TclError as error:
        raise SkipTest(f"Tk indisponible dans cet environnement : {error}") from error
    # Les tests pilotent Tk par update(), sans mainloop : un objet Tk libéré par le
    # ramasse-miettes dans un thread d’aperçu ne peut alors pas joindre Tcl
    # (« main thread is not in main loop »). Tant que l’application et ses threads
    # tournent, les cycles attendent donc d’être ramassés ici, sur le thread principal.
    collecting = gc.isenabled()
    gc.disable()
    existing_threads = set(threading.enumerate())
    try:
        try:
            app = gui.DeckPrintApp(root)
        except Exception:
            root.destroy()
            raise
        try:
            yield app
        finally:
            app.close()
            # Un worker encore actif déborderait sur le test suivant : il verrait
            # ses propres patches (time.sleep…) et toucherait Tcl en parallèle.
            for thread in set(threading.enumerate()) - existing_threads:
                thread.join(timeout=10)
                assert not thread.is_alive(), f"Thread encore actif : {thread.name}"
    finally:
        gc.collect()
        if collecting:
            gc.enable()



def test_modern_theme_styles_keep_primary_actions_and_card_controls():
    """Le thème écran colore l'interface sans modifier les contrôles métier."""
    with _hidden_app() as app:
        style = ttk.Style(app.root)
        assert style.theme_use() == "phyrexian-duplicator-phyrexian-dark"
        assert app.dark_mode and app.theme_button.cget("text") == "Mode clair"
        assert app.palette == "phyrexian"
        assert app.palette_button.cget("text") == "Mode classique"
        assert app.prepare_button.cget("style") == "Compact.Accent.TButton"
        assert app.generate_button.cget("style") == "Large.Accent.TButton"
        accent = style.lookup("Large.Accent.TButton", "background")
        assert accent == app.ui_colors["accent"]
        assert (
            style.lookup("Edition.TCombobox", "fieldbackground")
            == app.ui_colors["surface_alt"]
        )
        assert app.deck_text.cget("background") == app.ui_colors["surface"]
        assert app.log.cget("background") == app.ui_colors["surface_alt"]
        assert app.preview_canvas.cget("background") == app.ui_colors["surface_alt"]
        # Light layout: the card area has no outline of its own.
        assert int(app.preview_canvas.cget("highlightthickness")) == 0

def _prepare_worker() -> Callable[[gui.DeckPrintApp, str, bool, bool, set[str]], None]:
    return cast(
        Callable[[gui.DeckPrintApp, str, bool, bool, set[str]], None],
        dynamic_attribute(gui.DeckPrintApp, "_prepare_worker"),
    )


def _card_id(card: Card) -> str:
    """Lire l’identifiant garanti par les fixtures complètes utilisées ici."""
    return cast(str, card.get("id"))


def _event_pair(value: object) -> tuple[str, object] | None:
    """Réduire une valeur de queue GUI à une paire de type connue."""
    if not isinstance(value, tuple):
        return None
    pair = cast(tuple[object, ...], value)
    if len(pair) != 2 or not isinstance(pair[0], str):
        return None
    return pair[0], pair[1]


def _current_scroll_position(_y: object, position: list[int]) -> int:
    """Return a mutable test scroll position for a mocked Canvas callback."""
    return position[0]


def _gui_candidates(cards: list[Card], languages: set[str] | None = None) -> list[Card]:
    helper = cast(
        Callable[[list[Card], set[str] | None], list[Card]],
        dynamic_attribute(gui, "gui_candidates"),
    )
    return helper(cards, languages)


def _preview_entry(
    name: str,
    type_line: str,
    *,
    quantity: int = 1,
    board: str = "mainboard",
) -> dict[str, object]:
    return {
        "name": name,
        "quantity": quantity,
        "board": board,
        "selected": {"type_line": type_line},
        "candidates": [],
    }


def test_preview_card_type_recognizes_french_and_english_type_lines() -> None:
    """Les types principaux et spéciaux sont reconnus dans les deux langues."""
    type_cases = [
        ("Basic Land — Island", "land"),
        ("Terrain de base — Île", "land"),
        ("Creature — Elf", "creature"),
        ("Créature — elfe", "creature"),
        ("Artifact — Equipment", "artifact"),
        ("Artefact — équipement", "artifact"),
        ("Enchantment — Aura", "enchantment"),
        ("Enchantement — aura", "enchantment"),
        ("Planeswalker — Jace", "planeswalker"),
        ("Battle — Siege", "battle"),
        ("Bataille — siège", "battle"),
        ("Instant", "instant"),
        ("Éphémère", "instant"),
        ("Sorcery", "sorcery"),
        ("Rituel", "sorcery"),
        ("Kindred Artifact", "artifact"),
        ("Artefact de clan", "artifact"),
        ("Kindred Enchantment", "enchantment"),
        ("Enchantement de clan", "enchantment"),
        ("Kindred Instant", "instant"),
        ("Éphémère de clan", "instant"),
        ("Tribal Sorcery", "sorcery"),
        ("Rituel de clan", "sorcery"),
        ("Machination", "scheme"),
        ("Plane", "plane"),
        ("Plan", "plane"),
        ("Phenomenon", "phenomenon"),
        ("Phénomène", "phenomenon"),
        ("Scheme", "scheme"),
        ("Stratagème", "scheme"),
        ("Conspiracy", "conspiracy"),
        ("Conspiration", "conspiracy"),
        ("Dungeon", "dungeon"),
        ("Donjon", "dungeon"),
        ("Vanguard", "vanguard"),
        ("Avant-garde", "vanguard"),
        ("Artifact Creature Enchantment — Golem", "creature"),
        ("Creature Enchantment Artifact — Golem", "creature"),
        ("Enchantement Créature Artefact — Aura", "creature"),
        ("Créature-artefact-enchantement — Golem", "creature"),
        ("Enchantment Creature — Avatar Horror", "creature"),
        ("Artifact Enchantment Creature — Avatar", "creature"),
        ("Creature Enchantment Artifact — Horror", "creature"),
        ("Enchantement Créature — Avatar", "creature"),
        ("Artefact Enchantement Créature — Avatar", "creature"),
        ("Créature-enchantement-artefact — Horreur", "creature"),
    ]
    for type_line, expected in type_cases:
        assert gui.preview_card_type({"type_line": type_line}) == expected


def test_preview_card_type_reads_gatherer_and_face_type_line_fields() -> None:
    """Les champs Gatherer et les faces Scryfall sont lus pour classer."""
    assert gui.preview_card_type({"instanceTypeLine": "Créature — elfe"}) == "creature"
    assert gui.preview_card_type(
        {"oracleTypeLine": "Artifact — Equipment"}
    ) == "artifact"
    assert gui.preview_card_type(
        {"card_faces": [{"type_line": "Land — Island"}]}
    ) == "land"


def test_preview_sections_prioritize_creature_in_any_multi_type_order() -> None:
    """Toute combinaison de types contenant Creature rejoint Créatures."""
    cards = [
        _preview_entry("Enchantment creature", "Enchantment Creature — Avatar"),
        _preview_entry("Artifact creature", "Artifact Creature — Golem"),
        _preview_entry("Creature enchantment", "Creature Enchantment — Avatar"),
        _preview_entry("Three types", "Artifact Enchantment Creature — Horror"),
        _preview_entry("Only enchantment and artifact", "Enchantment Artifact — Aura"),
        _preview_entry("Instant", "Éphémère"),
    ]

    sections = gui.group_preview_sections(cards, [])

    assert [(title, count) for title, count, _entries in sections] == [
        ("Créatures", 4),
        ("Éphémères", 1),
        ("Enchantements", 1),
    ]
    names_by_section = {
        title: [entry[1]["name"] for entry in entries]
        for title, _count, entries in sections
    }
    assert names_by_section["Créatures"] == [
        "Enchantment creature",
        "Artifact creature",
        "Creature enchantment",
        "Three types",
    ]
    assert names_by_section["Enchantements"] == ["Only enchantment and artifact"]


def test_preview_sticky_title_tracks_the_header_that_reached_top() -> None:
    """Le bandeau suit le dernier titre de section ayant atteint le haut."""
    headings = [(20, "Créatures (4)"), (420, "Terrains (8)"), (900, "Tokens (2)")]

    assert gui.preview_sticky_title(headings, 19) is None
    assert gui.preview_sticky_title(headings, 20) == "Créatures (4)"
    assert gui.preview_sticky_title(headings, 500) == "Terrains (8)"
    assert gui.preview_sticky_title(headings, 900) == "Tokens (2)"


def test_preview_sections_separate_commanders_and_tokens() -> None:
    """Les commandants passent en premier et les tokens restent à part."""
    cards = [
        _preview_entry("Main legendary creature", "Creature — Elf", quantity=2),
        _preview_entry("Commander", "Planeswalker — Teferi", board="commander"),
    ]
    tokens = [
        _preview_entry("Goblin", "Creature — Goblin", quantity=2),
        _preview_entry("Treasure", "Artifact — Treasure"),
    ]

    sections = gui.group_preview_sections(cards, tokens)

    assert [(title, count) for title, count, _entries in sections] == [
        ("Commandant", 1),
        ("Créatures", 2),
        ("Tokens", 3),
    ]
    assert sections[0][2][0][1]["name"] == "Commander"
    assert [entry[1]["name"] for entry in sections[-1][2]] == ["Goblin", "Treasure"]


def test_preview_section_heading_formats_counts_and_commanders() -> None:
    """Les compteurs sont intégrés au même titre, avec Commandant accordé."""
    assert gui.preview_section_heading("Créatures", 38) == "Créatures (38)"
    assert gui.preview_section_heading("Commandant", 1) == "Commandant (1)"
    assert gui.preview_section_heading("Commandant", 2) == "Commandants (2)"


def test_preview_sections_count_only_positive_copies() -> None:
    """Une entrée à zéro exemplaire ne crée ni carte ni section visible."""
    sections = gui.group_preview_sections(
        [
            _preview_entry("Zero creature", "Creature — Elf", quantity=0),
            _preview_entry("Four islands", "Land — Island", quantity=4),
        ],
        [],
    )

    assert [(title, count) for title, count, _entries in sections] == [
        ("Terrains", 4)
    ]


def test_preview_sections_keep_unknown_cards_only_when_present() -> None:
    """Une carte sans ligne de type reste visible dans Autres cartes."""
    sections = gui.group_preview_sections(
        [_preview_entry("Mystery card", "")], []
    )

    assert [(title, count) for title, count, _entries in sections] == [
        ("Autres cartes", 1)
    ]


def test_install_preparation_reorders_tiles_without_breaking_item_indexes() -> None:
    """Le rendu garde des indexes stables pour les menus après le regroupement."""
    with _hidden_app() as app:
        def item(
            name: str, type_line: str, board: str = "mainboard"
        ) -> dict[str, object]:
            printing: dict[str, object] = {
                "id": name,
                "type_line": type_line,
                "image_uris": {"png": f"https://images.example/{name}.png"},
            }
            return {
                "kind": "card",
                "index": 0,
                "name": name,
                "quantity": 1,
                "board": board,
                "selected": printing,
                "candidates": [printing],
                "warning": "",
            }

        commander = item("Commander", "Planeswalker — Teferi", "commander")
        creature = item("Creature", "Creature — Elf")
        land = item("Land", "Terrain de base — Île")
        token = item("Token", "Creature — Goblin")
        result: PreparedResult = {
            "rows": [{"input_name": "Commander", "quantity": 1}],
            "cards": [land, creature, commander],
            "tokens": [token],
            "include_tokens": True,
            "languages": ["fr", "en"],
            "source": "1 Commander",
            "is_url": False,
        }

        with (
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
            patch.object(app, "_append_log"),
            patch.object(app.preview_canvas, "winfo_height", return_value=8000),
            patch.object(app.preview_canvas, "canvasy", return_value=0),
        ):
            install = cast(
                Callable[[PreparedResult], None],
                dynamic_attribute(app, "_install_preparation"),
            )
            install(result)
            sync_tiles = cast(
                Callable[[], None], dynamic_attribute(app, "_sync_virtual_tiles")
            )
            sync_tiles()

        rendered = [commander, creature, land, token]

        def tile_position(entry: dict[str, object]) -> tuple[object, int]:
            rect = cast(tuple[int, int, int, int], entry["virtual_rect"])
            return entry["grid_index"], rect[1]

        positions = [
            tile_position(entry) for entry in rendered
        ]
        assert [index for index, _y in positions] == [0, 1, 2, 3]
        assert [y for _index, y in positions] == sorted(y for _index, y in positions)
        assert len({y for _index, y in positions}) == 4

        section_heading = app.preview_section_headers[0][0]
        canvas_item_config = cast(
            Callable[[object, str], str],
            dynamic_attribute(app.preview_canvas, "itemcget"),
        )
        assert canvas_item_config(section_heading, "text") == "Commandant (1)"
        # Vérifier la police demandée : Tk en substitue une autre lorsqu’elle
        # n’est pas installée, et Segoe UI n’est fournie que par Windows.
        split_list = cast(
            Callable[[str], tuple[str, ...]],
            dynamic_attribute(app.root.tk, "splitlist"),
        )
        assert split_list(canvas_item_config(section_heading, "font")) == (
            "Segoe UI",
            "10",
            "bold",
        )
        foreground = canvas_item_config(section_heading, "fill")
        assert app.root.winfo_rgb(foreground) == app.root.winfo_rgb(
            app.ui_colors["text"]
        )
        preview_sections = cast(
            list[dict[str, object]],
            dynamic_attribute(app, "preview_layout_sections"),
        )
        assert preview_sections[0]["y"] == 10

        app.root.update_idletasks()
        sticky_update = cast(
            Callable[[], None],
            dynamic_attribute(app, "_update_sticky_preview_heading"),
        )
        for index, section in enumerate(preview_sections):
            section["y"] = index * 100
        with patch.object(app.preview_canvas, "canvasy", return_value=1):
            sticky_update()
        assert app.preview_sticky_frame.winfo_manager() == "place"
        assert app.preview_sticky_label.cget("text") == "Commandant (1)"

        with patch.object(app.preview_canvas, "canvasy", return_value=101):
            sticky_update()
        assert app.preview_sticky_label.cget("text") == "Créatures (1)"

        item_for = cast(
            Callable[[str, int], dict[str, object]],
            dynamic_attribute(app, "_item_for"),
        )
        assert item_for("card", 1) is creature
        assert item_for("token", 3) is token


class FakeScrollCanvas:
    """Canevas de suivi utilisé pour vérifier les événements de roulette."""

    def __init__(self) -> None:
        self.scrolls: list[tuple[int, str]] = []

    def winfo_exists(self) -> bool:
        return True

    def winfo_viewable(self) -> bool:
        return True

    def winfo_rootx(self) -> int:
        return 0

    def winfo_rooty(self) -> int:
        return 0

    def winfo_width(self) -> int:
        return 400

    def winfo_height(self) -> int:
        return 300

    def yview_scroll(self, units: int, what: str) -> None:
        self.scrolls.append((units, what))


class FakeTkCall:
    """Simuler un menu ttk actuellement ouvert et visible."""

    def call(self, *args: str) -> str | int:
        if args[0] == "ttk::combobox::PopdownWindow":
            return ".choice.popdown"
        if args[:2] in (("winfo", "exists"), ("winfo", "ismapped")):
            return 1
        return 0


class FakeOpenChoice:
    """Faux combobox dont le menu déroulant est ouvert."""

    tk = FakeTkCall()

    def winfo_exists(self) -> bool:
        return True


def test_variant_list_filters_language_and_orders_french_then_latest() -> None:
    """La liste trie le français d’abord, puis les éditions récentes."""
    cards: list[Card] = [
        {"id": "en-new", "lang": "en", "released_at": "2026-01-01"},
        {"id": "fr-old", "lang": "fr", "released_at": "1999-01-01"},
        {"id": "fr-new", "lang": "fr", "released_at": "2025-01-01"},
        {"id": "de", "lang": "de", "released_at": "2026-05-01"},
    ]

    assert [_card_id(card) for card in _gui_candidates(cards)] == [
        "fr-new",
        "fr-old",
        "en-new",
    ]
    assert [_card_id(card) for card in _gui_candidates(cards, {"en"})] == ["en-new"]


def test_preview_uri_selects_each_card_face() -> None:
    """L’aperçu demande la bonne face et n’invente pas d’URI hors limites."""
    helper = cast(
        Callable[[Card, int], str | None], dynamic_attribute(gui, "preview_uri")
    )
    card: Card = {
        "card_faces": [
            {"image_uris": {"png": "https://images.example/front.png"}},
            {"image_uris": {"png": "https://images.example/back.png"}},
        ],
    }

    assert helper(card, 0) == "https://images.example/front.png"
    assert helper(card, 1) == "https://images.example/back.png"
    assert helper(card, 2) is None


def test_preview_rgb_composites_transparency_without_palette_mode() -> None:
    """Un PNG palette transparent devient une image RGB blanche sans warning Pillow."""
    helper = cast(Callable[[Image.Image], Image.Image], gui.preview_rgb)
    image = Image.new("P", (1, 1), 0)
    image.info["transparency"] = bytes([0])

    result = helper(image)

    assert result.mode == "RGB"
    assert result.getpixel((0, 0)) == (255, 255, 255)
    result.close()
    image.close()


def test_tk_source_switch_shows_only_the_selected_input_widget() -> None:
    """Les radios decklist/Moxfield basculent réellement les widgets d’entrée."""
    with _hidden_app() as app:
        switch_source = cast(
            Callable[[], None], dynamic_attribute(app, "_switch_source")
        )
        app.mode.set("moxfield")
        switch_source()
        assert app.url_entry.winfo_manager() == "grid"
        assert app.deck_text.winfo_manager() == ""

        app.mode.set("decklist")
        switch_source()
        assert app.deck_text.winfo_manager() == "grid"
        assert app.url_entry.winfo_manager() == ""


def test_preparation_settings_collapse_together_and_keep_their_values() -> None:
    """Le panneau libère de la place pour la grille, puis restaure les réglages."""
    with _hidden_app() as app:
        app.deck_text.insert("1.0", "1 Forest")
        app.include_tokens.set(False)
        app.language_en.set(False)
        app.root.deiconify()
        app.root.update()
        expanded_height = app.preview_canvas.winfo_height()
        # Les boutons de langue, de tokens et de fichier partagent la barre
        # du bouton Préparer. Vérifier la visibilité réelle de ses enfants.
        controls = [
            app.deck_text,
            *app.prepare_button.master.winfo_children(),
        ]
        assert all(widget.winfo_viewable() for widget in controls)

        app.settings_toggle_button.invoke()
        app.root.update()
        assert all(not widget.winfo_viewable() for widget in controls)
        assert app.preview_canvas.winfo_height() > expanded_height
        assert app.preview_search_entry.winfo_viewable()
        assert app.preview_summary.winfo_viewable()
        assert app.settings_toggle_button.winfo_viewable()
        assert app.settings_toggle_button.cget("text") == "Afficher les paramètres"

        app.settings_toggle_button.invoke()
        app.root.update()
        assert all(widget.winfo_viewable() for widget in controls)
        assert app.deck_text.get("1.0", "end-1c") == "1 Forest"
        assert not app.include_tokens.get()
        assert not app.language_en.get()


def test_prepare_collapses_settings_after_validating_the_source() -> None:
    """Le démarrage de la préparation replie les champs après validation."""
    with _hidden_app() as app:
        app.mode.set("moxfield")
        app.moxfield_url.set("https://moxfield.com/decks/public-test")
        prepare = cast(Callable[[], None], dynamic_attribute(app, "prepare"))

        with patch.object(gui.threading, "Thread") as thread_factory:
            prepare()

        thread_factory.assert_called_once()
        assert app.settings_content.winfo_manager() == ""
        assert app.settings_toggle_button.cget("text") == "Afficher les paramètres"


def test_invalid_source_keeps_panel_open_and_preparation_error_reopens_it() -> None:
    """Une source invalide reste éditable et une erreur de préparation la révèle."""
    with _hidden_app() as app:
        app.mode.set("moxfield")
        app.moxfield_url.set("")
        prepare = cast(Callable[[], None], dynamic_attribute(app, "prepare"))
        with patch.object(gui.messagebox, "showerror"):
            prepare()
        assert app.settings_content.winfo_manager() == "grid"

        set_expanded = cast(
            Callable[[bool], None],
            dynamic_attribute(app, "_set_settings_expanded"),
        )
        set_expanded(False)
        events = cast(queue.Queue[object], dynamic_attribute(app, "events"))
        events.put(("prepare_error", "Erreur de test"))
        poll_events = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        with (
            patch.object(gui.messagebox, "showerror"),
            patch.object(app.root, "after"),
        ):
            poll_events()
        assert app.settings_content.winfo_manager() == "grid"


def test_tk_language_controls_never_allow_both_languages_to_be_unchecked() -> None:
    """Le dernier filtre linguistique reste coché et l’interface affiche son message."""
    with _hidden_app() as app:
        change_filter = cast(
            Callable[[tk.BooleanVar], None],
            dynamic_attribute(app, "_language_filter_changed"),
        )
        app.language_fr.set(False)
        change_filter(app.language_fr)
        assert not app.language_fr.get()
        assert app.language_en.get()

        app.language_en.set(False)
        change_filter(app.language_en)
        assert app.language_en.get()
        assert "Au moins une langue" in app.status.get()


def test_tk_language_change_keeps_the_prepared_preview_exportable() -> None:
    """Le filtre modifie le prochain lancement en conservant le visuel chargé."""
    with _hidden_app() as app:
        cards = _virtual_items(1)
        _install_virtual_items(app, cards)
        generation = app.preview_generation
        heading = app.preview_section_headers[0]
        app.language_en.set(False)
        change_filter = cast(
            Callable[[tk.BooleanVar], None],
            dynamic_attribute(app, "_language_filter_changed"),
        )

        change_filter(app.language_en)

        assert not app.language_en.get()
        assert app.prepared
        assert app.preview_generation is generation
        assert app.preview_section_headers[0] == heading
        assert app.prepared_languages == {"fr", "en"}
        assert app.generate_button.instate(["!disabled"])
        assert app.continue_button.instate(["!disabled"])


def test_next_preparation_uses_settings_kept_after_an_earlier_result() -> None:
    """Une préparation terminée ne rétablit pas les réglages pendant son calcul."""
    with _hidden_app() as app:
        source = "https://moxfield.com/decks/next-deck"
        app.mode.set("moxfield")
        app.moxfield_url.set(source)
        app.language_en.set(False)
        app.include_tokens.set(False)

        _install_virtual_items(app, _virtual_items(1), _virtual_items(1, kind="token"))
        assert app.prepared_include_tokens
        assert app.prepared_languages == {"fr", "en"}
        assert not app.include_tokens.get()
        assert not app.language_en.get()
        assert app.moxfield_url.get() == source

        with patch.object(gui.threading, "Thread") as thread:
            app.prepare()
        assert thread.call_args.kwargs["args"] == (source, True, False, {"fr"})


def test_real_combobox_selection_updates_the_current_card_variant() -> None:
    """Choisir une impression dans le widget met à jour la carte préparée."""
    with _hidden_app() as app:
        french: Card = {
            "id": "fr-card",
            "name": "Cosse",
            "lang": "fr",
            "image_uris": {"png": "https://images.example/fr.png"},
        }
        english: Card = {
            "id": "en-card",
            "name": "Birthing Pod",
            "lang": "en",
            "image_uris": {"png": "https://images.example/en.png"},
        }
        item: dict[str, object] = {
            "name": "Birthing Pod",
            "quantity": 1,
            "candidates": [french, english],
            "selected": french,
            "warning": "",
        }
        app.card_items = [item]
        add_tile = cast(
            Callable[[str, dict[str, object], int], None],
            dynamic_attribute(app, "_add_preview_tile"),
        )
        with (
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
        ):
            add_tile("card", item, 0)
            choice = cast(ttk.Combobox, item["choice_widget"])
            choice.current(1)
            choice.event_generate("<<ComboboxSelected>>")
            app.root.update_idletasks()

        selected = cast(Card, item["selected"])
        assert _card_id(selected) == "en-card"
        assert choice.current() == 1


def test_prepare_worker_returns_cards_tokens_and_progress_offline(
    tmp_path: Path,
) -> None:
    """Le worker prépare une carte et son token à partir de données simulées."""
    with _hidden_app() as app:
        events: queue.Queue[object] = queue.Queue()
        app.events = events
        app.api_logger = Mock()
        catalog = Mock()
        catalog.session = requests.Session()
        deck_card: Card = {
            "id": "deck-card",
            "name": "Test Card",
            "oracleName": "Test Card",
            "oracle_id": "deck-oracle",
            "lang": "fr",
            "image_uris": {"png": "https://images.example/card.png"},
        }
        token_card: Card = {
            "id": "goblin-fr",
            "name": "Gobelin",
            "lang": "fr",
            "oracle_id": "goblin-oracle",
            "image_uris": {"png": "https://images.example/token.png"},
        }
        catalog.iter_printings.return_value = [("Test Card", [deck_card], None)]
        def gatherer_printings(name: str, language: str) -> list[Card]:
            if language != "fr":
                return []
            if name == "Test Card":
                return [deck_card]
            return [token_card] if name == "Gobelin" else []

        catalog.printings_for_language.side_effect = gatherer_printings

        def token_relations(
            _catalog: object, _card: Card, _candidates: list[Card]
        ) -> dict[str, Card]:
            return {"gobelin": {"name": "Gobelin", "oracle_id": "goblin-oracle"}}

        def no_scryfall_printings(
            name: str,
            language: str,
            cache_dir: Path,
            session: requests.Session,
            logger: object,
            oracle_id: str | None = None,
            *, tokens_only: bool = False,
        ) -> list[Card]:
            return []

        with (
            patch.object(gui, "CACHE_DIR", tmp_path),
            patch.object(gui.generator, "GathererCatalog", return_value=catalog),
            patch.object(gui.generator, "related_token_refs", token_relations),
            patch.object(
                gui.generator, "scryfall_printings_for_name", no_scryfall_printings
            ),
        ):
            _prepare_worker()(app, "1 Test Card", False, True, {"fr"})

        drained: list[object] = []
        while not events.empty():
            drained.append(events.get_nowait())
        event_tuples = [
            pair for value in drained if (pair := _event_pair(value)) is not None
        ]
        prepared_event = next(
            (value for value in event_tuples if value[0] == "prepared"), None
        )
        assert prepared_event is not None
        result = cast(PreparedResult, prepared_event[1])
        progress: list[object] = [
            value[1] for value in event_tuples if value[0] == "prepare_progress"
        ]

        assert [row["input_name"] for row in result["rows"]] == ["Test Card"]
        assert _card_id(cast(Card, result["cards"][0]["selected"])) == "deck-card"
        assert _card_id(cast(Card, result["tokens"][0]["selected"])) == "goblin-fr"
        assert result["include_tokens"] is True
        assert result["languages"] == ["fr"]
        labels = [str(message) for message in progress]
        assert any("Gatherer 0/1" in label for label in labels)
        assert any("Préparation des cartes 1/1" in label for label in labels)
        assert any("Identification des tokens" in label for label in labels)
        assert any("Préparation des tokens 1/1" in label for label in labels)


def test_prepare_worker_includes_scryfall_manifest_helper_by_related_id(
    tmp_path: Path,
) -> None:
    """Le worker accepte le helper Manifest lié comme combo_piece et prend son image."""
    with _hidden_app() as app:
        events: queue.Queue[object] = queue.Queue()
        app.events = events
        app.api_logger = Mock()
        catalog = Mock()
        catalog.session = requests.Session()
        deck_card: Card = {
            "id": "deck-card",
            "name": "Test Card",
            "oracleName": "Test Card",
            "oracle_id": "deck-oracle",
            "lang": "en",
            "image_uris": {"png": "https://images.example/card.png"},
        }
        manifest_card: Card = {
            "id": "manifest-helper",
            "name": "Manifest",
            "lang": "en",
            "layout": "token",
            "oracle_id": "manifest-oracle",
            "image_uris": {"png": "https://images.example/manifest.png"},
        }
        catalog.iter_printings.return_value = [("Test Card", [deck_card], None)]
        def gatherer_printings(name: str, language: str) -> list[Card]:
            if language != "en":
                return []
            if name == "Test Card":
                return [deck_card]
            return []

        catalog.printings_for_language.side_effect = gatherer_printings

        def no_scryfall_printings(
            name: str,
            language: str,
            cache_dir: Path,
            session: requests.Session,
            logger: object,
            oracle_id: str | None = None,
            *, tokens_only: bool = False,
        ) -> list[Card]:
            return []

        token_reference = {
            "manifest": {
                "name": "Manifest",
                "oracle_id": "manifest",
                "scryfall_id": "manifest-helper",
                "source": "Scryfall",
            }
        }
        with (
            patch.object(gui, "CACHE_DIR", tmp_path),
            patch.object(gui.generator, "GathererCatalog", return_value=catalog),
            patch.object(
                gui.generator, "related_token_refs", return_value=token_reference
            ),
            patch.object(
                gui.generator, "scryfall_card_by_id", return_value=manifest_card
            ),
            patch.object(
                gui.generator, "scryfall_printings_for_name", no_scryfall_printings
            ),
        ):
            _prepare_worker()(app, "1 Test Card", False, True, {"en"})

        drained: list[object] = []
        while not events.empty():
            drained.append(events.get_nowait())
        event_tuples = [
            pair for value in drained if (pair := _event_pair(value)) is not None
        ]
        prepared_event = next(
            (value for value in event_tuples if value[0] == "prepared"), None
        )
        assert prepared_event is not None
        result = cast(PreparedResult, prepared_event[1])
        assert len(result["tokens"]) == 1
        assert result["tokens"][0]["name"] == "Manifest"
        assert _card_id(
            cast(Card, result["tokens"][0]["selected"])
        ) == "manifest-helper"


def test_scroll_handler_scrolls_preview_only_when_pointer_is_inside_canvas() -> None:
    """La roulette au-dessus de l’aperçu agit sur son canevas, jamais à l’extérieur."""

    class FakeCanvas:
        def __init__(self) -> None:
            self.scrolls: list[tuple[int, str]] = []

        def winfo_exists(self) -> bool:
            return True

        def winfo_viewable(self) -> bool:
            return True

        def winfo_rootx(self) -> int:
            return 0

        def winfo_rooty(self) -> int:
            return 0

        def winfo_width(self) -> int:
            return 400

        def winfo_height(self) -> int:
            return 300

        def yview_scroll(self, units: int, what: str) -> None:
            self.scrolls.append((units, what))

    with _hidden_app() as app:
        canvas = FakeCanvas()
        app.preview_canvas = cast(tk.Canvas, canvas)
        app.preview_widgets = {}
        handler = cast(
            Callable[[object], str | None],
            dynamic_attribute(app, "_on_preview_mousewheel"),
        )
        flush = cast(Callable[[], None], dynamic_attribute(app, "_flush_preview_wheel"))
        event = SimpleNamespace(widget=canvas, delta=-120, num=0)
        with patch.object(app.root, "winfo_pointerxy", return_value=(100, 100)):
            with patch.object(app.root, "after", return_value="wheel"):
                assert handler(event) == "break"
        flush()
        assert canvas.scrolls == [(60, "units")]

        canvas.scrolls.clear()
        with patch.object(app.root, "winfo_pointerxy", return_value=(500, 500)):
            assert handler(event) is None
        assert canvas.scrolls == []



def test_scroll_handler_batches_high_resolution_and_linux_wheel_deltas() -> None:
    """Les deltas rapprochés s’additionnent avant le prochain mouvement du canevas."""
    with _hidden_app() as app:
        canvas = FakeScrollCanvas()
        app.preview_canvas = cast(tk.Canvas, canvas)
        handler = cast(
            Callable[[object], str | None],
            dynamic_attribute(app, "_on_preview_mousewheel"),
        )
        flush = cast(Callable[[], None], dynamic_attribute(app, "_flush_preview_wheel"))
        with (
            patch.object(app.root, "winfo_pointerxy", return_value=(100, 100)),
            patch.object(app.root, "after", return_value="wheel") as schedule,
        ):
            for delta in (-30, -30):
                assert (
                    handler(SimpleNamespace(widget=canvas, delta=delta, num=0))
                    == "break"
                )
            assert canvas.scrolls == []
            schedule.assert_called_once()
            flush()
            assert canvas.scrolls == [(30, "units")]
            canvas.scrolls.clear()
            assert handler(SimpleNamespace(widget=canvas, delta=0, num=4)) == "break"
            flush()
            assert handler(SimpleNamespace(widget=canvas, delta=0, num=5)) == "break"
            flush()
        assert canvas.scrolls == [(-60, "units"), (60, "units")]


def test_ui_event_polling_stops_after_its_time_budget() -> None:
    """Une file d’événements ne monopolise pas un passage de la boucle Tk."""
    with _hidden_app() as app:
        events: queue.Queue[tuple[str, int]] = queue.Queue()
        app.events = events
        for index in range(30):
            events.put(("unhandled-test-event", index))
        poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        with (
            patch.object(app.root, "after") as schedule,
            patch("gui.time.perf_counter", side_effect=[0.0, 0.02]),
        ):
            poll()
        assert events.qsize() == 29
        schedule.assert_called_once_with(10, poll)


def _virtual_items(count: int, *, kind: str = "card") -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for index in range(count):
        printing: dict[str, object] = {
            "id": f"printing-{index}",
            "name": f"Test Creature {index}",
            "lang": "fr",
            "type_line": "Creature — Test",
            "image_uris": {"png": f"https://images.example/{index}.png"},
        }
        items.append({
            "name": f"Test Creature {index}",
            "quantity": 1,
            "board": "token" if kind == "token" else "mainboard",
            "selected": printing,
            "candidates": [printing],
            "warning": "",
        })
    return items


def _install_virtual_items(
    app: gui.DeckPrintApp,
    cards: list[dict[str, object]],
    tokens: list[dict[str, object]] | None = None,
) -> None:
    """Installer des cartes synthétiques sans réseau ni téléchargements d’aperçus."""
    result: PreparedResult = {
        "rows": [{"input_name": item["name"], "quantity": 1} for item in cards],
        "cards": cards,
        "tokens": tokens or [],
        "include_tokens": bool(tokens),
        "languages": ["fr", "en"],
        "source": "synthetic test deck",
        "is_url": False,
    }
    with (
        patch.object(app, "_queue_preview"),
        patch.object(app, "_maybe_search_placeholder_editions"),
        patch.object(app, "_append_log"),
        patch.object(app, "_notify_completion_async"),
    ):
        install = cast(
            Callable[[PreparedResult], None],
            dynamic_attribute(app, "_install_preparation"),
        )
        install(result)


def _sync_virtual_tiles_now(app: gui.DeckPrintApp) -> None:
    """Forcer en test la matérialisation de la fenêtre virtualisée courante."""
    with patch.object(gui, "PREVIEW_TILE_BIND_BUDGET_MS", 1000.0):
        sync_tiles = cast(
            Callable[[], None], dynamic_attribute(app, "_sync_virtual_tiles")
        )
        sync_tiles()


def test_virtual_grid_keeps_tk_tile_count_bounded_for_25_100_and_250_cards() -> None:
    """La grille virtualisée conserve un petit pool malgré l’augmentation du deck."""
    with _hidden_app() as app:
        scroll_top = [0]
        # Bound the pool to six rows, regardless of deck size.
        tile_limit = 6 * app.preview_columns.get()
        with (
            patch.object(app.preview_canvas, "winfo_height", return_value=620),
            patch.object(
                app.preview_canvas,
                "canvasy",
                side_effect=partial(_current_scroll_position, position=scroll_top),
            ),
        ):
            for card_count in (25, 100, 250):
                cards = _virtual_items(card_count)
                _install_virtual_items(app, cards)
                highest_pool_size = 0
                for scroll_top[0] in (
                    0,
                    cast(
                        tuple[int, int, int, int],
                        cards[card_count // 2]["virtual_rect"],
                    )[1],
                    cast(tuple[int, int, int, int], cards[-1]["virtual_rect"])[1],
                ):
                    _sync_virtual_tiles_now(app)
                    highest_pool_size = max(
                        highest_pool_size,
                        len(cast(
                            dict[tuple[str, int], dict[str, object]],
                            dynamic_attribute(app, "preview_active_tiles"),
                        )),
                    )
                    active_tiles = cast(
                        dict[tuple[str, int], dict[str, object]],
                        dynamic_attribute(app, "preview_active_tiles"),
                    )
                    assert len(active_tiles) <= tile_limit
                    assert len(app.preview_grid.winfo_children()) <= tile_limit + 4
                assert highest_pool_size <= tile_limit
                tile_pool = cast(
                    list[ttk.Frame], dynamic_attribute(app, "preview_tile_pool")
                )
                active_tiles = cast(
                    dict[tuple[str, int], dict[str, object]],
                    dynamic_attribute(app, "preview_active_tiles"),
                )
                assert len(tile_pool) + len(active_tiles) <= tile_limit


def test_virtual_recycling_preserves_selected_printing_dpi_and_face_mode() -> None:
    """L’édition, les DPI, les exemplaires et les faces restent liés aux données."""
    with _hidden_app() as app:
        cards = _virtual_items(30)
        item = cards[0]
        candidates = [
            {
                "id": f"double-{index}",
                "name": "Two Faced Test",
                "lang": "fr" if index == 0 else "en",
                "type_line": "Creature — Test",
                "card_faces": [
                    {"name": "Front", "image_uris": {"png": f"https://images.example/front-{index}.png"}},
                    {"name": "Back", "image_uris": {"png": f"https://images.example/back-{index}.png"}},
                ],
            }
            for index in range(2)
        ]
        item["name"] = "Two Faced Test"
        item["quantity"] = 2
        item["selected"] = candidates[0]
        item["candidates"] = candidates
        item["copy_printing_ids"] = ["double-0", "double-1"]
        _install_virtual_items(app, cards)
        scroll_top = [0]
        with (
            patch.object(app.preview_canvas, "winfo_height", return_value=620),
            patch.object(
                app.preview_canvas,
                "canvasy",
                side_effect=partial(_current_scroll_position, position=scroll_top),
            ),
        ):
            _sync_virtual_tiles_now(app)
            choice = cast(ttk.Combobox, item["choice_widget"])
            choice.current(1)
            with (
                patch.object(app, "_queue_preview"),
                patch.object(app, "_maybe_search_placeholder_editions"),
            ):
                variant_changed = cast(
                    Callable[[str, int], None],
                    dynamic_attribute(app, "_variant_changed"),
                )
                variant_changed("card", cast(int, item["grid_index"]))
            item["copy_printing_ids"] = ["double-0", "double-1"]
            item["candidate_dpis"] = {0: 300.0, 1: 480.0}
            cast(ttk.Combobox, item["face_mode_widget"]).current(2)
            face_mode_changed = cast(
                Callable[[str, int], None],
                dynamic_attribute(app, "_face_mode_changed"),
            )
            face_mode_changed("card", cast(int, item["grid_index"]))
            scroll_top[0] = 20_000
            _sync_virtual_tiles_now(app)
            assert "choice_widget" not in item
            scroll_top[0] = 0
            _sync_virtual_tiles_now(app)

        assert cast(dict[str, object], item["selected"])["id"] == "double-1"
        assert item["face_mode"] == "face2"
        assert item["copy_printing_ids"] == ["double-0", "double-1"]
        assert "480 dpi" in cast(ttk.Combobox, item["choice_widget"]).get()
        assert cast(ttk.Combobox, item["face_mode_widget"]).current() == 2
        labels = cast(list[ttk.Label], item["image_widgets"])
        assert not labels[0].winfo_manager()
        assert labels[1].winfo_manager()


def test_double_faced_tile_row_fits_every_control() -> None:
    """Une carte à deux faces garde ses boutons entiers sous les deux visuels."""
    with _hidden_app() as app:
        cards = _virtual_items(4)
        item = cards[0]
        printing = {
            "id": "double",
            "name": "Two Faced Test",
            "lang": "fr",
            "type_line": "Creature — Test",
            "card_faces": [
                {"name": "Front", "image_uris": {"png": "https://images.example/f.png"}},
                {"name": "Back", "image_uris": {"png": "https://images.example/b.png"}},
            ],
        }
        item["name"] = "Two Faced Test"
        item["selected"] = printing
        item["candidates"] = [printing]
        item["warning"] = "Édition française introuvable."
        _install_virtual_items(app, cards)
        with (
            patch.object(app.preview_canvas, "winfo_height", return_value=620),
            patch.object(app.preview_canvas, "canvasy", return_value=0),
        ):
            fit = cast(Callable[[], None], dynamic_attribute(app, "_fit_rows_to_tiles"))
            for _ in range(3):
                _sync_virtual_tiles_now(app)
                fit()
            app.root.update_idletasks()

            tile = cast(ttk.Frame, item["tile"])
            window = item["canvas_window"]
            itemcget = cast(
                Callable[[object, str], str],
                dynamic_attribute(app.preview_canvas, "itemcget"),
            )
            shown = int(itemcget(window, "height"))
            assert shown >= tile.winfo_reqheight()
            neighbour = cards[1]
            rect = cast(tuple[int, int, int, int], neighbour["virtual_rect"])
            assert rect[3] == shown


def test_token_quantity_survives_virtual_tile_recycling() -> None:
    """La quantité saisie reste active après sortie puis retour du viewport."""
    with _hidden_app() as app:
        cards = _virtual_items(30)
        tokens = _virtual_items(1, kind="token")
        tokens[0]["name"] = "Goblin"
        _install_virtual_items(app, cards, tokens)
        token_items = cast(
            list[dict[str, object]], dynamic_attribute(app, "token_items")
        )
        token = token_items[0]
        scroll_top = [0]
        with (
            patch.object(app.preview_canvas, "winfo_height", return_value=620),
            patch.object(
                app.preview_canvas,
                "canvasy",
                side_effect=partial(_current_scroll_position, position=scroll_top),
            ),
        ):
            _sync_virtual_tiles_now(app)
            token_y = int(cast(tuple[int, int, int, int], token["virtual_rect"])[1])
            scroll_top[0] = token_y
            _sync_virtual_tiles_now(app)
            cast(tk.StringVar, token["quantity_var"]).set("5")
            update_quantity = cast(
                Callable[[dict[str, object]], None],
                dynamic_attribute(app, "_commit_preview_quantity"),
            )
            update_quantity(token)
            scroll_top[0] = 0
            _sync_virtual_tiles_now(app)
            assert "quantity_var" not in token
            scroll_top[0] = token_y
            _sync_virtual_tiles_now(app)

        assert token["quantity"] == 5
        assert cast(tk.StringVar, token["quantity_var"]).get() == "5"
        assert len(cast(list[str], token["copy_printing_ids"])) == 5
        heading_id = next(
            heading for heading, title in app.preview_section_headers
            if title.startswith("Tokens (")
        )
        itemcget = cast(
            Callable[[object, str], str],
            dynamic_attribute(app.preview_canvas, "itemcget"),
        )
        assert itemcget(heading_id, "text") == "Tokens (5)"


def test_offscreen_preview_bytes_are_rendered_only_when_card_enters_view() -> None:
    """Une miniature reçue hors écran est gardée en modèle puis affichée à l’entrée."""
    with _hidden_app() as app:
        cards = _virtual_items(30)
        _install_virtual_items(app, cards)
        item = cards[-1]
        uri = "https://images.example/29.png"
        image_buffer = io.BytesIO()
        Image.new("RGB", (220, 308), "darkgreen").save(image_buffer, format="PNG")
        thumbnail = image_buffer.getvalue()
        image_path = gui.PREVIEW_DIR / (
            f"{gui.hashlib.sha256(uri.encode()).hexdigest()}.img"
        )
        with (
            patch.object(app, "_append_log"),
            patch.object(gui.ImageTk, "PhotoImage") as photo_factory,
        ):
            show_preview = cast(
                Callable[[str, int, int, str, bytes, None, float], None],
                dynamic_attribute(app, "_show_preview"),
            )
            show_preview(
                "card", cast(int, item["grid_index"]), 0, str(image_path),
                thumbnail, None, 300.0,
            )
            photo_factory.assert_not_called()
        grid_index = cast(int, item["grid_index"])
        assert grid_index not in {
            index for _kind, index in app.preview_widgets
        }
        assert 0 in cast(
            dict[int, tuple[bytes, bytes | None]],
            item["preview_thumbnail_bytes"],
        )
        assert not app.photo_refs

        scroll_top = [int(cast(tuple[int, int, int, int], item["virtual_rect"])[1])]
        with (
            patch.object(app.preview_canvas, "winfo_height", return_value=620),
            patch.object(
                app.preview_canvas,
                "canvasy",
                side_effect=partial(_current_scroll_position, position=scroll_top),
            ),
        ):
            _sync_virtual_tiles_now(app)
        image_widgets = cast(list[ttk.Label], item["image_widgets"])
        assert image_widgets[0].cget("image")
        assert ("card", grid_index, 0) in app.photo_refs


def test_preview_search_caches_names_and_debounces_layout() -> None:
    """La recherche FR/EN réutilise les noms préparés et attend la fin de la saisie."""
    with _hidden_app() as app:
        printing: Card = {
            "id": "search-print",
            "name": "Birthing Pod",
            "lang": "en",
            "image_uris": {"png": "https://images.example/pod.png"},
        }
        item: dict[str, object] = {
            "name": "Birthing Pod",
            "input_name": "Birthing Pod",
            "candidates": [printing],
            "selected": printing,
        }
        refresh_search_cache = cast(
            Callable[[dict[str, object]], None],
            dynamic_attribute(app, "_refresh_item_search_cache"),
        )
        item_matches = cast(
            Callable[[dict[str, object], str], bool],
            dynamic_attribute(app, "_preview_item_matches"),
        )
        normalize = cast(
            Callable[[str], str],
            dynamic_attribute(app, "_normalize_preview_search"),
        )
        printing["printed_name"] = "Cosse de gestation"
        refresh_search_cache(item)
        assert item_matches(item, normalize("Cosse"))
        assert item_matches(item, normalize("Birthing"))

        new_printing: Card = {
            "id": "search-print-fr",
            "name": "Cosse de gestation",
            "lang": "fr",
            "image_uris": {"png": "https://images.example/pod-fr.png"},
        }
        cast(list[Card], item["candidates"]).append(new_printing)
        refresh_search_cache(item)
        assert item_matches(item, normalize("Cosse"))

        with (
            patch.object(
                app.root, "after", side_effect=["search-1", "search-2"]
            ) as schedule,
            patch.object(app.root, "after_cancel") as cancel,
            patch.object(app, "_relayout_preview_grid") as relayout,
        ):
            on_search_changed = cast(
                Callable[..., None],
                dynamic_attribute(app, "_on_preview_search_changed"),
            )
            apply_search = dynamic_attribute(app, "_apply_preview_search")
            on_search_changed()
            on_search_changed()
            schedule.assert_any_call(100, apply_search)
            assert schedule.call_count == 2
            cancel.assert_called_once_with("search-1")
            relayout.assert_not_called()


def test_preview_thumbnail_rendering_stays_small_and_keeps_source_unchanged(
    tmp_path: Path,
) -> None:
    """Le worker produit les deux tailles écran sans toucher à l’image originale."""
    source = tmp_path / "card.png"
    Image.new("RGBA", (900, 1300), (40, 120, 80, 190)).save(source)
    original_bytes = source.read_bytes()
    render = cast(
        Callable[[Path, bool], tuple[float, bytes, bytes | None]],
        dynamic_attribute(gui, "render_preview_thumbnails"),
    )

    dpi, standard, paired = render(source, True)

    with Image.open(io.BytesIO(standard)) as image:
        assert image.width <= 220 and image.height <= 308
        standard_size = image.size
    assert paired is not None
    with Image.open(io.BytesIO(paired)) as image:
        assert image.width <= 198 and image.height <= 278
        assert image.width < standard_size[0]
    assert dpi > 0
    assert source.read_bytes() == original_bytes
    with _hidden_app() as app:
        photo = gui.ImageTk.PhotoImage(data=standard, master=app.root)
        assert photo.width() <= 220 and photo.height() <= 308

@pytest.mark.parametrize("french_unavailable", ["no printing", "watermark"])
def test_preparation_falls_back_to_other_language_only_when_requested_has_no_image(
    tmp_path: Path, french_unavailable: str,
) -> None:
    """Le filtre FR accepte une image EN seulement si aucune source ne fournit du FR."""
    with _hidden_app() as app:
        events: queue.Queue[object] = queue.Queue()
        app.events = events
        session = requests.Session()
        catalog = SimpleNamespace(
            session=session, _request_session=Mock(return_value=session)
        )
        english: Card = {
            "id": "english-print",
            "name": "Test Card",
            "lang": "en",
            "image_uris": {"png": "https://images.example/en.png"},
        }
        searched_languages: list[str] = []

        catalog.iter_printings = Mock(return_value=[("Test Card", [], None)])
        catalog.printings_for_language = Mock(return_value=[])

        def no_gatherer_printings(_catalog: object, _name: str) -> list[Card]:
            return []

        def scryfall_printings(
            name: str,
            language: str,
            cache_dir: Path,
            session: requests.Session,
            logger: object,
            oracle_id: str | None = None,
        ) -> list[Card]:
            searched_languages.append(language)
            if language == "en":
                return [english]
            if french_unavailable == "watermark":
                return [cast(Card, {
                    "id": "watermark", "name": "Test Card", "lang": "fr",
                    "image_status": "placeholder",
                    "image_uris": {"png": "https://images.example/watermark.png"},
                })]
            return []

        with (
            patch.object(gui, "CACHE_DIR", tmp_path),
            patch.object(gui.generator, "GathererCatalog", return_value=catalog),
            patch.object(gui.generator, "printings_for_name", no_gatherer_printings),
            patch.object(
                gui.generator, "scryfall_printings_for_name", scryfall_printings
            ),
        ):
            _prepare_worker()(app, "1 Test Card", False, False, {"fr"})

        event_tuples = [
            pair
            for value in list(events.queue)
            if (pair := _event_pair(value)) is not None
        ]
        prepared_event = next(
            (value for value in event_tuples if value[0] == "prepared"), None
        )
        assert prepared_event is not None
        result = cast(PreparedResult, prepared_event[1])
        item = result["cards"][0]

        assert searched_languages == ["fr", "en"]
        assert _card_id(cast(Card, item["selected"])) == "english-print"
        assert item["candidates"] == [english]
        assert item["localized_placeholder_seen"] is (french_unavailable == "watermark")
        assert "Aucune image dans les langues demandées" in str(item["warning"])
        assert result["tokens"] == []


def test_generate_builds_cli_command_from_current_prepared_choices(
    tmp_path: Path,
) -> None:
    """Le bouton PDF sérialise les choix préparés et lance le bon profil de langue."""
    with _hidden_app() as app:
        app.prepared = True
        app.prepared_include_tokens = True
        app.prepared_languages = frozenset({"fr", "en"})
        # Les champs contiennent déjà les options du prochain deck.
        app.mode.set("moxfield")
        app.moxfield_url.set("https://moxfield.com/decks/next-deck")
        app.include_tokens.set(False)
        app.language_en.set(False)
        app.output_dir.set(str(tmp_path / "output"))
        app.rows = [{"input_name": "Test Card", "quantity": 1}]
        app.card_items = [{
            "selected": {"id": "printing-1"},
            "quantity": 3,
            "copy_printing_ids": ["printing-1", "printing-2", "printing-1"],
        }]
        app.token_items = [{
            "name": "Treasure",
            "selected": {"id": "token-fr", "oracle_id": "token-oracle"},
            "printing": {"id": "original-token", "oracle_id": "token-oracle"},
            "oracle_id": "token-oracle",
            "grid_index": 0,
            "quantity": 2,
            "copy_printing_ids": ["token-fr", "token-en"],
        }]
        started: list[tuple[object, tuple[object, ...]]] = []

        class CapturedThread:
            """Capturer la commande sans lancer de processus externe."""

            def __init__(
                self,
                *,
                target: object,
                args: tuple[object, ...],
                daemon: bool,
                kwargs: dict[str, object] | None = None,
            ) -> None:
                self.target = target
                self.args = args
                self.kwargs = kwargs
                self.daemon = daemon

            def start(self) -> None:
                started.append((self.target, self.args))

        with (
            patch.object(gui.threading, "Thread", CapturedThread),
            patch.object(gui, "CACHE_DIR", tmp_path / "cache"),
        ):
            app.generate()

        assert len(started) == 1
        command = cast(list[str], started[0][1][0])
        inputs = cast(tuple[tuple[Path, str], ...], started[0][1][2])
        assert not any(path.exists() for path, _ in inputs)
        run = cast(Callable[..., None], started[0][0])
        process = Mock(stdout=[], wait=Mock(return_value=0))
        with patch.object(gui.subprocess, "Popen", return_value=process):
            run(*started[0][1])
        assert "--prepared-deck" in command
        assert "--selections" in command
        assert "--include-tokens" in command
        assert command[command.index("--languages") + 1] == "en,fr"
        assert "--calibration" not in command
        assert app.last_pdf is None
        prepared = gui.json.loads(
            (tmp_path / "cache" / "gui_prepared_deck.json").read_text(encoding="utf-8")
        )
        assert [token["name"] for token in prepared["tokens"]] == ["Treasure"]
        assert prepared["tokens"][0]["printing"] == {
            "id": "original-token", "oracle_id": "token-oracle",
        }
        assert (tmp_path / "cache" / "gui_selections.json").is_file()
        selections = gui.json.loads(
            (tmp_path / "cache" / "gui_selections.json").read_text(encoding="utf-8")
        )
        assert selections["card_copies"] == {
            "0": ["printing-1", "printing-2", "printing-1"]
        }
        assert selections["token_copies"] == {
            "token-oracle": ["token-fr", "token-en"]
        }
        assert selections["token_quantities"] == {"token-oracle": 2}


def test_copy_printing_ids_preserve_choices_and_seed_new_copies() -> None:
    """Augmenter une quantité garde l’existant et initialise les nouvelles copies."""
    resize = cast(
        Callable[[list[str], str | None, int], list[str]], gui.copy_printing_ids
    )

    assert resize(["fr", "en"], "fr", 4) == ["fr", "en", "fr", "fr"]
    assert resize(["fr", "en", "alt"], "fr", 2) == ["fr", "en"]
    assert resize([], "fr", 1) == ["fr"]


def test_token_quantity_updates_copies_and_preview_section_count() -> None:
    """Le contrôle token met à jour son nombre imprimé et le titre de section."""
    with _hidden_app() as app:
        token = _virtual_items(1, kind="token")[0]
        token["name"] = "Treasure"
        token["copy_printing_ids"] = ["treasure-fr"]
        printing = cast(dict[str, object], token["selected"])
        printing["id"] = "treasure-fr"
        _install_virtual_items(app, [], [token])
        with patch.object(app, "_queue_preview"):
            _sync_virtual_tiles_now(app)
        cast(tk.StringVar, token["quantity_var"]).set("4")
        heading = app.preview_section_headers[0][0]

        update_quantity = cast(
            Callable[[dict[str, object]], None],
            dynamic_attribute(app, "_commit_preview_quantity"),
        )
        update_quantity(token)

        token_items = cast(
            list[dict[str, object]], dynamic_attribute(app, "token_items")
        )
        assert token_items[0]["quantity"] == 4
        assert token_items[0]["copy_printing_ids"] == [
            "treasure-fr", "treasure-fr", "treasure-fr", "treasure-fr"
        ]
        itemcget = cast(
            Callable[[object, str], str],
            dynamic_attribute(app.preview_canvas, "itemcget"),
        )
        assert itemcget(heading, "text") == "Tokens (4)"
        assert "4 avec jetons" in app.preview_summary.cget("text")


def test_copy_edition_popup_commits_independent_printings() -> None:
    """La fenêtre permet de choisir une édition différente pour chaque copie."""
    with _hidden_app() as app:
        candidates: list[Card] = [
            {"id": "printing-fr", "lang": "fr", "image_uris": {"png": "https://images.example/fr.png"}},
            {"id": "printing-en", "lang": "en", "image_uris": {"png": "https://images.example/en.png"}},
        ]
        choice = ttk.Combobox(app.root, values=["first", "second"], state="readonly")
        choice.current(0)
        item: dict[str, object] = {
            "name": "Test Card",
            "quantity": 2,
            "grid_index": 0,
            "candidates": candidates,
            "selected": candidates[0],
            "choice_widget": choice,
            "copy_printing_ids": ["printing-fr", "printing-fr"],
        }
        app.card_items = [item]
        app.token_items = []

        with (
            patch.object(app, "_variant_changed") as variant_changed,
            patch.object(app, "_download_preview_file", return_value=True),
        ):
            open_popup = cast(
                Callable[[str, int], None],
                dynamic_attribute(app, "_open_copy_editions"),
            )
            queue_popup_preview = cast(
                Callable[[int], None],
                dynamic_attribute(app, "_queue_copy_popup_preview"),
            )
            close_popup = cast(
                Callable[[bool], None], dynamic_attribute(app, "_close_copy_popup")
            )
            open_popup("card", 0)
            state = cast(
                dict[str, object] | None,
                dynamic_attribute(app, "copy_popup_state"),
            )
            assert state is not None
            rows = cast(list[dict[str, object]], state["rows"])
            cast(ttk.Combobox, rows[1]["choice"]).current(1)
            queue_popup_preview(1)
            close_popup(True)

        assert item["copy_printing_ids"] == ["printing-fr", "printing-en"]
        assert choice.current() == 0
        # The first copy keeps its edition: the card's notes and previews stay.
        variant_changed.assert_not_called()


def test_scroll_over_open_variant_menu_is_not_forwarded_to_preview() -> None:
    """Quand une liste est ouverte, le défilement reste réservé à cette liste."""

    with _hidden_app() as app:
        canvas = FakeScrollCanvas()
        app.preview_canvas = cast(tk.Canvas, canvas)
        app.preview_widgets = {("card", 0): ([], cast(ttk.Combobox, FakeOpenChoice()))}
        app.open_variant_choice = cast(ttk.Combobox, FakeOpenChoice())
        handler = cast(
            Callable[[object], str | None],
            dynamic_attribute(app, "_on_preview_mousewheel"),
        )

        result = handler(SimpleNamespace(widget=canvas, delta=-120, num=0))

    assert result is None
    assert canvas.scrolls == []




@pytest.mark.parametrize("code, report_pdf", [(0, False), (1, True), (0, True)])
def test_export_opens_only_the_pdf_reported_by_the_current_process(
    tmp_path: Path, code: int, report_pdf: bool,
) -> None:
    """Confirmer le succès par le chemin annoncé et le code du processus."""
    previous = tmp_path / "deck-a4.pdf"
    current = tmp_path / "deck-a4-1.pdf"
    previous.touch()
    current.touch()
    with _hidden_app() as app:
        app.last_pdf = previous
        app.open_pdf_button.configure(state="disabled")
        app.open_folder_button.configure(state="disabled")
        run = cast(
            Callable[[list[str], dict[str, str]], None],
            dynamic_attribute(app, "_run_process"),
        )
        poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        lines = [f"[PDF_PATH] {current}\n"] if report_pdf else ["Aucun export\n"]
        process = Mock(stdout=lines, wait=Mock(return_value=code))

        with (
            patch.object(gui.subprocess, "Popen", return_value=process),
            patch.object(app, "_notify_completion_async") as notify,
            patch.object(app, "_open_pdf") as open_pdf,
            patch("gui.time.perf_counter", return_value=0.0),
        ):
            run(["prototype.py"], {})
            poll()

        if code == 0 and report_pdf:
            assert app.last_pdf == current
            assert not app.open_pdf_button.instate(["disabled"])
            assert not app.open_folder_button.instate(["disabled"])
            notify.assert_called_once()
            open_pdf.assert_called_once_with()
        else:
            assert app.last_pdf is None
            assert app.open_pdf_button.instate(["disabled"])
            assert app.open_folder_button.instate(["disabled"])
            notify.assert_not_called()
            open_pdf.assert_not_called()


def test_late_preview_events_are_ignored_after_installing_another_deck() -> None:
    """Ignorer les miniatures et erreurs associées à un ancien deck."""
    with _hidden_app() as app:
        _install_virtual_items(app, _virtual_items(3))
        old_generation = app.preview_generation
        new_cards = _virtual_items(1)
        _install_virtual_items(app, new_cards)
        assert old_generation is not app.preview_generation
        poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
        events: queue.Queue[tuple[str, object]] = queue.Queue()
        app.events = events
        events.put(("preview_ready", (old_generation, "card", 2, 0, None, None)))
        events.put(("preview_error", (
            old_generation, "card", 0, 0,
            "https://images.example/0.png", "Ancienne erreur",
        )))
        events.put(("scryfall_printings_ready", (
            old_generation, "card", 0, "printing-0", (), {"fr", "en"},
        )))
        events.put(("log", "Événement suivant"))

        with (
            patch.object(app.root, "after") as schedule,
            patch.object(app, "_show_preview") as preview,
            patch.object(app, "_add_scryfall_printings") as printings,
            patch.object(app, "_append_log") as log,
            patch("gui.time.perf_counter", return_value=0.0),
        ):
            poll()

        preview.assert_not_called()
        printings.assert_not_called()
        log.assert_called_once_with("Événement suivant")
        assert not new_cards[0].get("preview_errors")
        schedule.assert_called_once_with(100, poll)


def test_missing_card_shows_404_without_replacing_a_known_printing() -> None:
    with _hidden_app() as app:
        missing, known = _virtual_items(2)
        missing.update(selected=None, candidates=[], warning="Aucun visuel FR ou EN.")
        known["preview_errors"] = {0: "Échec de téléchargement"}
        with patch.object(app, "_maybe_search_placeholder_editions"):
            _install_virtual_items(app, [missing, known])
            _sync_virtual_tiles_now(app)
        missing_label, = cast(list[ttk.Label], missing["image_widgets"])
        known_label, = cast(list[ttk.Label], known["image_widgets"])
        assert str(app.missing_card_preview) in str(missing_label.cget("image"))
        assert cast(ttk.Entry, missing["name_entry"]).get() == missing["name"]
        assert missing["selected"] is None and missing["candidates"] == []
        assert not known_label.cget("image")
        assert known_label.cget("text") == "Aperçu indisponible"



def test_dark_theme_switch_preserves_prepared_items_and_controls() -> None:
    with _hidden_app() as app:
        item, = _virtual_items(1)
        item["quantity"] = 2
        _install_virtual_items(app, [item])
        app.preview_search_text.set(str(item["name"]))
        app.deck_text.insert("1.0", "2 Forest")
        with (
            patch.object(app, "_queue_preview"),
            patch.object(app, "_maybe_search_placeholder_editions"),
        ):
            _sync_virtual_tiles_now(app)
            picker = cast(gui.EditionPicker, item["choice_widget"])
            style = ttk.Style(app.root)
            original = app.ui_colors.copy()
            selection = item["selected"]
            copies = item["copy_printing_ids"]
            dark_icon = str(app.prepare_button.cget("image"))
            dark_tag = str(app.preview_type_buttons["Créatures"].cget("image"))
            placeholder = str(app.missing_card_preview)

            for _ in range(2):
                app.theme_button.invoke()
                assert not app.dark_mode
                assert app.theme_button.cget("text") == "Mode sombre"
                light = app.ui_colors
                assert picker.palette is light
                assert light["surface"] != original["surface"]
                assert app.deck_text.cget("background") == light["surface"]
                assert app.log.cget("background") == light["surface_alt"]
                assert app.preview_canvas.cget("background") == light["surface_alt"]
                assert style.lookup("Treeview", "fieldbackground") == light["surface"]
                assert str(app.prepare_button.cget("image")) != dark_icon
                tag = app.preview_type_buttons["Créatures"]
                assert str(tag.cget("image")) != dark_tag

                app.theme_button.invoke()
                assert app.dark_mode and app.ui_colors == original
                assert app.theme_button.cget("text") == "Mode clair"
                assert style.theme_use() == "phyrexian-duplicator-phyrexian-dark"

            assert item["selected"] is selection and item["copy_printing_ids"] is copies
            assert picker.current() == 0
            assert app.deck_text.get("1.0", "end-1c") == "2 Forest"
            assert app.preview_search_text.get() == item["name"]
            assert str(app.missing_card_preview) == placeholder


def test_palette_switch_toggles_classic_and_phyrexian_in_both_modes() -> None:
    """La palette alterne Phyrexian et Classique sans changer le mode clair/sombre."""
    with _hidden_app() as app:
        style = ttk.Style(app.root)
        phyrexian_icon = str(app.palette_button.cget("image"))

        app.palette_button.invoke()
        assert app.palette == "classic" and app.dark_mode
        assert app.ui_colors == gui.CLASSIC_DARK_COLORS
        assert app.palette_button.cget("text") == "Mode Phyrexian"
        assert style.theme_use() == "phyrexian-duplicator-classic-dark"
        accent = style.lookup("Accent.TButton", "background")
        assert accent == gui.CLASSIC_DARK_COLORS["accent"]
        assert app.deck_text.cget("background") == gui.CLASSIC_DARK_COLORS["surface"]
        assert str(app.palette_button.cget("image")) != phyrexian_icon

        app.theme_button.invoke()
        assert app.palette == "classic" and not app.dark_mode
        assert app.ui_colors == gui.CLASSIC_LIGHT_COLORS
        assert style.theme_use() == "phyrexian-duplicator-classic-light"

        app.palette_button.invoke()
        assert app.palette == "phyrexian" and not app.dark_mode
        assert app.ui_colors == gui.PHYREXIAN_LIGHT_COLORS
        assert app.palette_button.cget("text") == "Mode classique"
        accent = style.lookup("Accent.TButton", "background")
        assert accent == gui.PHYREXIAN_LIGHT_COLORS["accent"]
