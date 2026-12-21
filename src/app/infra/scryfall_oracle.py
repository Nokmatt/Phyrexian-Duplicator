"""Oracle card data from the Scryfall API (``/cards/collection``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast
from urllib.parse import quote

from ..core.deck_analysis.models import CardFace, OracleCard
from ..core.deck_analysis.ports import CardQuery
from .json_http import CachedJsonClient

COLLECTION_URL = "https://api.scryfall.com/cards/collection"
NAMED_URL = "https://api.scryfall.com/cards/named?exact={name}"
BATCH = 75


def _text(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ""


def _strings(data: Mapping[str, object], key: str) -> tuple[str, ...]:
    value = data.get(key)
    items = cast(list[object], value) if isinstance(value, list) else []
    return tuple(item for item in items if isinstance(item, str))


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _price(prices: Mapping[str, object], key: str) -> float | None:
    try:
        return float(_text(prices, key)) if _text(prices, key) else None
    except ValueError:
        return None


def parse_card(data: Mapping[str, object]) -> OracleCard:
    """Build an Oracle card from a Scryfall card object."""
    raw_faces = data.get("card_faces")
    faces = tuple(
        CardFace(
            name=_text(face, "name"),
            mana_cost=_text(face, "mana_cost"),
            type_line=_text(face, "type_line"),
            oracle_text=_text(face, "oracle_text"),
            power=_text(face, "power") or None,
        )
        for face in (
            _mapping(item)
            for item in (
                cast(list[object], raw_faces) if isinstance(raw_faces, list) else []
            )
        )
    )
    cmc = data.get("cmc")
    rank = data.get("edhrec_rank")
    prices = _mapping(data.get("prices"))
    power = _text(data, "power") or (faces[0].power if faces else None)
    return OracleCard(
        name=_text(data, "name"),
        mana_cost=_text(data, "mana_cost"),
        cmc=float(cmc) if isinstance(cmc, int | float) else 0.0,
        type_line=_text(data, "type_line"),
        oracle_text=_text(data, "oracle_text"),
        power=power,
        colors=_strings(data, "colors"),
        color_identity=_strings(data, "color_identity"),
        produced_mana=_strings(data, "produced_mana"),
        keywords=_strings(data, "keywords"),
        commander_legality=_text(_mapping(data.get("legalities")), "commander")
        or "not_legal",
        game_changer=data.get("game_changer") is True,
        price_eur=_price(prices, "eur"),
        price_usd=_price(prices, "usd"),
        edhrec_rank=rank if isinstance(rank, int) else None,
        layout=_text(data, "layout") or "normal",
        faces=faces,
    )


def _identifier(query: CardQuery) -> dict[str, str]:
    if query.scryfall_id:
        return {"id": query.scryfall_id}
    # The collection endpoint finds split and double-faced cards by their first face.
    return {"name": query.name.split(" // ")[0]}


def _cache_key(query: CardQuery) -> str:
    return "scryfall:" + (query.scryfall_id or "name:" + query.name.casefold())


def _matches(query: CardQuery, data: Mapping[str, object]) -> bool:
    if query.scryfall_id:
        return _text(data, "id") == query.scryfall_id
    wanted = query.name.casefold()
    name = _text(data, "name").casefold()
    faces = {part.strip() for part in name.split("//")}
    return wanted == name or wanted in faces


class ScryfallOracle:
    """Resolve names and printing ids to Oracle cards, 75 per request."""

    def __init__(self, client: CachedJsonClient) -> None:
        self.client = client

    def resolve(self, queries: Sequence[CardQuery]) -> dict[str, OracleCard]:
        found: dict[str, OracleCard] = {}
        missing: list[CardQuery] = []
        for query in dict.fromkeys(queries):
            cached = self.client.cached(_cache_key(query))
            if isinstance(cached, dict):
                found[query.name.casefold()] = parse_card(
                    cast(dict[str, object], cached)
                )
            else:
                missing.append(query)
        for start in range(0, len(missing), BATCH):
            batch = missing[start : start + BATCH]
            payload = {"identifiers": [_identifier(query) for query in batch]}
            answer = _mapping(
                self.client.request("POST", COLLECTION_URL, key=None, payload=payload)
            )
            data = answer.get("data")
            cards = [
                _mapping(item)
                for item in (cast(list[object], data) if isinstance(data, list) else [])
            ]
            for query in batch:
                match = next((card for card in cards if _matches(query, card)), None)
                if match is not None:
                    self.client.store(_cache_key(query), match)
                    found[query.name.casefold()] = parse_card(match)
        for query in missing:
            if query.name.casefold() not in found and "//" in query.name:
                self._named(query, found)
        self._add_prices(queries, found)
        return found

    def _add_prices(
        self, queries: Sequence[CardQuery], found: dict[str, OracleCard]
    ) -> None:
        """Price printings without one (French ones never have any) by name."""
        priceless = [
            (key, card)
            for query in dict.fromkeys(queries)
            if query.scryfall_id
            and (card := found.get(key := query.name.casefold())) is not None
            and card.price is None
        ]
        if not priceless:
            return
        priced = self.resolve([CardQuery(card.name) for _, card in priceless])
        for key, card in priceless:
            other = priced.get(card.name.casefold())
            if other is not None and other.price is not None:
                found[key] = card.model_copy(
                    update={"price_eur": other.price_eur, "price_usd": other.price_usd}
                )

    def _named(self, query: CardQuery, found: dict[str, OracleCard]) -> None:
        """Find a multi-face card by full name: another card may own its first face."""
        answer = self.client.request(
            "GET", NAMED_URL.format(name=quote(query.name)), key=_cache_key(query)
        )
        if isinstance(answer, dict):
            found[query.name.casefold()] = parse_card(cast(dict[str, object], answer))
