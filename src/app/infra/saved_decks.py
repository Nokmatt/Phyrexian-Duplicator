"""Read the saved-deck library without depending on the GUI."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast

from src.app import deck_session

Card = dict[str, object]
DeckRecord = tuple[Path, Card | None, tuple[str, ...]]
_INDEX_VERSION = 1


def _read_index(path: Path | None) -> dict[str, object]:
    if path is not None:
        try:
            index: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if isinstance(index, dict):
            data = cast(dict[str, object], index)
            if data.get("version") == _INDEX_VERSION:
                entries = data.get("entries")
                if isinstance(entries, dict):
                    return cast(dict[str, object], entries)
    return {}


def _write_index(path: Path, entries: dict[str, object]) -> None:
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump({"version": _INDEX_VERSION, "entries": entries}, stream)
        temporary.replace(path)
    except OSError:
        pass  # The library still works if its index cannot be saved.
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _stamp(path: Path) -> list[int]:
    stat = path.stat()
    stamp = [stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size]
    try:
        # Session assets are stored flat. Adding or removing one invalidates the index.
        assets = path.with_name(path.stem + "_assets").stat()
    except FileNotFoundError:
        return stamp
    return [*stamp, assets.st_mtime_ns, assets.st_ctime_ns]


def _read_record(path: Path, cached: object) -> tuple[DeckRecord, dict[str, object]]:
    stamp = _stamp(path)
    if isinstance(cached, dict):
        entry = cast(dict[str, object], cached)
        cover, colors = entry.get("cover"), entry.get("colors")
        if (
            entry.get("stamp") == stamp
            and (cover is None or isinstance(cover, dict))
            and isinstance(colors, list)
            and all(isinstance(color, str) for color in cast(list[object], colors))
        ):
            record = path, cast(Card | None, cover), tuple(cast(list[str], colors))
            return record, entry
    data = deck_session.load_session(path)
    deck = cast(Card | None, data.get("deck")) or {}
    saved_cover = data.get("cover")
    cover = cast(Card, saved_cover) if isinstance(saved_cover, dict) else None
    if cover is None:
        cover = commander_cover(deck)
    colors = deck_colors(deck)
    entry: dict[str, object] = {"stamp": stamp, "cover": cover, "colors": list(colors)}
    return (path, cover, colors), entry


def load_saved_decks(
    directory: Path, *, index_path: Path | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[list[DeckRecord], int]:
    """List saved decks, reusing summaries for unchanged JSON and companion folders."""
    previous = _read_index(index_path)
    updated: dict[str, object] = {}
    records: list[DeckRecord] = []
    invalid = 0
    paths = sorted(directory.glob("*.json"), key=lambda path: path.name.casefold())
    if progress is not None:
        progress(0, len(paths))
    for number, path in enumerate(paths, 1):
        try:
            record, entry = _read_record(path, previous.get(str(path)))
        except (OSError, ValueError):
            invalid += 1
        else:
            updated[str(path)] = entry
            records.append(record)
        if progress is not None:
            progress(number, len(paths))
    if index_path is not None and previous != updated:
        _write_index(index_path, updated)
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
