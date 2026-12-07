from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from pathlib import Path
from typing import NotRequired, TypedDict, cast
from unittest.mock import Mock, patch

import gatherer
import gui
from tests.support import dynamic_attribute, set_dynamic_attribute


class Printing(TypedDict):
    id: str
    name: str
    lang: str
    released_at: str
    image_uris: dict[str, str]
    scryfall_uri: NotRequired[str]
    layout: NotRequired[str]
    oracle_id: NotRequired[str]


class ChoiceWidget:
    """Small stand-in for the combobox state touched by edition merging."""

    def __init__(self) -> None:
        self.values: list[str] = []
        self.selected_index = -1

    def configure(self, *, values: list[str]) -> None:
        self.values = values

    def current(self, index: int | None = None) -> int:
        if index is not None:
            self.selected_index = index
        return self.selected_index


class PreviewItem(TypedDict):
    name: str
    kind: str
    grid_index: int
    candidates: list[Printing]
    selected: Printing
    choice_widget: ChoiceWidget
    placeholder_generation: object
    placeholder_search_state: str
    dpi_scan_started: bool


def _printing(card_id: str, language: str, provider: str = "gatherer") -> Printing:
    card: Printing = {
        "id": card_id,
        "name": "Corpse Dance",
        "lang": language,
        "released_at": "2020-01-01",
        "image_uris": {"png": f"https://{provider}.example/{card_id}.png"},
    }
    if provider == "scryfall":
        card["scryfall_uri"] = f"https://scryfall.com/card/{card_id}"
    return card


is_placeholder = cast(
    Callable[[dict[str, object]], bool],
    dynamic_attribute(gatherer, "is_localized_placeholder"),
)


def _run_worker(app: gui.DeckPrintApp, *args: object) -> None:
    worker = cast(
        Callable[..., None], dynamic_attribute(app, "_placeholder_editions_worker")
    )
    worker(*args)


def _no_op(_item: object) -> None:
    """Remplacer les rafraîchissements Tk sans déclencher de fenêtre dans ce test."""


def _merge_results(
    app: gui.DeckPrintApp,
    *args: object,
) -> None:
    merge = cast(
        Callable[..., None], dynamic_attribute(app, "_add_placeholder_editions")
    )
    merge(*args)


def test_detects_only_french_scryfall_placeholders() -> None:
    """Le watermark ciblé est le placeholder français, pas une image normale."""
    assert is_placeholder({"lang": "fr", "image_status": "placeholder"})
    assert not is_placeholder({"lang": "en", "image_status": "placeholder"})
    assert not is_placeholder({"lang": "fr", "image_status": "highres_scan"})
    assert not is_placeholder({"lang": "fr", "image_status": "gatherer"})


def test_placeholder_worker_searches_both_languages_and_sources() -> None:
    """Un placeholder déclenche des recherches FR et EN chez les deux fournisseurs."""
    app = object.__new__(gui.DeckPrintApp)
    events: queue.Queue[object] = queue.Queue()
    app.events = events
    app.api_logger = Mock()
    app.fallback_catalog = None
    app.fallback_catalog_lock = threading.Lock()
    catalog = Mock()
    catalog.session = object()
    gatherer_printings = [_printing("g-fr", "fr"), _printing("g-en", "en")]
    requested_languages: list[str] = []

    def scryfall_search(
        name: str,
        language: str,
        cache_dir: Path,
        session: object,
        logger: object,
        oracle_id: str | None = None,
        *, tokens_only: bool = False,
    ) -> list[Printing]:
        requested_languages.append(language)
        return [_printing(f"sf-{language}", language, "scryfall")]

    with (
        patch.object(gui.generator, "GathererCatalog", return_value=catalog),
        patch.object(
            gui.generator, "printings_for_name", return_value=gatherer_printings
        ),
        patch.object(gui.generator, "scryfall_printings_for_name", scryfall_search),
    ):
        generation = object()
        _run_worker(app, "card", 3, generation, "Corpse Dance", "oracle-id")

    event, raw_result = cast(tuple[str, object], events.get_nowait())
    result = cast(tuple[object, ...], raw_result)
    assert event == "placeholder_editions_ready"
    assert result[0:3] == ("card", 3, generation)
    assert set(requested_languages) == {"fr", "en"}
    assert {card["id"] for card in cast(list[Printing], result[3])} == {"g-fr", "g-en"}
    assert {card["id"] for card in cast(list[Printing], result[4])} == {
        "sf-fr",
        "sf-en",
    }
    assert result[5:] == ("", "")


def test_token_placeholder_worker_rejects_non_token_scryfall_hits() -> None:
    """Le résultat Scryfall d’un token ignore les cartes ordinaires de même nom."""
    app = object.__new__(gui.DeckPrintApp)
    events: queue.Queue[object] = queue.Queue()
    set_dynamic_attribute(app, "events", events)
    set_dynamic_attribute(app, "api_logger", Mock())
    catalog = Mock()
    catalog.session = object()

    def scryfall_search(
        name: str,
        language: str,
        cache_dir: Path,
        session: object,
        logger: object,
        oracle_id: str | None = None,
        *, tokens_only: bool = False,
    ) -> list[Printing]:
        assert tokens_only
        token = _printing(f"token-{language}", language, "scryfall")
        token.update({"layout": "token", "oracle_id": "token-oracle"})
        unrelated = _printing(f"regular-{language}", language, "scryfall")
        unrelated.update({"layout": "normal", "oracle_id": "token-oracle"})
        return [token, unrelated]

    with (
        patch.object(gui.generator, "GathererCatalog", return_value=catalog),
        patch.object(gui.generator, "printings_for_name", return_value=[]),
        patch.object(gui.generator, "scryfall_printings_for_name", scryfall_search),
    ):
        _run_worker(app, "token", 0, object(), "Goblin", "token-oracle")

    _, raw_result = cast(tuple[str, object], events.get_nowait())
    result = cast(tuple[object, ...], raw_result)
    assert {card["id"] for card in cast(list[Printing], result[4])} == {
        "token-fr",
        "token-en",
    }


def test_merging_placeholder_results_keeps_selection_and_skips_duplicate_ids() -> None:
    """L’ajout de variantes conserve le choix courant et déduplique les impressions."""
    selected = _printing("selected-placeholder", "fr", "scryfall")
    existing = _printing("already-present", "fr", "gatherer")
    generation = object()
    item: PreviewItem = {
        "name": "Corpse Dance",
        "kind": "card",
        "grid_index": 0,
        "candidates": [selected, existing],
        "selected": selected,
        "choice_widget": ChoiceWidget(),
        "placeholder_generation": generation,
        "placeholder_search_state": "running",
        "dpi_scan_started": False,
    }
    app = object.__new__(gui.DeckPrintApp)
    set_dynamic_attribute(app, "card_items", [item])
    set_dynamic_attribute(app, "token_items", [])
    set_dynamic_attribute(app, "_refresh_copy_controls", _no_op)
    set_dynamic_attribute(app, "_apply_dpi_highlights", _no_op)
    logs: list[str] = []
    set_dynamic_attribute(app, "_append_log", logs.append)

    gatherer_printings = [existing, _printing("gatherer-en", "en")]
    scryfall_printings = [
        _printing("scryfall-fr", "fr", "scryfall"),
        _printing("gatherer-en", "en", "scryfall"),
    ]
    _merge_results(
        app,
        "card",
        0,
        generation,
        gatherer_printings,
        scryfall_printings,
        "",
        "",
    )

    ids = [card["id"] for card in item["candidates"]]
    assert ids.count("already-present") == 1
    assert ids.count("gatherer-en") == 1
    assert "scryfall-fr" in ids
    assert item["selected"] is selected
    selected_index = item["choice_widget"].current()
    assert item["candidates"][selected_index]["id"] == "selected-placeholder"
    assert item["placeholder_search_state"] == "complete"
    assert logs and "1 Gatherer, 1 Scryfall" in logs[-1]



def test_token_edition_enrichment_preserves_exact_identity() -> None:
    """Un jeton homonyme d’une autre couleur ne devient pas une édition du jeton."""
    selected = _printing("selected-blue", "en", "scryfall")
    selected.update({"name": "Bird", "layout": "token", "oracle_id": "blue-oracle"})
    reference = dict(
        selected, colors=["U"], power="1", toughness="1",
        oracle_text="Flying", type_line="Token Creature — Bird",
    )
    good_scryfall = dict(selected, id="scryfall-blue-fr", lang="fr")
    wrong_scryfall = dict(selected, id="scryfall-white", oracle_id="white-oracle")
    gatherer_printing = dict(
        _printing("gatherer-blue", "en"), name="Bird", isToken=True,
        gatherer_uri="https://gatherer.example/blue", colors=["U"], power="1",
        toughness="1", oracleText="Flying", oracleTypeLine="Token Creature — Bird",
    )
    wrong_gatherer = dict(gatherer_printing, id="gatherer-white", colors=["W"])
    generation = object()
    choice = ChoiceWidget()
    token: dict[str, object] = {
        "name": "Bird", "kind": "token", "grid_index": 0, "printing": reference,
        "candidates": [selected], "selected": selected, "choice_widget": choice,
        "placeholder_generation": generation, "placeholder_search_state": "running",
    }
    app = object.__new__(gui.DeckPrintApp)
    set_dynamic_attribute(app, "token_items", [token])
    set_dynamic_attribute(app, "_refresh_copy_controls", _no_op)
    set_dynamic_attribute(app, "_apply_dpi_highlights", _no_op)
    set_dynamic_attribute(app, "_append_log", _no_op)

    _merge_results(
        app, "token", 0, generation, [wrong_gatherer, gatherer_printing],
        [wrong_scryfall, good_scryfall], "", "",
    )

    candidates = cast(list[Printing], token["candidates"])
    assert {card["id"] for card in candidates} == {
        "selected-blue", "gatherer-blue", "scryfall-blue-fr",
    }
    assert candidates[choice.current()] is selected
