"""One call that turns a deck and its outside data into a full report."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .legality import LegalityIssue, Severity, check_legality
from .mana import ManaProfile, mana_profile, playability
from .models import Deck, OracleCard
from .ports import ComboReport, CommanderStats, community_card
from .power import (
    BracketEstimate,
    PowerScore,
    bracket_factors,
    bracket_violations,
    estimate_bracket,
    pace_index,
    power_score,
)
from .recommendations import Recommendations, recommend
from .roles import Role, classify
from .weaknesses import Weakness, find_weaknesses, role_counts


@dataclass(frozen=True, slots=True)
class CardLine:
    """One card of the deck, as the card table shows it."""

    card: OracleCard
    quantity: int
    roles: frozenset[Role]
    playability: float
    synergy: float | None
    inclusion: float | None
    commander: bool


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    deck: Deck
    legality: tuple[LegalityIssue, ...]
    mana: ManaProfile
    roles: dict[Role, int]
    bracket: BracketEstimate
    target_bracket: int
    target_violations: tuple[str, ...]
    power: PowerScore
    combos: ComboReport | None
    weaknesses: tuple[Weakness, ...]
    recommendations: Recommendations
    lines: tuple[CardLine, ...]
    stats: CommanderStats | None
    total_price: float

    @property
    def legal(self) -> bool:
        return not any(issue.severity == Severity.ERROR for issue in self.legality)


def combos_after(deck: Deck, combos: ComboReport | None) -> ComboReport | None:
    """The combos of a deck changed by swaps, from the combos already known.

    Combos whose pieces all remain stay included; almost-included combos whose
    missing pieces were added become included.
    """
    if combos is None:
        return None
    names = deck.names()
    known = (*combos.included, *combos.almost_included)
    included = tuple(
        combo
        for combo in known
        if all(name.casefold() in names for name in combo.cards)
    )
    ids = {combo.id for combo in included}
    almost = tuple(
        combo
        for combo in known
        if combo.id not in ids
        and sum(name.casefold() not in names for name in combo.cards) == 1
    )
    return ComboReport(included, almost)


def analyze(
    deck: Deck,
    *,
    stats: CommanderStats | None,
    combos: ComboReport | None,
    candidates: Mapping[str, OracleCard],
    target_bracket: int,
    budget: float | None = None,
) -> AnalysisReport:
    issues = check_legality(deck)
    profile = mana_profile(deck)
    counts = role_counts(deck)
    factors = bracket_factors(deck, combos)
    estimate = estimate_bracket(factors, pace_index(deck, profile, factors))
    score = power_score(deck, profile, factors, combos)
    weaknesses = find_weaknesses(
        deck, profile, has_combos=bool(combos and combos.included)
    )
    advice = recommend(
        deck,
        profile,
        counts,
        stats,
        candidates,
        issues,
        factors,
        combos,
        target_bracket,
        budget,
    )
    community = stats.by_name() if stats else {}
    commanders = {entry.card.name for entry in deck.commanders}
    lines = tuple(
        CardLine(
            entry.card,
            entry.quantity,
            classify(entry.card),
            playability(entry.card, profile),
            info.synergy
            if (info := community_card(community, entry.card.name))
            else None,
            info.inclusion if info else None,
            entry.card.name in commanders,
        )
        for entry in deck.cards()
    )
    price = sum((entry.card.price or 0.0) * entry.quantity for entry in deck.cards())
    return AnalysisReport(
        deck=deck,
        legality=tuple(issues),
        mana=profile,
        roles=counts,
        bracket=estimate,
        target_bracket=target_bracket,
        target_violations=tuple(bracket_violations(factors, target_bracket)),
        power=score,
        combos=combos,
        weaknesses=tuple(weaknesses),
        recommendations=advice,
        lines=lines,
        stats=stats,
        total_price=price,
    )
