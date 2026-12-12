"""Imports hors réseau, avec les structures publiées par les trois services."""

import json
from collections.abc import Callable
from typing import cast
from unittest.mock import Mock

import pytest
import requests

import gatherer
from src.app.infra.deck_sources import Row, deck_endpoint
from tests.support import dynamic_attribute

parse_url = cast(
    Callable[[str, requests.Session], list[Row]],
    dynamic_attribute(gatherer, "parse_deck_url"),
)


def arch_card(
    name: str, tags: list[str], qty: int = 1, layout: str = "normal"
) -> dict[str, object]:
    return {
        "quantity": qty,
        "categories": tags,
        "card": {"uid": "printing", "oracleCard": {"name": name, "layout": layout}},
    }


def test_archidekt_custom_categories_tokens_and_reserve() -> None:
    session = Mock()
    session.get.return_value.json.return_value = {
        "categories": [
            {"name": "Leaders", "isPremier": True},
            {"name": "Maybe", "includedInDeck": False},
        ],
        "cards": [
            arch_card("Sol Ring", ["Maybe", "Ramp"]),
            arch_card("Island", ["Ramp", "Tokens"], 4),
            arch_card("Partner A", ["Leaders"]),
            arch_card("Partner B", ["Leaders"]),
            arch_card("Treasure", ["Tokens"], layout="token"),
        ],
    }
    rows = parse_url("https://archidekt.com/decks/123/example?sort=cmc", session)
    assert session.get.call_args.args[0] == "https://archidekt.com/api/decks/123/"
    assert [(r["input_name"], r["quantity"], r["board"]) for r in rows] == [
        ("Island", 4, "mainboard"),
        ("Partner A", 1, "commander"),
        ("Partner B", 1, "commander"),
        ("Treasure", 1, "tokens"),
    ]
    assert rows[-1]["scryfall_id"] == "printing"


def test_edhrec_average_imports_quantities_and_both_commanders() -> None:
    session = Mock()
    session.get.return_value.json.return_value = {
        "deck": {
            "commander": ["Partner A", "Partner B"],
            "cards": {"Land": [["Island", 12]]},
        }
    }
    rows = parse_url("https://edhrec.com/average-decks/partners/budget", session)
    assert session.get.call_args.args[0].endswith("/average-decks/partners/budget.json")
    assert [r["board"] for r in rows] == ["commander", "commander", "mainboard"]
    assert rows[-1]["quantity"] == 12


@pytest.mark.parametrize("source_status", ["ok", "deleted", "edited"])
def test_preview_prefers_original_or_reads_embedded_list(source_status: str) -> None:
    original = "https://archidekt.com/decks/123"
    recs = [{"name": "Leader", "count": 1, "category": "type-commander"}]
    chunk = json.dumps(
        [1, json.dumps({"decklist": {"recs": recs}})], separators=(",", ":")
    )
    page = Mock(
        text=f'<a href="{original}">Source</a>'
        f"<script>self.__next_f.push({chunk})</script>"
    )
    upstream = Mock()
    upstream.json.return_value = {
        "categories": [{"name": "Command", "isPremier": True}],
        "cards": [arch_card("Leader", ["Command"])],
    }
    if source_status == "edited":
        upstream.json.return_value["cards"] = [arch_card("New leader", ["Command"])]
    if source_status == "deleted":
        upstream.raise_for_status.side_effect = requests.HTTPError("404")
    session = Mock()
    session.get.side_effect = [page, upstream]
    assert parse_url("https://edhrec.com/deckpreview/xyz", session) == [
        {"input_name": "Leader", "quantity": 1, "board": "commander", "line": 0}
    ]
    assert session.get.call_args.args[0] == "https://archidekt.com/api/decks/123/"


@pytest.mark.parametrize(
    "url",
    [
        "https://edhrec.com/commanders/atraxa",
        "https://archidekt.com/decks/nan",
        "https://archidekt.com.invalid/decks/123",
    ],
)
def test_rejects_recommendations_and_invalid_sources_before_http(url: str) -> None:
    with pytest.raises(ValueError):
        deck_endpoint(url)


def test_edhrec_precon_imports_card_quantities_and_printing_metadata() -> None:
    session = Mock()
    session.get.return_value.json.return_value = {"deck": {
        "commander": ["Giada, Font of Hope"],
        "cards": {"Land": [["Plains", 32, "fdn", "272"]],
                  "Creature": [["Angel of Finality", 1, "fdc", "10"]]},
    }}
    rows = parse_url("https://edhrec.com/precons/calling-all-angels", session)
    assert session.get.call_args.args[0] == (
        "https://json.edhrec.com/pages/precon/calling-all-angels.json"
    )
    assert [(r["input_name"], r["quantity"], r["board"]) for r in rows] == [
        ("Giada, Font of Hope", 1, "commander"),
        ("Plains", 32, "mainboard"),
        ("Angel of Finality", 1, "mainboard"),
    ]



def test_archidekt_primary_category_controls_commander_and_deck_membership() -> None:
    session = Mock()
    session.get.return_value.json.return_value = {
        "categories": [
            {"name": "Leaders", "isPremier": True, "includedInDeck": True},
            {"name": "Maybe", "isPremier": False, "includedInDeck": False},
            {"name": "Wipe", "isPremier": False, "includedInDeck": True},
        ],
        "cards": [
            arch_card("Leader A", ["Leaders", "Wipe"]),
            arch_card("Leader B", ["Leaders"]),
            arch_card("Sunfall", ["Wipe", "Leaders"]),
            arch_card("In deck", ["Wipe", "Maybe"]),
            arch_card("Excluded", ["Maybe", "Wipe"]),
            arch_card("Uncategorized", []),
        ],
    }
    rows = parse_url("https://archidekt.com/decks/123", session)
    assert [(r["input_name"], r["board"]) for r in rows] == [
        ("Leader A", "commander"),
        ("Leader B", "commander"),
        ("Sunfall", "mainboard"),
        ("In deck", "mainboard"),
        ("Uncategorized", "mainboard"),
    ]
