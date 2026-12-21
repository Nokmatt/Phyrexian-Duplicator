"""Oracle data of the cards and the deck the analysis reads.

The models only hold what the Commander rules and the metrics need. They are
built by the infrastructure (Scryfall) or directly by the tests.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from pydantic import BaseModel, ConfigDict

COLORS = ("W", "U", "B", "R", "G")
COLOR_NAMES = {
    "W": "Blanc",
    "U": "Bleu",
    "B": "Noir",
    "R": "Rouge",
    "G": "Vert",
    "C": "Incolore",
}
BASIC_LAND_TYPES = {
    "plains": "W",
    "island": "U",
    "swamp": "B",
    "mountain": "R",
    "forest": "G",
}
_REMINDER = re.compile(r"\([^()]*\)")


class CardFace(BaseModel):
    """One face of a split, adventure, flip or double-faced card."""

    model_config = ConfigDict(frozen=True)

    name: str
    mana_cost: str = ""
    type_line: str = ""
    oracle_text: str = ""
    power: str | None = None


class OracleCard(BaseModel):
    """The rules characteristics of one card, independent of its printing."""

    model_config = ConfigDict(frozen=True)

    name: str
    mana_cost: str = ""
    cmc: float = 0.0
    type_line: str = ""
    oracle_text: str = ""
    power: str | None = None
    colors: tuple[str, ...] = ()
    color_identity: tuple[str, ...] = ()
    produced_mana: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    commander_legality: str = "legal"
    game_changer: bool = False
    price_eur: float | None = None
    price_usd: float | None = None
    edhrec_rank: int | None = None
    layout: str = "normal"
    faces: tuple[CardFace, ...] = ()

    @property
    def front_type_line(self) -> str:
        if self.faces and self.layout in {
            "modal_dfc",
            "transform",
            "flip",
            "adventure",
            "meld",
        }:
            return self.faces[0].type_line
        return self.type_line.split(" // ")[0]

    @property
    def front_types(self) -> str:
        return self.front_type_line.split("—")[0].casefold()

    @property
    def subtypes(self) -> frozenset[str]:
        parts = self.front_type_line.split("—", 1)
        return (
            frozenset(parts[1].casefold().split()) if len(parts) == 2 else frozenset()
        )

    @property
    def is_land(self) -> bool:
        return "land" in self.front_types

    @property
    def is_mdfc_land(self) -> bool:
        """A modal double-faced card whose back face is a land (a spell or a land)."""
        return (
            self.layout == "modal_dfc"
            and not self.is_land
            and any("land" in face.type_line.casefold() for face in self.faces[1:])
        )

    @property
    def is_basic(self) -> bool:
        return "basic" in self.front_types and self.is_land

    @property
    def is_legendary(self) -> bool:
        return "legendary" in self.front_types

    @property
    def is_creature(self) -> bool:
        return "creature" in self.front_types

    @property
    def primary_type(self) -> str:
        """The type a curve groups the card under (the first match wins)."""
        types = self.front_types
        for kind in (
            "land",
            "creature",
            "planeswalker",
            "battle",
            "instant",
            "sorcery",
            "artifact",
            "enchantment",
        ):
            if kind in types:
                return kind
        return "other"

    @property
    def texts(self) -> tuple[str, ...]:
        """Every rules text of the card (each face), without reminder text."""
        raw = (
            [face.oracle_text for face in self.faces]
            if self.faces
            else [self.oracle_text]
        )
        if self.faces and self.oracle_text and self.oracle_text not in raw:
            raw.append(self.oracle_text)
        return tuple(_REMINDER.sub("", text) for text in raw if text)

    @property
    def rules_text(self) -> str:
        """Lowercase rules text of every face, with the card's own name as ``~``."""
        text = "\n".join(self.texts)
        for name in {
            self.name,
            *(face.name for face in self.faces),
            self.name.split(",")[0],
        }:
            if name:
                text = text.replace(name, "~")
        return text.casefold()

    @property
    def mana_costs(self) -> tuple[str, ...]:
        if self.faces and not self.mana_cost:
            return tuple(face.mana_cost for face in self.faces if face.mana_cost)
        return (self.mana_cost,) if self.mana_cost else ()

    @property
    def price(self) -> float | None:
        return self.price_eur if self.price_eur is not None else self.price_usd


class DeckEntry(BaseModel):
    """A card of the deck and its number of copies."""

    model_config = ConfigDict(frozen=True)

    card: OracleCard
    quantity: int = 1


class Deck(BaseModel):
    """A Commander deck: its commander(s), the 99 (or so) other cards, its companion."""

    model_config = ConfigDict(frozen=True)

    commanders: tuple[DeckEntry, ...] = ()
    main: tuple[DeckEntry, ...] = ()
    companions: tuple[DeckEntry, ...] = ()
    unresolved: tuple[str, ...] = ()

    @property
    def size(self) -> int:
        return sum(entry.quantity for entry in (*self.commanders, *self.main))

    @property
    def library_size(self) -> int:
        return sum(entry.quantity for entry in self.main)

    @property
    def identity(self) -> frozenset[str]:
        return frozenset(
            c for entry in self.commanders for c in entry.card.color_identity
        )

    def cards(self) -> Iterator[DeckEntry]:
        yield from self.commanders
        yield from self.main

    def names(self) -> frozenset[str]:
        return frozenset(entry.card.name.casefold() for entry in self.cards())

    def with_swaps(
        self, removed: frozenset[str], added: tuple[OracleCard, ...]
    ) -> Deck:
        """Remove one copy of each removed name and add one copy of each added card."""
        keys = {name.casefold() for name in removed}
        main: list[DeckEntry] = []
        for entry in self.main:
            if entry.card.name.casefold() in keys:
                keys.discard(entry.card.name.casefold())
                if entry.quantity > 1:
                    main.append(DeckEntry(card=entry.card, quantity=entry.quantity - 1))
                continue
            main.append(entry)
        main.extend(DeckEntry(card=card) for card in added)
        return self.model_copy(update={"main": tuple(main)})
