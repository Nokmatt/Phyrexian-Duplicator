"""Versioned JSON files for prepared decks and interrupted preparations."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

_FIELDS = (
    "kind", "index", "name", "quantity", "board", "search_name", "oracle_id",
    "scryfall_id", "id", "source", "printing", "candidates", "selected", "warning",
    "localized_placeholder_seen", "face_mode", "copy_printing_ids",
)


def snapshot_item(item: dict[str, object]) -> dict[str, object]:
    """Collect deck data without transferring Tk widgets or pending jobs."""
    return {key: item[key] for key in _FIELDS if key in item}


def save_session(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump({"version": 1, **data}, stream, ensure_ascii=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_session(path: Path) -> dict[str, object]:
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Format de sauvegarde non reconnu.")
    # Validate the fields consumed by the application before replacing a deck.
    result = payload.get("deck")
    if result is not None:
        if not isinstance(result, dict):
            raise ValueError("Deck enregistré invalide.")
        rows, cards, tokens = (result.get(key) for key in ("rows", "cards", "tokens"))
        if (
            not isinstance(rows, list) or not isinstance(cards, list)
            or not isinstance(tokens, list) or len(rows) != len(cards)
            or any(not isinstance(row, dict) or not isinstance(row.get("input_name"), str)
                   for row in rows)
            or any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
                   or type(item.get("quantity")) is not int
                   or not isinstance(item.get("candidates"), list)
                   or any(not isinstance(card, dict) or not isinstance(card.get("id"), str)
                          for card in item["candidates"])
                   or (item.get("selected") is not None
                       and not isinstance(item["selected"], dict))
                   for item in (*cards, *tokens))
            or result.get("languages") not in (["en"], ["fr"], ["en", "fr"])
            or not isinstance(result.get("include_tokens"), bool)
        ):
            raise ValueError("Le contenu du deck enregistré est invalide.")
    for key in ("source", "url", "output", "pdf_name", "auto_pdf_name"):
        if not isinstance(payload.get(key), str):
            raise ValueError("Les paramètres du deck enregistré sont invalides.")
    pending = payload.get("pending")
    if pending is not None and (
        not isinstance(pending, dict) or not isinstance(pending.get("source"), str)
        or not isinstance(pending.get("is_url"), bool)
        or not isinstance(pending.get("include_tokens"), bool)
        or pending.get("languages") not in (["en"], ["fr"], ["en", "fr"])
        or not isinstance(pending.get("append"), bool)
    ):
        raise ValueError("La préparation enregistrée est invalide.")
    return dict(payload)
