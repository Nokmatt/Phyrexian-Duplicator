"""Versioned JSON files for prepared decks and interrupted preparations."""

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast
from urllib.parse import unquote, urlsplit

VERSION = 1
_LANGUAGES: tuple[list[str], ...] = (["en"], ["fr"], ["en", "fr"])
_FIELDS = (
    "kind",
    "index",
    "name",
    "quantity",
    "board",
    "search_name",
    "oracle_id",
    "scryfall_id",
    "id",
    "source",
    "printing",
    "candidates",
    "selected",
    "warning",
    "localized_placeholder_seen",
    "face_mode",
    "copy_printing_ids",
)
_TEXT_SETTINGS = ("source", "url", "output", "pdf_name", "auto_pdf_name")


def snapshot_item(item: Mapping[str, object]) -> dict[str, object]:
    """Collect deck data without transferring Tk widgets or pending jobs."""
    return {key: item[key] for key in _FIELDS if key in item}


def _local_path(uri: str) -> Path:
    path = unquote(urlsplit(uri).path)
    # Path.as_uri() prefixes Windows drive letters with '/'. Remove only that
    # prefix; other leading slashes are part of POSIX absolute paths.
    if os.name == "nt" and re.match(r"^/[A-Za-z]:/", path):
        path = path[1:]
    return Path(path)


def _assets(value: object, directory: Path, *, writing: bool) -> object:
    if isinstance(value, dict):
        return {
            key: _assets(item, directory, writing=writing)
            for key, item in cast(dict[str, object], value).items()
        }
    if isinstance(value, list):
        return [
            _assets(item, directory, writing=writing)
            for item in cast(list[object], value)
        ]
    if isinstance(value, str) and writing and value.startswith("file:///"):
        source = _local_path(value)
        data = source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / (digest + source.suffix.lower())
        if not target.exists():
            with NamedTemporaryFile(dir=directory, delete=False) as stream:
                temp = Path(stream.name)
                try:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                except BaseException:
                    temp.unlink(missing_ok=True)
                    raise
            try:
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
        return "custom-asset:" + target.name
    if isinstance(value, str) and not writing and value.startswith("custom-asset:"):
        name = value.removeprefix("custom-asset:")
        if not re.fullmatch(r"[a-f0-9]{64}\.(?:png|jpg|jpeg|webp)", name):
            raise ValueError("Référence d'image personnalisée invalide.")
        path = (directory / name).resolve()
        if not path.is_file():
            raise ValueError(f"Image personnalisée introuvable : {path}")
        return path.as_uri()
    return value


def save_session(path: Path, data: Mapping[str, object]) -> None:
    """Write the session atomically so a crash never leaves a truncated file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            portable = _assets(
                dict(data), path.parent / (path.stem + "_assets"), writing=True
            )
            json.dump(
                {"version": VERSION, **cast(dict[str, object], portable)},
                stream,
                ensure_ascii=False,
            )
            # Reach the disk before the rename, so a power cut keeps one of the
            # two files whole.
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _mapping(value: object) -> dict[str, object] | None:
    # JSON objects always have string keys.
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _sequence(value: object) -> list[object] | None:
    return cast(list[object], value) if isinstance(value, list) else None


def _valid_row(value: object) -> bool:
    row = _mapping(value)
    return row is not None and isinstance(row.get("input_name"), str)


def _valid_item(value: object, *, indexed: bool = False) -> bool:
    item = _mapping(value)
    if item is None or not isinstance(item.get("name"), str):
        return False
    if type(item.get("quantity")) is not int:
        return False
    if "kind" in item and not isinstance(item["kind"], str):
        return False
    if (indexed or "index" in item) and type(item.get("index")) is not int:
        return False
    candidates = _sequence(item.get("candidates"))
    if candidates is None:
        return False
    for candidate in candidates:
        card = _mapping(candidate)
        if card is None or not isinstance(card.get("id"), str):
            return False
    selected = item.get("selected")
    return selected is None or isinstance(selected, dict)


def _valid_deck(value: object) -> bool:
    deck = _mapping(value)
    if deck is None:
        return False
    rows = _sequence(deck.get("rows"))
    cards = _sequence(deck.get("cards"))
    tokens = _sequence(deck.get("tokens"))
    if rows is None or cards is None or tokens is None or len(rows) != len(cards):
        return False
    return (
        all(_valid_row(row) for row in rows)
        and all(_valid_item(item) for item in (*cards, *tokens))
        and deck.get("languages") in _LANGUAGES
        and isinstance(deck.get("include_tokens"), bool)
    )


def _valid_pending(value: object) -> bool:
    pending = _mapping(value)
    return (
        pending is not None
        and isinstance(pending.get("source"), str)
        and isinstance(pending.get("is_url"), bool)
        and isinstance(pending.get("include_tokens"), bool)
        and pending.get("languages") in _LANGUAGES
        and isinstance(pending.get("append"), bool)
    )


def _valid_partial(value: object, *, indexed: bool) -> bool:
    items = _sequence(value)
    return items is not None and all(
        _valid_item(item, indexed=indexed) for item in items
    )


def load_session(path: Path) -> dict[str, object]:
    """Read a session and validate every field the application consumes."""
    raw = path.read_text(encoding="utf-8")
    payload = _mapping(json.loads(raw))
    if payload is None or payload.get("version") != VERSION:
        raise ValueError("Format de sauvegarde non reconnu.")
    deck = payload.get("deck")
    if deck is not None and not _valid_deck(deck):
        raise ValueError("Le contenu du deck enregistré est invalide.")
    if any(not isinstance(payload.get(key), str) for key in _TEXT_SETTINGS):
        raise ValueError("Les paramètres du deck enregistré sont invalides.")
    pending = payload.get("pending")
    if pending is not None and not _valid_pending(pending):
        raise ValueError("La préparation enregistrée est invalide.")
    for key in ("is_url", "include_tokens"):
        if key in payload and not isinstance(payload[key], bool):
            raise ValueError("Les paramètres du deck enregistré sont invalides.")
    if "languages" in payload and payload["languages"] not in _LANGUAGES:
        raise ValueError("Les paramètres du deck enregistré sont invalides.")
    # Interrupted cards are matched back by their decklist line.
    for key, indexed in (("partial_cards", True), ("partial_tokens", False)):
        if key in payload and not _valid_partial(payload[key], indexed=indexed):
            raise ValueError("La préparation enregistrée est invalide.")
    return _restore_session_assets(payload, path, raw)


def _restore_session_assets(
    payload: dict[str, object], path: Path, raw: str,
) -> dict[str, object]:
    # Ordinary saves need no second traversal of all their editions. An external
    # JSON writer may Unicode-escape any character of the asset marker.
    if "custom-asset:" not in raw and r"\u" not in raw:
        return payload
    return cast(
        dict[str, object],
        _assets(payload, path.parent / (path.stem + "_assets"), writing=False),
    )


def _copies(value: object) -> int:
    items = _sequence(value) or []
    total = 0
    for entry in items:
        item = _mapping(entry)
        quantity = item.get("quantity") if item is not None else None
        if type(quantity) is int:
            total += quantity
    return total


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'s' if count > 1 else ''}"


def describe_session(data: Mapping[str, object]) -> str | None:
    """Summarize resumable work for the startup prompt, or None if there is none."""
    deck = _mapping(data.get("deck"))
    pending = _mapping(data.get("pending"))
    parts: list[str] = []
    if deck is not None:
        tokens = _copies(deck.get("tokens"))
        text = f"Deck préparé : {_plural(_copies(deck.get('cards')), 'carte')}"
        parts.append(text + (f" et {_plural(tokens, 'token')}" if tokens else ""))
    if pending is not None:
        parts.append(
            "Ajout de cartes interrompu"
            if pending.get("append")
            else "Préparation interrompue, reprise là où elle s’est arrêtée"
        )
    elif deck is None:
        source, url = data.get("source"), data.get("url")
        if not (isinstance(source, str) and source.strip()) and not (
            isinstance(url, str) and url.strip()
        ):
            return None
        parts.append("Decklist saisie, pas encore préparée")
    name = data.get("pdf_name")
    if isinstance(name, str) and name.strip():
        parts.insert(0, f"« {Path(name).stem} »")
    return "\n".join(parts)
