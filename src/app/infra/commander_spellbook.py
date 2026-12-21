"""Combos of a deck from the Commander Spellbook API (``/find-my-combos``).

Data from Commander Spellbook (https://commanderspellbook.com), credited in the
analysis view as its terms ask.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import cast

from ..core.deck_analysis.ports import Combo, ComboReport
from .json_http import CachedJsonClient

FIND_URL = "https://backend.commanderspellbook.com/find-my-combos?limit=200"


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _items(value: object) -> list[dict[str, object]]:
    items = cast(list[object], value) if isinstance(value, list) else []
    return [_mapping(item) for item in items]


def _names(items: list[dict[str, object]], outer: str) -> tuple[str, ...]:
    names: list[str] = []
    for item in items:
        name = _mapping(item.get(outer)).get("name")
        if isinstance(name, str):
            names.append(name)
    return tuple(names)


def parse_variant(variant: Mapping[str, object], deck: frozenset[str]) -> Combo:
    cards = _names(_items(variant.get("uses")), "card")
    popularity = variant.get("popularity")
    return Combo(
        id=str(variant.get("id", "")),
        cards=cards,
        results=_names(_items(variant.get("produces")), "feature"),
        requirements=_names(_items(variant.get("requires")), "template"),
        missing=tuple(name for name in cards if name.casefold() not in deck),
        identity=str(variant.get("identity", "")),
        popularity=popularity if isinstance(popularity, int) else 0,
    )


def parse_combos(answer: Mapping[str, object], deck: frozenset[str]) -> ComboReport:
    results = _mapping(answer.get("results"))
    return ComboReport(
        included=tuple(parse_variant(v, deck) for v in _items(results.get("included"))),
        almost_included=tuple(
            parse_variant(v, deck) for v in _items(results.get("almostIncluded"))
        ),
    )


class CommanderSpellbook:
    """Find the combos a deck contains or misses by one card, cached per deck."""

    def __init__(self, client: CachedJsonClient) -> None:
        self.client = client

    def find_combos(
        self, commanders: Sequence[str], main: Sequence[str]
    ) -> ComboReport | None:
        payload = {
            "commanders": [{"card": name} for name in commanders],
            "main": [{"card": name} for name in main],
        }
        digest = hashlib.sha256(
            "\n".join([*sorted(commanders), "--", *sorted(main)]).encode("utf-8")
        ).hexdigest()
        answer = self.client.request(
            "POST", FIND_URL, key="spellbook:" + digest, payload=payload
        )
        if not isinstance(answer, dict):
            return None
        deck = frozenset(name.casefold() for name in (*commanders, *main))
        return parse_combos(cast(dict[str, object], answer), deck)
