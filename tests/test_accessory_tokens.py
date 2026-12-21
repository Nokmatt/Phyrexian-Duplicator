from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch

import pytest
import requests

import gatherer
import gui
from tests.support import dynamic_attribute
from tests.test_scryfall_behaviors import FakeScryfallResponse

Card = dict[str, object]
EXPERIENCE_ORACLE = "36403fd7-dad1-4c98-b52b-1150d9d566e5"


@pytest.mark.parametrize(
    ("source_name", "aid_name", "aid_layout"),
    [
        ("Meren of Clan Nel Toth", "Experience", "normal"),
        ("Palace Jailer", "The Monarch", "token"),
        ("Chthonian Nightmare", "Energy Reserve", "token"),
    ],
)
def test_localized_card_recovers_auxiliary_cards_from_english_metadata(
    tmp_path: Path, source_name: str, aid_name: str, aid_layout: str
) -> None:
    """Les objets FR omettent les relations vers leurs aides de jeu."""
    catalog = gatherer.GathererCatalog(tmp_path)
    relation = cast(Callable[[Card, list[Card]], dict[str, Card]],
                    dynamic_attribute(catalog, "related_token_refs"))
    resolve = cast(Callable[[list[Card], Callable[[str], Card]], list[Card]],
                   dynamic_attribute(gatherer, "resolve_token_refs"))
    localized: Card = {
        "name": source_name,
        "lang": "fr",
        "scryfall_uri": "https://scryfall.com/card/example/1/fr/source",
    }
    linked: Card = {
        "id": "aid-print",
        "name": aid_name,
        "layout": aid_layout,
        "set_type": "token",
        "oracle_id": "aid-oracle",
    }
    english = {
        "all_parts": [
            {"component": "combo_piece", "name": aid_name, "type_line": "Card",
             "id": "aid-print"},
            {"component": "combo_piece", "name": "Other Card", "type_line": "Card",
             "id": "ordinary-print"},
        ],
    }
    printings: dict[str, Card] = {
        "aid-print": linked,
        "ordinary-print": {"layout": "normal", "set_type": "commander"},
    }
    with patch.object(
        gatherer, "scryfall_printings_for_name", return_value=[english]
    ) as search:
        refs = relation(localized, [localized])
        tokens = resolve(list(refs.values()), printings.__getitem__)

    assert search.call_count == 1
    assert search.call_args.args[:2] == (source_name, "en")
    assert [token["printing"] for token in tokens] == [linked]


def test_relationships_are_taken_from_all_loaded_editions(tmp_path: Path) -> None:
    """Conserve les relations d’une édition même si le visuel sélectionné en diffère."""
    catalog = gatherer.GathererCatalog(tmp_path)
    relation = cast(Callable[[Card, list[Card]], dict[str, Card]],
                    dynamic_attribute(catalog, "related_token_refs"))
    selected: Card = {"name": "Example", "lang": "fr", "relatedCardInstances": [
        {"instanceName": "Clue", "resourceId": "clue", "isToken": True},
    ]}
    candidates: list[Card] = [{
        "name": "Example", "lang": "en", "scryfall_uri": "https://scryfall.com/card/example/1/example",
        "all_parts": [{"component": "combo_piece", "name": "Poison Counter",
                       "id": "counter", "type_line": "Card"}],
    }, {
        "name": "Example", "lang": "en", "scryfall_uri": "https://scryfall.com/card/example/2/example",
        "all_parts": [{"component": "token", "name": "Food", "id": "food"}],
    }]
    with patch.object(gatherer, "scryfall_printings_for_name") as search:
        refs = relation(selected, candidates)

    assert set(refs) == {"clue", "poison counter", "food"}
    search.assert_not_called()


def test_token_search_refreshes_old_negative_result_for_normal_layout_aid(
    tmp_path: Path,
) -> None:
    """Un cache vide écrit avant le correctif ne masque plus l’aide de jeu."""
    previous_key = hashlib.sha256(
        f"oracle:{EXPERIENCE_ORACLE}/en/tokens-with-extras".encode()
    ).hexdigest()
    directory = tmp_path / "scryfall"
    directory.mkdir()
    (directory / f"search-{previous_key}.json").write_text(
        '{"cards": []}', encoding="utf-8"
    )
    auxiliary = {
        "name": "Experience", "layout": "normal", "set_type": "token",
        "lang": "en", "id": "experience", "oracle_id": EXPERIENCE_ORACLE,
    }
    ordinary = {**auxiliary, "id": "not-a-token", "set_type": "commander"}
    response = FakeScryfallResponse({"data": [auxiliary, ordinary], "has_more": False})
    search = cast(Callable[..., list[Card]],
                  dynamic_attribute(gatherer, "scryfall_printings_for_name"))
    with (
        requests.Session() as session,
        patch.object(session, "get", return_value=response) as http,
    ):
        for _ in range(2):
            assert search(
                "Experience", "en", tmp_path, session, oracle_id=EXPERIENCE_ORACLE,
                tokens_only=True,
            ) == [auxiliary]

    http.assert_called_once()


def test_token_selector_loads_both_sources_and_languages() -> None:
    app = gui.DeckPrintApp.__new__(gui.DeckPrintApp)
    app.api_logger = Mock()
    catalog = Mock()
    artwork = {"png": "https://images.example/token.png"}
    base = {"name": "Treasure", "image_uris": artwork, "isToken": True}
    gathered: dict[str, list[Card]] = {
        language: [dict(base, id=f"gatherer-{language}", lang=language)]
        for language in ("fr", "en")
    }
    scryfall: dict[str, list[Card]] = {
        language: [dict(base, id=f"scryfall-{language}", lang=language, layout="token")]
        for language in ("fr", "en")
    }

    def gatherer_prints(_name: str, language: str) -> list[Card]:
        return gathered[language]

    def scryfall_prints(
        _name: str, language: str, *_args: object, **_kwargs: object,
    ) -> list[Card]:
        return scryfall[language]

    catalog.printings_for_language.side_effect = gatherer_prints
    requested = cast(
        Callable[[object, Card, set[str]], list[Card]],
        dynamic_attribute(app, "_token_printings"),
    )
    with patch.object(
        gui.generator, "scryfall_printings_for_name",
        side_effect=scryfall_prints,
    ):
        result = requested(catalog, {"name": "Treasure"}, {"fr", "en"})
    assert [card["id"] for card in result if card.get("source") != "Wizards"] == [
        "gatherer-fr", "scryfall-fr", "gatherer-en", "scryfall-en",
    ]
    extra = [c for c in result if c.get("source") == "Wizards"]
    assert {c["lang"] for c in extra} == {"fr", "en"}
    assert all(c["name"] == "Treasure" for c in extra)




