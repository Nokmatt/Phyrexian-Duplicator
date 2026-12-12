"""Read the saved-deck library without depending on the GUI."""

import re
from pathlib import Path
from typing import cast

from src.app import deck_session

Card = dict[str, object]


def load_saved_decks(
    directory: Path,
) -> tuple[list[tuple[Path, Card | None, tuple[str, ...]]], int]:
    """Return valid sessions and their first commander's selected printing."""
    records: list[tuple[Path, Card | None, tuple[str, ...]]] = []
    invalid = 0
    for path in sorted(directory.glob("*.json"), key=lambda item: item.name.casefold()):
        try:
            data = deck_session.load_session(path)
        except (OSError, ValueError, UnicodeError):
            invalid += 1
            continue
        deck = cast(Card | None, data.get("deck")) or {}
        saved_cover = data.get("cover")
        selected = (
            cast(Card, saved_cover)
            if isinstance(saved_cover, dict)
            else commander_cover(deck)
        )
        records.append((path, selected, deck_colors(deck)))
    return records, invalid


def selected_printing(item: Card) -> Card | None:
    selected = cast(Card | None, item.get("selected"))
    copies = item.get("copy_printing_ids")
    if isinstance(copies, list) and copies:
        candidates = cast(list[Card], item.get("candidates", []))
        selected = next(
            (card for card in candidates if card.get("id") == copies[0]), selected
        )
    return selected


def commander_cover(deck: Card) -> Card | None:
    rows = cast(list[Card], deck.get("rows", []))
    cards = cast(list[Card], deck.get("cards", []))
    commander = next(
        (
            card
            for row, card in zip(rows, cards, strict=True)
            if str(row.get("board") or card.get("board") or "").casefold()
            in {"commander", "commanders"}
            and isinstance(quantity := card.get("quantity"), int)
            and quantity > 0
        ),
        None,
    )
    return selected_printing(commander) if commander else None


def _symbols_and_lands(card: Card) -> set[str]:
    found: set[str] = set()
    for field in ("mana_cost", "oracleManaText", "instanceManaText"):
        value = card.get(field)
        if isinstance(value, str):
            found.update(re.findall(r"[WUBRG]", value.upper()))
            break
    for field in ("oracle_text", "oracleText", "instanceText"):
        value = card.get(field)
        if isinstance(value, str):
            value = re.sub(r"\([^()]*\)", "", value)
            for symbol in re.findall(r"\{([^{}]+)\}", value.upper()):
                found.update(
                    part
                    for part in symbol.split("/")
                    if part in {"W", "U", "B", "R", "G"}
                )
            break
    type_line = str(
        card.get("oracleTypeLine") or card.get("type_line") or ""
    ).casefold()
    subtype = str(card.get("oracleSubtype") or type_line).casefold()
    if "land" not in type_line and card.get("oracleType") != "Land":
        return found
    for land, color in (
        ("plains", "W"),
        ("island", "U"),
        ("swamp", "B"),
        ("mountain", "R"),
        ("forest", "G"),
    ):
        if re.search(r"\b" + land + r"\b", subtype):
            found.add(color)
    return found


def printing_colors(card: Card) -> set[str]:
    """Use Scryfall identity or derive Gatherer identity from colors and rules."""
    identity = card.get("color_identity")
    if isinstance(identity, list):
        return {
            value
            for value in cast(list[object], identity)
            if isinstance(value, str) and value in {"W", "U", "B", "R", "G"}
        }
    found = _symbols_and_lands(card)
    colors = card.get("colors")
    if isinstance(colors, list):
        for value in cast(list[object], colors):
            color = (
                cast(Card, value).get("colorCode") if isinstance(value, dict) else value
            )
            if isinstance(color, str) and color in {"W", "U", "B", "R", "G"}:
                found.add(color)
    color_code = card.get("cardColor")
    if isinstance(color_code, str) and set(color_code) <= set("WUBRG"):
        found.update(color_code)
    faces = card.get("card_faces")
    if isinstance(faces, list):
        for face in cast(list[object], faces):
            if isinstance(face, dict):
                found.update(printing_colors(cast(Card, face)))
    return found


def deck_colors(deck: Card) -> tuple[str, ...]:
    colors: set[str] = set()
    for item in cast(list[Card], deck.get("cards", [])):
        quantity = item.get("quantity")
        if not isinstance(quantity, int) or quantity <= 0:
            continue
        selected = selected_printing(item)
        if selected:
            colors.update(printing_colors(selected))
    return tuple(color for color in "WUBRG" if color in colors)
