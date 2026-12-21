"""Data the analysis reads from outside services, and the ports that provide it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .models import OracleCard


@dataclass(frozen=True, slots=True)
class CommunityCard:
    """How the decks of a commander play one card (EDHREC)."""

    name: str
    synergy: float
    inclusion: float
    num_decks: int
    list_tag: str = ""


@dataclass(frozen=True, slots=True)
class CommanderStats:
    commander: str
    deck_count: int
    cards: tuple[CommunityCard, ...]
    average_curve: dict[int, float] = field(default_factory=lambda: dict[int, float]())
    themes: tuple[tuple[str, int], ...] = ()
    average_types: dict[str, float] = field(default_factory=lambda: dict[str, float]())
    url: str = ""

    def by_name(self) -> dict[str, CommunityCard]:
        """Cards keyed by full name and, for multi-face cards, by first face."""
        index: dict[str, CommunityCard] = {}
        for card in self.cards:
            index.setdefault(card.name.split(" // ")[0].casefold(), card)
        index.update({card.name.casefold(): card for card in self.cards})
        return index


def community_card(index: dict[str, CommunityCard], name: str) -> CommunityCard | None:
    """The statistics of a card by full name, or by its first face."""
    key = name.casefold()
    return index.get(key) or index.get(key.split(" // ")[0])


@dataclass(frozen=True, slots=True)
class Combo:
    """One combo (Commander Spellbook variant)."""

    id: str
    cards: tuple[str, ...]
    results: tuple[str, ...]
    requirements: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    identity: str = ""
    popularity: int = 0

    @property
    def two_card(self) -> bool:
        return len(self.cards) == 2 and not self.requirements

    @property
    def url(self) -> str:
        return f"https://commanderspellbook.com/combo/{self.id}/"


@dataclass(frozen=True, slots=True)
class ComboReport:
    included: tuple[Combo, ...] = ()
    almost_included: tuple[Combo, ...] = ()


@dataclass(frozen=True, slots=True)
class CardQuery:
    """A card to look up: its name, and its Scryfall printing id when known."""

    name: str
    scryfall_id: str | None = None


class OracleRepository(Protocol):
    def resolve(self, queries: Sequence[CardQuery]) -> dict[str, OracleCard]:
        """Oracle cards found, keyed by the casefolded name of the query."""
        ...


class CommanderStatsSource(Protocol):
    def commander_stats(self, commanders: Sequence[str]) -> CommanderStats | None: ...


class ComboSource(Protocol):
    def find_combos(
        self, commanders: Sequence[str], main: Sequence[str]
    ) -> ComboReport | None: ...


class CardImageSource(Protocol):
    def preview(self, name: str) -> Path | None:
        """A picture file of the card, or None when it has none."""
        ...
