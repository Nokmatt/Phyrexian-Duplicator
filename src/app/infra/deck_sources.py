"""Public deck URL formats and normalization into the legacy import row format."""

import re
from collections import Counter
from collections.abc import Iterator
from json import JSONDecoder
from typing import cast
from urllib.parse import urlsplit

type Row = dict[str, str | int]


def deck_endpoint(url: str) -> tuple[str, str]:
    if (any(char.isspace() or ord(char) < 32 for char in url)
            or len(re.findall(r"https?://", url, re.I)) != 1):
        raise ValueError("Colle une seule URL complète, sans texte supplémentaire.")
    parts = urlsplit(url)
    if (
        parts.username is not None
        or parts.password is not None
        or parts.port is not None
    ):
        raise ValueError("URL du deck invalide.")
    host = (parts.hostname or "").removeprefix("www.")
    path = parts.path.rstrip("/")
    if parts.scheme in {"http", "https"}:
        if host == "moxfield.com" and re.fullmatch(r"/decks/[\w-]+(?:/[^/]*)?", path):
            return "Moxfield", f"https://moxfield.com/decks/{path.split('/')[2]}"
        if host == "archidekt.com" and re.fullmatch(r"/decks/[0-9]+(?:/[^/]*)?", path):
            return "Archidekt", f"https://archidekt.com/api/decks/{path.split('/')[2]}/"
        if host == "edhrec.com":
            if re.fullmatch(r"/average-decks/[\w-]+(?:/[\w-]+)*", path):
                return "EDHREC", f"https://json.edhrec.com/pages{path}.json"
            if re.fullmatch(r"/precons/[\w-]+", path):
                slug = path.rsplit("/", 1)[1]
                return "EDHREC", f"https://json.edhrec.com/pages/precon/{slug}.json"
            if re.fullmatch(r"/deckpreview/[\w-]+", path):
                return "EDHREC", f"https://edhrec.com{path}"
            raise ValueError(
                "Sur EDHREC, copie le lien du deck individuel "
                "(Deck Preview) ou du deck moyen (Average Deck)."
            )
    raise ValueError("Colle un lien de deck public Moxfield, Archidekt ou EDHREC.")


def mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("Format des données du deck inattendu.")
    return cast(dict[str, object], value)


def entries(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError("Liste de cartes ou de catégories illisible.")
    return cast(list[object], value)


def row(name: object, quantity: object, board: str) -> Row:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Nom de carte manquant.")
    if type(quantity) is not int or quantity < 1:
        raise ValueError(f"Quantité invalide pour {name}.")
    return {"input_name": name, "quantity": quantity, "board": board, "line": 0}


def archidekt_rows(payload: object) -> list[Row]:
    data = mapping(payload)
    categories = [mapping(item) for item in entries(data.get("categories"))]
    excluded = {str(c["name"]) for c in categories if c.get("includedInDeck") is False}
    excluded.update({"Sideboard", "Maybeboard"})
    commanders = {str(c["name"]) for c in categories if c.get("isPremier")}
    rows: list[Row] = []
    for item in entries(data.get("cards")):
        entry = mapping(item)
        tags = entries(entry.get("categories"))
        primary = str(tags[0]) if tags else ""
        if primary in excluded:
            continue
        card = mapping(entry.get("card"))
        oracle = mapping(card.get("oracleCard"))
        board = "commander" if primary in commanders else "mainboard"
        token = oracle.get("layout") in (
            "token",
            "double_faced_token",
            "emblem",
            "dungeon",
        )
        record = row(
            oracle.get("name"), entry.get("quantity"), "tokens" if token else board
        )
        if token and isinstance(uid := card.get("uid"), str):
            record.update(scryfall_id=uid, source="Archidekt")
        rows.append(record)
    return rows


def average_rows(payload: object) -> list[Row]:
    deck = mapping(mapping(payload).get("deck"))
    rows = [row(name, 1, "commander") for name in entries(deck.get("commander"))]
    for group in mapping(deck.get("cards")).values():
        for item in entries(group):
            values = entries(item)
            if len(values) < 2:
                raise ValueError("Carte EDHREC sans nom ou quantité.")
            rows.append(row(values[0], values[1], "mainboard"))
    return rows


def preview_links(html: str) -> Iterator[str]:
    """Only original deck links, never EDHREC's playtester or footer links."""
    pattern = r'href="(https://(?:www\.)?(?:moxfield|archidekt)\.com/decks/[\w-]+)'
    yield from dict.fromkeys(re.findall(pattern, html))


def preview_rows(page_data: str) -> list[Row]:
    match = re.search(r'"decklist"\s*:\s*(?=\{)', page_data)
    if not match:
        raise ValueError("EDHREC ne fournit pas de liste exploitable pour ce deck.")
    deck, _ = JSONDecoder().raw_decode(page_data, match.end())
    rows: list[Row] = []
    for item in entries(mapping(deck).get("recs")):
        card = mapping(item)
        commander = card.get("category") == "type-commander"
        rows.append(
            row(
                card.get("name"),
                card.get("count"),
                "commander" if commander else "mainboard",
            )
        )
    return rows


def deck_counts(rows: list[Row]) -> Counter[tuple[str, str]]:
    """Compare actual deck composition independently of row order or split copies."""
    counts: Counter[tuple[str, str]] = Counter()
    for entry in rows:
        board = str(entry["board"]).removesuffix("s")
        if board != "token":
            counts[board, str(entry["input_name"]).casefold()] += int(entry["quantity"])
    return counts
