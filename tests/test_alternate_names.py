# pyright: reportUnknownParameterType=none, reportMissingParameterType=none, reportUnknownMemberType=none
"""Regression checks for alternate card names."""

from pathlib import Path

import requests
from pytest import MonkeyPatch

import gatherer as scryfall


def test_alternate_name_requires_unambiguous_exact_match(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    cards = [
        {"name": "Ancient Tomb", "flavor_name": "Balin's Tomb"},
        {"name": "Ancient Tomb", "flavor_name": "Balin's Tomb"},
        {"name": "Other", "flavor_name": "Balin's Tombstone"},
    ]
    def cached_cards(path: Path) -> list[dict[str, str]]:
        return cards

    monkeypatch.setattr(scryfall, "_read_scryfall_listing", cached_cards)
    session = requests.Session()
    assert (
        scryfall.scryfall_alternate_name("Balin’s Tomb", tmp_path, session)
        == "Ancient Tomb"
    )
    assert scryfall.scryfall_alternate_name("Balin", tmp_path, session) is None
    cards.append({"name": "Different", "flavor_name": "Balin's Tomb"})
    assert scryfall.scryfall_alternate_name("Balin's Tomb", tmp_path, session) is None
