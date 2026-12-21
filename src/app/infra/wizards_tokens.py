"""Read the bundled Wizards gallery index once. Never fetch images here."""

import json
from functools import cache
from pathlib import Path
from typing import TypedDict, cast

from src.app.core.token_art import Artwork

CATALOG = Path(__file__).resolve().parents[3] / "assets" / "wizards-tokens.json"


class _Set(TypedDict):
    name: str
    released_at: str
    size: tuple[int, int]
    cards: list[tuple[str, str, str, str, str, str, str]]


@cache
def artwork_index() -> dict[str, list[Artwork]]:
    """One gallery row represents two independently verified language URLs."""
    sets = cast(dict[str, _Set], json.loads(CATALOG.read_text(encoding="utf-8")))
    index: dict[str, list[Artwork]] = {}
    for code, info in sets.items():
        width, height = info["size"]
        for number, oracle, name, french, path, layout, types in info["cards"]:
            directory, filename = path.rsplit("/", 1)
            index.setdefault(oracle, []).append(
                Artwork(
                    oracle, name, french, code, info["name"], info["released_at"],
                    number, layout, types, directory, filename,
                    min(width / 2.5, height / 3.5),
                )
            )
    return index
