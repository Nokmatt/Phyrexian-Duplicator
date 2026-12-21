"""Mana curve, colored pips and sources, and draw probabilities.

The probabilities are exact hypergeometric values for a 99-card library (or the
library size of the deck), assuming 7 cards in the opening hand and one draw
per turn from the first turn on.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from math import comb

from ..mana_cost import mana_symbols
from .models import BASIC_LAND_TYPES, COLORS, Deck, OracleCard
from .roles import Role, classify

CURVE_MAX = 7
MIN_LANDS = 32
MAX_LANDS = 40
TURNS = tuple(range(1, 11))
OPENING_HAND = 7
TYPE_ORDER = (
    "creature",
    "planeswalker",
    "battle",
    "instant",
    "sorcery",
    "artifact",
    "enchantment",
    "other",
)
TYPE_LABELS = {
    "creature": "Créatures",
    "planeswalker": "Planeswalkers",
    "battle": "Batailles",
    "instant": "Éphémères",
    "sorcery": "Rituels",
    "artifact": "Artefacts",
    "enchantment": "Enchantements",
    "other": "Autres",
    "land": "Terrains",
}
_LAND_KINDS = r"(?:land|plains|island|swamp|mountain|forest)"
_FETCH = re.compile(
    r"search your library for [^.]*?\b((?:basic )?"
    + _LAND_KINDS
    + r"(?:(?:,| or| and/or) (?:a |an )?(?:basic )?"
    + _LAND_KINDS
    + r")*)"
)


@dataclass(frozen=True, slots=True)
class ManaProfile:
    curve: dict[str, tuple[int, ...]]
    """Number of nonland cards of each type at mana value 0 to 7+."""
    average_mv: float
    lands: int
    mdfc_lands: int
    pips: dict[str, float]
    sources: dict[str, int]
    land_sources: dict[str, int]
    recommended_lands: int
    cheap_ramp_and_draw: int
    land_drop_odds: tuple[float, ...]
    """Probability of hitting every land drop up to each turn of TURNS."""
    color_odds: dict[str, tuple[float, ...]]
    """Probability of at least one source of the color by each turn of TURNS."""
    opening_lands: tuple[float, ...]
    """Probability of exactly 0 to 7 lands in the opening hand."""
    library_size: int


def curve_bucket(card: OracleCard) -> int:
    return min(CURVE_MAX, int(card.cmc))


def colored_pips(card: OracleCard) -> dict[str, float]:
    """Colored mana symbols in the cost of the card's first castable face.

    A hybrid symbol counts for each of its colors in equal parts; a Phyrexian
    symbol counts half, since life can pay it.
    """
    pips: dict[str, float] = {}
    payload: dict[str, object] = {
        "mana_cost": card.mana_costs[0] if card.mana_costs else ""
    }
    for symbol in mana_symbols(payload) or ():
        colors = [c for c in COLORS if c in symbol.split("/")]
        for color in colors:
            share = 0.5 if "P" in symbol.split("/") else 1 / len(colors)
            pips[color] = pips.get(color, 0.0) + share
    return pips


def produced_colors(card: OracleCard, identity: frozenset[str]) -> frozenset[str]:
    """Colors of mana a card can produce, including what a fetch land finds."""
    produced = {c for c in card.produced_mana if c in COLORS}
    if card.is_land:
        produced.update(
            color for kind, color in BASIC_LAND_TYPES.items() if kind in card.subtypes
        )
        for match in _FETCH.finditer(card.rules_text):
            wanted = match.group(1)
            found = {
                color for kind, color in BASIC_LAND_TYPES.items() if kind in wanted
            }
            if re.search(r"\b(?:basic )?land\b", wanted) and not found:
                found = set(identity)
            produced.update(found)
    if any("any color" in text.casefold() for text in card.texts) and (
        card.is_land or card.produced_mana
    ):
        produced.update(identity)
    return frozenset(produced & (identity or frozenset(COLORS)))


@cache
def at_least(population: int, successes: int, draws: int, needed: int) -> float:
    """Hypergeometric P(X >= needed)."""
    if needed <= 0:
        return 1.0
    draws = max(0, min(draws, population))
    successes = max(0, min(successes, population))
    total = comb(population, draws)
    if total == 0:
        return 0.0
    missing = sum(
        comb(successes, k) * comb(population - successes, draws - k)
        for k in range(0, min(needed, draws + 1))
    )
    return max(0.0, min(1.0, 1 - missing / total))


def exactly(population: int, successes: int, draws: int, value: int) -> float:
    total = comb(population, draws)
    if total == 0:
        return 0.0
    return comb(successes, value) * comb(population - successes, draws - value) / total


def cards_seen(turn: int) -> int:
    return OPENING_HAND + turn - 1


def karsten_lands(average_mv: float, cheap_ramp_and_draw: int) -> int:
    """Frank Karsten's land count for 99-card Commander decks, within 32 to 40.

    The regression was fitted on typical decks; outside that range (very low or
    very high average mana values) it is clamped to land counts players use.
    """
    raw = round(31.42 + 3.13 * average_mv - 0.28 * cheap_ramp_and_draw)
    return max(MIN_LANDS, min(MAX_LANDS, raw))


def mana_profile(deck: Deck) -> ManaProfile:
    identity = deck.identity
    library = max(1, deck.library_size)
    curve = {kind: [0] * (CURVE_MAX + 1) for kind in TYPE_ORDER}
    total_mv = 0.0
    spells = 0
    lands = mdfc = cheap = 0
    pips: dict[str, float] = dict.fromkeys(COLORS, 0.0)
    sources: Counter[str] = Counter()
    land_sources: Counter[str] = Counter()
    for entry in deck.main:
        card, count = entry.card, entry.quantity
        roles = classify(card)
        colors = produced_colors(card, identity)
        if card.is_land or card.is_mdfc_land:
            lands += count if card.is_land else 0
            mdfc += count if card.is_mdfc_land else 0
            for color in colors:
                land_sources[color] += count
        if not card.is_land:
            kind = card.primary_type if card.primary_type in curve else "other"
            curve[kind][curve_bucket(card)] += count
            total_mv += card.cmc * count
            spells += count
            for color, value in colored_pips(card).items():
                pips[color] += value * count
            if card.cmc <= 2 and roles & {Role.RAMP, Role.DRAW}:
                cheap += count
        for color in colors:
            sources[color] += count
    average = total_mv / spells if spells else 0.0
    land_like = lands + mdfc
    turn_odds = tuple(at_least(library, land_like, cards_seen(t), t) for t in TURNS)
    color_odds = {
        color: tuple(at_least(library, sources[color], cards_seen(t), 1) for t in TURNS)
        for color in COLORS
        if color in identity
    }
    opening = tuple(
        exactly(library, land_like, OPENING_HAND, k) for k in range(OPENING_HAND + 1)
    )
    return ManaProfile(
        curve={kind: tuple(values) for kind, values in curve.items()},
        average_mv=average,
        lands=lands,
        mdfc_lands=mdfc,
        pips={color: pips[color] for color in COLORS if color in identity},
        sources={color: sources[color] for color in COLORS if color in identity},
        land_sources={
            color: land_sources[color] for color in COLORS if color in identity
        },
        recommended_lands=karsten_lands(average, cheap),
        cheap_ramp_and_draw=cheap,
        land_drop_odds=turn_odds,
        color_odds=color_odds,
        opening_lands=opening,
        library_size=library,
    )


def required_sources(card: OracleCard, sources: Mapping[str, int]) -> dict[str, int]:
    """Colored sources needed to cast the card's first castable face.

    Life pays a Phyrexian symbol and generic mana a {2/W} symbol: neither needs
    a source. A hybrid symbol needs one source of its best-supplied color.
    """
    needed: dict[str, int] = {}
    payload: dict[str, object] = {
        "mana_cost": card.mana_costs[0] if card.mana_costs else ""
    }
    for symbol in mana_symbols(payload) or ():
        parts = symbol.split("/")
        colors = [c for c in COLORS if c in parts]
        if not colors or "P" in parts or any(part.isdigit() for part in parts):
            continue
        color = max(colors, key=lambda c: sources.get(c, 0))
        needed[color] = needed.get(color, 0) + 1
    return needed


def playability(card: OracleCard, profile: ManaProfile) -> float:
    """Estimated chance to cast the card on the turn equal to its mana value.

    Lands and colored sources are treated as independent, which slightly
    overestimates the odds of multicolored cards; it ranks cards well enough.
    """
    if card.is_land:
        return 1.0
    mana = int(card.cmc)
    turn = max(1, mana)
    land_like = profile.lands + profile.mdfc_lands
    # A free spell needs no land: only its colored symbols, if any, count.
    odds = at_least(profile.library_size, land_like, cards_seen(turn), mana)
    for color, count in required_sources(card, profile.sources).items():
        odds *= at_least(
            profile.library_size,
            profile.sources.get(color, 0),
            cards_seen(turn),
            count,
        )
    return odds
