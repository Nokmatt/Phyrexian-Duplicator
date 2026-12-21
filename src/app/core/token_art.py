"""Match visual alternatives by game identity, independently of their artwork."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

Card = Mapping[str, object]

# Only use canonical names for well-defined aids and standardized tokens when
# neither the deck nor its providers supplied an Oracle identity. A creature
# name alone (Goblin, Bird, Spirit...) says nothing about abilities or stats.
_NAME_ONLY = frozenset({
    "City's Blessing", "The Monarch", "Experience", "Energy Reserve", "Foretell",
    "Manifest", "On an Adventure", "Treasure", "Food", "Blood", "Clue", "Map",
    "Orc Army", "Goblin Shaman",
})


@dataclass(frozen=True, slots=True)
class Artwork:
    oracle: str
    name: str
    french: str
    code: str
    set_name: str
    released: str
    number: str
    layout: str
    types: str
    directory: str
    filename: str
    dpi: float

    def printing(self, lang: str) -> dict[str, object]:
        # Return fresh dictionaries: the GUI may change a copy's image format.
        url = f"https://media.wizards.com/{self.directory}/{lang}_{self.filename}"
        return {
            "id": f"wizards-{self.code}-{self.number}-{lang}",
            "source": "Wizards", "oracle_id": self.oracle, "name": self.name,
            "printed_name": self.french if lang == "fr" else self.name,
            "set": self.code, "set_name": self.set_name, "released_at": self.released,
            "collector_number": self.number, "lang": lang, "type_line": self.types,
            "layout": self.layout, "set_type": "token", "isToken": True,
            "image_uris": {"png": url}, "native_dpi": self.dpi,
        }


def _identity(card: Card) -> str:
    value = str(card.get("oracle_id") or "").lower()
    # Explicit token boards also store normalized names in this field.
    return value if re.fullmatch(r"[a-f0-9-]{36}", value) else ""


def matching_artwork(
    index: Mapping[str, list[Artwork]], ref: Card, candidates: Iterable[Card],
) -> list[Artwork]:
    """Never broaden an unknown Oracle ID to a different same-name token."""
    oracle = _identity(ref)
    if oracle:
        return index.get(oracle, [])
    found = {value for card in candidates if (value := _identity(card))}
    if found:
        return index.get(found.pop(), []) if len(found) == 1 else []

    def normalized(value: str) -> str:
        return value.strip().casefold().replace("’", "'")

    name = normalized(str(ref.get("name", "")))
    return [
        art
        for group in index.values()
        for art in group
        if art.name in _NAME_ONLY
        and name in (normalized(art.name), normalized(art.french))
    ]
