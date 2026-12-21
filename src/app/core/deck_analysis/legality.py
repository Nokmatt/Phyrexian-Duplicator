"""Commander deck legality: rules 903 and 702.124 of the Comprehensive Rules.

Rule numbers follow the Comprehensive Rules of August 7, 2026. The ban list
comes from the card data (Scryfall's ``legalities.commander``).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from .models import BASIC_LAND_TYPES, COLOR_NAMES, Deck, DeckEntry, OracleCard

DECK_SIZE = 100
_ANY_NUMBER = re.compile(r"a deck can have any number of cards named")
_UP_TO = re.compile(r"a deck can have up to (\w+) cards named")
_NUMBERS = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class LegalityIssue:
    rule: str
    message: str
    card: str | None = None
    severity: Severity = Severity.ERROR


def _identity_text(colors: frozenset[str] | tuple[str, ...]) -> str:
    ordered = [COLOR_NAMES[c] for c in "WUBRG" if c in colors]
    return ", ".join(ordered) if ordered else "incolore"


def can_be_commander(card: OracleCard) -> bool:
    """Rule 903.3: a legendary creature, Vehicle or Spacecraft with P/T, or 903.3a."""
    if "can be your commander" in card.rules_text:
        return True
    if not card.is_legendary:
        return False
    types = card.front_types
    subtypes = card.subtypes
    if "creature" in types or "vehicle" in subtypes:
        return True
    return "spacecraft" in subtypes and card.power is not None


def _is_background(card: OracleCard) -> bool:
    return (
        card.is_legendary
        and "background" in card.subtypes
        and "enchantment" in card.front_types
    )


def _is_doctor(card: OracleCard) -> bool:
    return (
        card.is_legendary
        and card.is_creature
        and {"time", "lord", "doctor"} <= card.subtypes
    )


def pairing_abilities(card: OracleCard) -> frozenset[str]:
    """The partner-like abilities of rule 702.124 a card has, as comparable keys."""
    keys: set[str] = set()
    for line in "\n".join(card.texts).splitlines():
        text = line.strip()
        lowered = text.casefold()
        if match := re.match(r"partner with ([^(]+)", text, re.I):
            keys.add("partner-with:" + match.group(1).strip().casefold())
        elif match := re.match(r"partner\s*[—-]\s*([^(]+)", text, re.I):
            keys.add("partner-group:" + match.group(1).strip().casefold())
        elif re.fullmatch(r"partner", lowered):
            keys.add("partner")
        elif lowered.startswith("friends forever"):
            keys.add("partner-group:friends forever")
        elif lowered.startswith("choose a background"):
            keys.add("choose-background")
        elif lowered.startswith("doctor's companion"):
            keys.add("doctors-companion")
    return frozenset(keys)


def valid_pair(first: OracleCard, second: OracleCard) -> bool:
    """Rule 702.124: whether two cards can be designated together as commanders."""
    a, b = pairing_abilities(first), pairing_abilities(second)
    if (
        f"partner-with:{second.name.casefold()}" in a
        and f"partner-with:{first.name.casefold()}" in b
    ):
        return True
    if "partner" in a and "partner" in b:
        return True
    groups = {key for key in a if key.startswith("partner-group:")}
    if groups & b:
        return True
    if ("choose-background" in a and _is_background(second)) or (
        "choose-background" in b and _is_background(first)
    ):
        return True
    return ("doctors-companion" in a and _is_doctor(second)) or (
        "doctors-companion" in b and _is_doctor(first)
    )


def copy_limit(card: OracleCard) -> int | None:
    """Rule 903.5b: None when any number of copies is allowed."""
    if card.is_basic:
        return None
    text = card.rules_text
    if _ANY_NUMBER.search(text):
        return None
    if match := _UP_TO.search(text):
        return _NUMBERS.get(match.group(1), 1)
    return 1


def _commander_issues(deck: Deck) -> list[LegalityIssue]:
    commanders = [entry.card for entry in deck.commanders]
    if not commanders:
        return [LegalityIssue("903.3", "Aucun commandant n'est désigné.")]
    issues: list[LegalityIssue] = []
    for card in commanders:
        if not can_be_commander(card) and not (
            len(commanders) == 2 and _is_background(card)
        ):
            issues.append(
                LegalityIssue(
                    "903.3",
                    "Cette carte ne peut pas être commandant : il faut une créature "
                    "légendaire (ou un Véhicule, un Spacecraft avec force/endurance) "
                    "ou la mention "
                    "« can be your commander ».",
                    card.name,
                )
            )
    if len(commanders) > 2:
        issues.append(
            LegalityIssue(
                "903.3", f"{len(commanders)} commandants désignés : 2 au maximum."
            )
        )
    elif len(commanders) == 2 and not valid_pair(commanders[0], commanders[1]):
        issues.append(
            LegalityIssue(
                "702.124",
                "Ces deux cartes ne peuvent pas être commandants ensemble "
                "(Partner, Friends forever, Choose a Background ou Doctor's companion "
                "incompatibles ou absents).",
                f"{commanders[0].name} + {commanders[1].name}",
            )
        )
    return issues


def _card_issues(entry: DeckEntry, identity: frozenset[str]) -> list[LegalityIssue]:
    card = entry.card
    issues: list[LegalityIssue] = []
    if card.commander_legality == "banned":
        issues.append(
            LegalityIssue(
                "Liste de bannissement", "Carte bannie en Commander.", card.name
            )
        )
    elif card.commander_legality != "legal":
        issues.append(
            LegalityIssue("100.6", "Carte non légale en Commander.", card.name)
        )
    outside = frozenset(card.color_identity) - identity
    if outside:
        issues.append(
            LegalityIssue(
                "903.5c",
                "Identité couleur hors de celle du commandant : "
                f"{_identity_text(outside)}.",
                card.name,
            )
        )
    if card.is_land:
        forbidden = {
            color
            for kind, color in BASIC_LAND_TYPES.items()
            if kind in card.subtypes and color not in identity
        }
        if forbidden and not outside:
            issues.append(
                LegalityIssue(
                    "903.5d",
                    "Type de terrain de base produisant "
                    f"{_identity_text(frozenset(forbidden))}.",
                    card.name,
                )
            )
    return issues


def check_legality(deck: Deck) -> list[LegalityIssue]:
    """Every rule the deck breaks, errors first, in a stable order."""
    issues = _commander_issues(deck)
    identity = deck.identity
    if deck.size != DECK_SIZE:
        issues.append(
            LegalityIssue(
                "903.5a",
                f"Le deck compte {deck.size} cartes, commandant compris : "
                "il en faut exactement 100.",
            )
        )
    copies: Counter[str] = Counter()
    by_name: dict[str, OracleCard] = {}
    for entry in deck.cards():
        copies[entry.card.name.casefold()] += entry.quantity
        by_name[entry.card.name.casefold()] = entry.card
    for key, count in copies.items():
        limit = copy_limit(by_name[key])
        if limit is not None and count > limit:
            issues.append(
                LegalityIssue(
                    "903.5b",
                    f"{count} exemplaires : {limit} au maximum.",
                    by_name[key].name,
                )
            )
    for entry in deck.cards():
        issues.extend(_card_issues(entry, identity))
    for entry in deck.companions:
        if entry.card.name.casefold() in copies:
            issues.append(
                LegalityIssue(
                    "903.11a",
                    "Le compagnon porte le même nom qu'une carte du deck.",
                    entry.card.name,
                )
            )
        if frozenset(entry.card.color_identity) - identity:
            issues.append(
                LegalityIssue(
                    "903.11a",
                    "Identité du compagnon hors de celle du commandant.",
                    entry.card.name,
                )
            )
        issues.append(
            LegalityIssue(
                "702.139",
                "La condition de construction du compagnon n'est pas vérifiée "
                "automatiquement.",
                entry.card.name,
                Severity.WARNING,
            )
        )
    for name in deck.unresolved:
        issues.append(
            LegalityIssue(
                "Données",
                "Carte introuvable : sa légalité n'a pas pu être vérifiée.",
                name,
                Severity.WARNING,
            )
        )
    issues.sort(key=lambda issue: issue.severity != Severity.ERROR)
    return issues
