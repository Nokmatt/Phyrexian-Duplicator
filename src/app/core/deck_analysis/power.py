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

These limits are only a floor: the official descriptions also expect games
of about 9, 8, 7 and 5 turns in brackets 1 to 4, which no card list checks.
The pace index adds that side. Its criteria and thresholds were measured on
450 public Moxfield decks rated by their authors (December 2026): among the
decks the rules place in bracket 2, a pace of 4 points or more separates the
ones rated 3 about 60 % of the time, so it is shown as an indication beside
the rules, never in place of them. It never suggests more than bracket 3:
the same data showed no pace signal between brackets 3 and 4.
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


PACE_THRESHOLD = 4
"""Pace points from which a deck plays like a bracket 3."""
PACE_BRACKET = 3


@dataclass(frozen=True, slots=True)
class PaceCriterion:
    label: str
    points: int
    """Points earned, 0 when the criterion is not met."""
    maximum: int
    detail: str


@dataclass(frozen=True, slots=True)
class PaceIndex:
    """How fast and efficient the deck looks, beyond the bracket rules."""

    criteria: tuple[PaceCriterion, ...]

    @property
    def points(self) -> int:
        return sum(item.points for item in self.criteria)

    @property
    def maximum(self) -> int:
        return sum(item.maximum for item in self.criteria)

    @property
    def bracket(self) -> int:
        """The bracket the deck plays like by its pace (2 or 3)."""
        return PACE_BRACKET if self.points >= PACE_THRESHOLD else 2


@dataclass(frozen=True, slots=True)
class BracketEstimate:
    bracket: int
    """The lowest bracket whose rules the deck respects: a floor."""
    reasons: tuple[str, ...]
    factors: BracketFactors
    pace: PaceIndex | None = None

    @property
    def name(self) -> str:
        return BRACKET_NAMES[self.bracket]

    @property
    def suggested(self) -> int:
        """The rules floor, raised to the bracket the deck's pace suggests."""
        return max(self.bracket, self.pace.bracket if self.pace else self.bracket)

    @property
    def suggested_name(self) -> str:
        return BRACKET_NAMES[self.suggested]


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


def estimate_bracket(
    factors: BracketFactors, pace: PaceIndex | None = None
) -> BracketEstimate:
    """The lowest bracket (2 to 5) whose limits the deck respects.

    Bracket 1 is a matter of intent and theme, so it is never estimated.
    """
    for bracket in (2, 3, 4, 5):
        if not bracket_violations(factors, bracket):
            lower = bracket_violations(factors, bracket - 1) if bracket > 2 else []
            return BracketEstimate(bracket, tuple(lower), factors, pace)
    return BracketEstimate(5, (), factors, pace)


def _criterion(
    label: str, steps: tuple[tuple[bool, int], ...], detail: str
) -> PaceCriterion:
    """The points of the first step met, out of the best step's points."""
    points = next((points for met, points in steps if met), 0)
    return PaceCriterion(label, points, max(points for _, points in steps), detail)


def pace_index(deck: Deck, profile: ManaProfile, factors: BracketFactors) -> PaceIndex:
    """Seven points of speed and efficiency read from the deck list."""
    spells = [entry for entry in deck.main if not entry.card.is_land]
    cheap = sum(entry.quantity for entry in spells if entry.card.cmc <= 1)
    bears = sum(
        entry.quantity
        for entry in spells
        if entry.card.is_creature and entry.card.cmc <= 2
    )
    protection = _count(deck, Role.PROTECTION)
    lands = profile.lands + profile.mdfc_lands
    mv = profile.average_mv
    tutors = len(factors.tutors)
    return PaceIndex(
        (
            _criterion(
                "Courbe basse",
                ((0 < mv <= 2.6, 2), (0 < mv <= 3.0, 1)),
                f"MV moyenne {mv:.2f} (1 point à ≤ 3,0 ; 2 à ≤ 2,6)",
            ),
            _criterion(
                "Sorts à 0 ou 1 mana",
                ((cheap >= 10, 1),),
                f"{cheap} carte(s), 10 ou plus attendues",
            ),
            _criterion(
                "Créatures à 2 mana ou moins",
                ((bears >= 12, 1),),
                f"{bears} créature(s), 12 ou plus attendues",
            ),
            _criterion(
                "Tuteurs",
                ((tutors >= 2, 1),),
                f"{tutors} tuteur(s), 2 ou plus attendus",
            ),
            _criterion(
                "Protection",
                ((protection >= 4, 1),),
                f"{protection} carte(s), 4 ou plus attendues",
            ),
            _criterion(
                "Base de mana resserrée",
                ((lands <= 35, 1),),
                f"{lands} terrains, 35 ou moins attendus",
            ),
        )
    )


def bracket_explanation(estimate: BracketEstimate) -> str:
    """How the estimated bracket was reached, written for the player."""
    lines = [
        f"Bracket estimé : {estimate.suggested} – {estimate.suggested_name}",
        "",
        f"1. Règles officielles : bracket {estimate.bracket} au minimum.",
        "   Game Changers, combos à deux cartes, tours supplémentaires",
        "   et destruction massive de terrains fixent ce plancher.",
    ]
    lines += [f"   • {reason}" for reason in estimate.reasons]
    pace = estimate.pace
    if pace is not None:
        verdict = (
            f"le deck joue comme un bracket {pace.bracket}"
            if pace.bracket > estimate.bracket
            else "rien à ajouter aux règles"
        )
        lines += [
            "",
            f"2. Allure : {pace.points}/{pace.maximum} points, {verdict}.",
            f"   À partir de {PACE_THRESHOLD} points, un deck que les règles placent",
            f"   en 2 passe en {PACE_BRACKET}. L'allure ne fait jamais descendre un",
            f"   deck et ne propose jamais plus que {PACE_BRACKET}.",
        ]
        lines += [
            f"   {'✔' if item.points else '✗'} {item.label} "
            f"({item.points}/{item.maximum}) : {item.detail}"
            for item in pace.criteria
        ]
        lines += [
            "",
            "Seuils choisis sur 450 decks Moxfield, en comparant le bracket",
            "déclaré par leurs auteurs : l'allure voit juste environ 6 fois",
            "sur 10. Le prix n'est pas pris en compte : un deck bon marché",
            "peut être rapide.",
        ]
    return "\n".join(lines)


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
