"""Commander bracket estimate and a transparent 1–10 power score.

Bracket limits follow the official update of December 14, 2026:

=========  ==============  =====================  ==============  =====
Bracket    Game Changers   Two-card combos        Extra turns     MLD
=========  ==============  =====================  ==============  =====
1, 2       0               no                     at most 1       no
3          up to 3, no     no                     at most 1       no
           fast mana
4          up to 6, up to  yes                    yes             no
           3 fast mana
5          any             yes                    yes             yes
=========  ==============  =====================  ==============  =====
"""

from __future__ import annotations

from dataclasses import dataclass

from .mana import ManaProfile
from .models import Deck
from .ports import ComboReport
from .roles import Role, classify, game_changer_category

BRACKET_NAMES = {
    1: "Exhibition",
    2: "Battlecruiser",
    3: "Clash",
    4: "High-Power",
    5: "Unlimited",
}
GAME_CHANGER_LIMIT = {1: 0, 2: 0, 3: 3, 4: 6, 5: 99}
FAST_MANA_LIMIT = {1: 0, 2: 0, 3: 0, 4: 3, 5: 99}
EXTRA_TURN_LIMIT = {1: 1, 2: 1, 3: 1, 4: 99, 5: 99}


@dataclass(frozen=True, slots=True)
class BracketFactors:
    game_changers: tuple[tuple[str, str], ...]
    """(card name, category) of each Game Changer."""
    two_card_combos: int
    extra_turns: tuple[str, ...]
    land_denial: tuple[str, ...]
    tutors: tuple[str, ...]

    @property
    def fast_mana(self) -> int:
        return sum(
            1 for _, category in self.game_changers if category == "permanent_fast_mana"
        )


@dataclass(frozen=True, slots=True)
class BracketEstimate:
    bracket: int
    reasons: tuple[str, ...]
    factors: BracketFactors

    @property
    def name(self) -> str:
        return BRACKET_NAMES[self.bracket]


@dataclass(frozen=True, slots=True)
class PowerContribution:
    label: str
    value: float
    """Saturated strength of the factor, 0 to 1."""
    weight: float
    points: float
    detail: str


@dataclass(frozen=True, slots=True)
class PowerScore:
    score: float
    contributions: tuple[PowerContribution, ...]


def bracket_factors(deck: Deck, combos: ComboReport | None) -> BracketFactors:
    gcs: list[tuple[str, str]] = []
    extra: list[str] = []
    denial: list[str] = []
    tutors: list[str] = []
    for entry in deck.cards():
        card = entry.card
        category = game_changer_category(card)
        if category is not None:
            gcs.append((card.name, category))
        roles = classify(card)
        if Role.EXTRA_TURN in roles:
            extra.extend([card.name] * entry.quantity)
        if Role.LAND_DENIAL in roles:
            denial.append(card.name)
        if Role.TUTOR in roles:
            tutors.append(card.name)
    two = sum(1 for combo in combos.included if combo.two_card) if combos else 0
    return BracketFactors(tuple(gcs), two, tuple(extra), tuple(denial), tuple(tutors))


def bracket_violations(factors: BracketFactors, bracket: int) -> list[str]:
    """Why a deck does not fit a bracket, empty when it does."""
    reasons: list[str] = []
    gc = len(factors.game_changers)
    if gc > GAME_CHANGER_LIMIT[bracket]:
        reasons.append(
            f"{gc} Game Changer(s) : {GAME_CHANGER_LIMIT[bracket]} au maximum."
        )
    if factors.fast_mana > FAST_MANA_LIMIT[bracket]:
        reasons.append(
            f"{factors.fast_mana} fast mana permanent(s) : "
            f"{FAST_MANA_LIMIT[bracket]} au maximum."
        )
    if factors.two_card_combos and bracket <= 3:
        reasons.append(
            f"{factors.two_card_combos} combo(s) à deux cartes : "
            "interdits avant le bracket 4."
        )
    if len(factors.extra_turns) > EXTRA_TURN_LIMIT[bracket]:
        reasons.append(
            f"{len(factors.extra_turns)} cartes de tours supplémentaires : "
            "1 au maximum."
        )
    if factors.land_denial and bracket <= 4:
        reasons.append("Destruction massive de terrains : réservée au bracket 5.")
    return reasons


def estimate_bracket(factors: BracketFactors) -> BracketEstimate:
    """The lowest bracket (2 to 5) whose limits the deck respects.

    Bracket 1 is a matter of intent and theme, so it is never estimated.
    """
    for bracket in (2, 3, 4, 5):
        if not bracket_violations(factors, bracket):
            lower = bracket_violations(factors, bracket - 1) if bracket > 2 else []
            return BracketEstimate(bracket, tuple(lower), factors)
    return BracketEstimate(5, (), factors)


def _saturate(value: float, half: float) -> float:
    """0 for nothing, 0.5 at ``half``, approaching 1: no factor can dominate."""
    return value / (value + half) if value > 0 else 0.0


def _cheap(deck: Deck, roles: set[Role], max_mv: float = 2) -> int:
    return sum(
        entry.quantity
        for entry in deck.main
        if entry.card.cmc <= max_mv
        and not entry.card.is_land
        and classify(entry.card) & roles
    )


def _count(deck: Deck, role: Role) -> int:
    return sum(entry.quantity for entry in deck.main if role in classify(entry.card))


def power_score(
    deck: Deck,
    profile: ManaProfile,
    factors: BracketFactors,
    combos: ComboReport | None,
) -> PowerScore:
    """1 + 9 × the weighted mean of saturated factors."""
    combo_weight = (
        sum(2 / max(2, len(combo.cards)) for combo in combos.included)
        if combos
        else 0.0
    )
    speed = (
        max(0.0, min(1.0, (4.2 - profile.average_mv) / 2.0))
        if profile.average_mv
        else 0.0
    )
    consistency = profile.land_drop_odds[3] if len(profile.land_drop_odds) > 3 else 0.0
    factors_list = (
        ("Vitesse (MV moyenne)", speed, 1.5, f"MV moyenne {profile.average_mv:.2f}"),
        (
            "Fast mana",
            _saturate(_count(deck, Role.FAST_MANA), 2),
            1.0,
            f"{_count(deck, Role.FAST_MANA)} carte(s)",
        ),
        (
            "Rampe à faible coût",
            _saturate(_cheap(deck, {Role.RAMP}), 6),
            1.0,
            f"{_cheap(deck, {Role.RAMP})} carte(s) à MV ≤ 2",
        ),
        (
            "Tuteurs",
            _saturate(len(factors.tutors), 3),
            1.2,
            f"{len(factors.tutors)} carte(s)",
        ),
        (
            "Interaction efficace",
            _saturate(_cheap(deck, {Role.REMOVAL, Role.COUNTER}), 6),
            1.2,
            f"{_cheap(deck, {Role.REMOVAL, Role.COUNTER})} carte(s) à MV ≤ 2",
        ),
        (
            "Pioche",
            _saturate(_count(deck, Role.DRAW), 8),
            0.8,
            f"{_count(deck, Role.DRAW)} carte(s)",
        ),
        (
            "Combos",
            _saturate(combo_weight, 1),
            1.3,
            f"{len(combos.included) if combos else 0} combo(s), "
            f"dont {factors.two_card_combos} à deux cartes",
        ),
        (
            "Game Changers",
            _saturate(len(factors.game_changers), 3),
            1.0,
            f"{len(factors.game_changers)} carte(s)",
        ),
        (
            "Régularité",
            consistency,
            0.6,
            f"{consistency:.0%} de chances d'avoir 4 terrains au tour 4",
        ),
    )
    total_weight = sum(weight for _, _, weight, _ in factors_list)
    contributions = tuple(
        PowerContribution(
            label, value, weight, 9 * weight * value / total_weight, detail
        )
        for label, value, weight, detail in factors_list
    )
    score = 1 + sum(item.points for item in contributions)
    return PowerScore(round(score, 1), contributions)
