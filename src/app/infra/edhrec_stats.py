"""Community statistics of a commander from EDHREC's public JSON pages."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import cast

from ..core.deck_analysis.ports import CommanderStats, CommunityCard
from .json_http import CachedJsonClient

PAGE_URL = "https://json.edhrec.com/pages/commanders/{slug}.json"
SITE_URL = "https://edhrec.com/commanders/{slug}"


def commander_slug(names: Sequence[str]) -> str:
    """EDHREC's page slug: front faces, sorted for pairs, ASCII words and dashes."""
    parts: list[str] = []
    for name in sorted(name.split(" // ")[0] for name in names):
        ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore")
        text = ascii_name.decode("ascii").casefold().replace("'", "")
        parts.append(re.sub(r"[^a-z0-9]+", "-", text).strip("-"))
    return "-".join(parts)


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _items(value: object) -> list[dict[str, object]]:
    items = cast(list[object], value) if isinstance(value, list) else []
    return [_mapping(item) for item in items]


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def parse_stats(
    commander: str, page: Mapping[str, object], url: str = ""
) -> CommanderStats:
    container = _mapping(page.get("container"))
    lists = _items(_mapping(container.get("json_dict")).get("cardlists"))
    cards: dict[str, CommunityCard] = {}
    deck_count = 0
    for card_list in lists:
        tag = card_list.get("tag")
        for view in _items(card_list.get("cardviews")):
            name = view.get("name")
            if not isinstance(name, str) or name.casefold() in cards:
                continue
            potential = _number(view.get("potential_decks"))
            decks = _number(view.get("num_decks"))
            deck_count = max(deck_count, int(potential))
            cards[name.casefold()] = CommunityCard(
                name=name,
                synergy=_number(view.get("synergy")),
                inclusion=decks / potential if potential else 0.0,
                num_decks=int(decks),
                list_tag=tag if isinstance(tag, str) else "",
            )
    curve = {
        int(value): _number(count)
        for value, count in _mapping(
            _mapping(page.get("panels")).get("mana_curve") or page.get("mana_curve")
        ).items()
        if value.isdigit()
    }
    themes = tuple(
        (str(tag.get("value", "")), int(_number(tag.get("count"))))
        for tag in _items(page.get("tag_counts"))[:10]
    )
    types = {
        kind: _number(page.get(kind))
        for kind in (
            "creature",
            "instant",
            "sorcery",
            "artifact",
            "enchantment",
            "planeswalker",
            "battle",
            "land",
        )
        if isinstance(page.get(kind), int | float)
    }
    return CommanderStats(
        commander=commander,
        average_types=types,
        deck_count=deck_count,
        cards=tuple(cards.values()),
        average_curve=curve,
        themes=themes,
        url=url,
    )


class EdhrecStats:
    """Read the commander page, cached for a week."""

    def __init__(self, client: CachedJsonClient) -> None:
        self.client = client

    def commander_stats(self, commanders: Sequence[str]) -> CommanderStats | None:
        if not commanders:
            return None
        slug = commander_slug(commanders)
        page = self.client.request(
            "GET", PAGE_URL.format(slug=slug), key="edhrec:" + slug
        )
        if not isinstance(page, dict):
            return None
        return parse_stats(
            " + ".join(commanders),
            cast(dict[str, object], page),
            SITE_URL.format(slug=slug),
        )
