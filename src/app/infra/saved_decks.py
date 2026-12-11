"""Read the saved-deck library without depending on the GUI."""

from pathlib import Path
from typing import cast

from src.app import deck_session

Card = dict[str, object]


def load_saved_decks(directory: Path) -> tuple[list[tuple[Path, Card | None]], int]:
    """Return valid sessions and their first commander's selected printing."""
    records: list[tuple[Path, Card | None]] = []
    invalid = 0
    for path in sorted(directory.glob("*.json"), key=lambda item: item.name.casefold()):
        try:
            data = deck_session.load_session(path)
        except (OSError, ValueError, UnicodeError):
            invalid += 1
            continue
        deck = cast(Card | None, data.get("deck")) or {}
        rows = cast(list[Card], deck.get("rows", []))
        cards = cast(list[Card], deck.get("cards", []))
        commander = next(
            (
                card
                for row, card in zip(rows, cards, strict=True)
                if str(row.get("board") or card.get("board") or "").casefold()
                in {"commander", "commanders"}
            ),
            None,
        )
        selected = cast(Card | None, commander.get("selected")) if commander else None
        if commander:
            copies = commander.get("copy_printing_ids")
            if isinstance(copies, list) and copies:
                candidates = cast(list[Card], commander.get("candidates", []))
                selected = next(
                    (card for card in candidates if card.get("id") == copies[0]),
                    selected,
                )
        records.append((path, selected))
    return records, invalid
