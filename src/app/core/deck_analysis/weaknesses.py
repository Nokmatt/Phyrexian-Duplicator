"""Role targets of a balanced Commander deck and the weaknesses they reveal.

Default targets come from common deckbuilding templates (The Command Zone,
2025; KrakenTheMeta): they are starting points, not rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .mana import ManaProfile
from .models import COLOR_NAMES, Deck
from .roles import ROLE_LABELS, Role, classify, removal_reach


@dataclass(frozen=True, slots=True)
class Target:
    minimum: int
    maximum: int | None = None


DEFAULT_TARGETS: dict[Role, Target] = {
    Role.RAMP: Target(10, 14),
    Role.DRAW: Target(10, 14),
    Role.REMOVAL: Target(10, 14),
    Role.WIPE: Target(3, 6),
    Role.PROTECTION: Target(2),
    Role.RECURSION: Target(2),
}


class Level(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


LEVEL_ORDER = {Level.CRITICAL: 0, Level.WARNING: 1, Level.INFO: 2}


@dataclass(frozen=True, slots=True)
class Weakness:
    level: Level
    title: str
    detail: str
    role: Role | None = None


def role_counts(deck: Deck) -> dict[Role, int]:
    counts = dict.fromkeys(Role, 0)
    for entry in deck.main:
        for role in classify(entry.card):
            counts[role] += entry.quantity
    return counts


def deficits(
    counts: dict[Role, int],
    profile: ManaProfile,
    targets: dict[Role, Target] = DEFAULT_TARGETS,
) -> dict[Role, int]:
    """Missing cards per role (lands included), only for the roles below target."""
    missing = {
        role: target.minimum - counts[role]
        for role, target in targets.items()
        if counts[role] < target.minimum
    }
    lands = profile.lands + profile.mdfc_lands
    if lands < profile.recommended_lands:
        missing[Role.LAND] = profile.recommended_lands - lands
    return missing


def surpluses(
    counts: dict[Role, int],
    profile: ManaProfile,
    targets: dict[Role, Target] = DEFAULT_TARGETS,
) -> dict[Role, int]:
    extra = {
        role: counts[role] - target.maximum
        for role, target in targets.items()
        if target.maximum is not None and counts[role] > target.maximum
    }
    lands = profile.lands + profile.mdfc_lands
    if lands > profile.recommended_lands + 2:
        extra[Role.LAND] = lands - profile.recommended_lands
    return extra


def _role_weaknesses(
    counts: dict[Role, int], targets: dict[Role, Target]
) -> list[Weakness]:
    found: list[Weakness] = []
    for role, target in targets.items():
        count = counts[role]
        if count >= target.minimum:
            continue
        level = Level.CRITICAL if count < target.minimum / 2 else Level.WARNING
        bounds = (
            f"{target.minimum}–{target.maximum}"
            if target.maximum
            else f"au moins {target.minimum}"
        )
        found.append(
            Weakness(
                level,
                f"{ROLE_LABELS[role]} : {count} carte(s)",
                f"Cible : {bounds}.",
                role,
            )
        )
    return found


def _mana_weaknesses(profile: ManaProfile) -> list[Weakness]:
    found: list[Weakness] = []
    lands = profile.lands + profile.mdfc_lands
    if lands < profile.recommended_lands - 1:
        level = (
            Level.CRITICAL if lands < profile.recommended_lands - 4 else Level.WARNING
        )
        found.append(
            Weakness(
                level,
                f"Terrains : {lands}",
                "La formule de Frank Karsten en recommande "
                f"{profile.recommended_lands} pour "
                f"une MV moyenne de {profile.average_mv:.2f}.",
                Role.LAND,
            )
        )
    elif lands > profile.recommended_lands + 3:
        found.append(
            Weakness(
                Level.INFO,
                f"Terrains : {lands}",
                f"Risque d'engorgement : {profile.recommended_lands} recommandés.",
                Role.LAND,
            )
        )
    if profile.average_mv > 3.5:
        level = Level.CRITICAL if profile.average_mv > 4.0 else Level.WARNING
        found.append(
            Weakness(
                level,
                f"MV moyenne élevée : {profile.average_mv:.2f}",
                "Visez environ 3 : le deck risque de jouer trop lentement.",
            )
        )
    for color, odds in profile.color_odds.items():
        if odds[2] < 0.85:
            found.append(
                Weakness(
                    Level.WARNING,
                    f"{COLOR_NAMES[color]} : {profile.sources[color]} sources",
                    f"{profile.pips.get(color, 0):.0f} symboles "
                    f"{COLOR_NAMES[color].lower()}s demandés ; "
                    f"{odds[2]:.0%} de chances d'avoir cette couleur au tour 3.",
                )
            )
    keep = sum(profile.opening_lands[2:6])
    if keep < 0.75:
        found.append(
            Weakness(
                Level.WARNING,
                f"Mains de départ : {keep:.0%} gardables",
                "Probabilité d'avoir 2 à 5 terrains en main de départ.",
            )
        )
    return found


def find_weaknesses(
    deck: Deck,
    profile: ManaProfile,
    *,
    has_combos: bool,
    targets: dict[Role, Target] = DEFAULT_TARGETS,
) -> list[Weakness]:
    counts = role_counts(deck)
    found = _role_weaknesses(counts, targets) + _mana_weaknesses(profile)
    reach: set[str] = set()
    for entry in deck.main:
        reach |= removal_reach(entry.card)
    for kind, label in (
        ("artifact", "artefacts"),
        ("enchantment", "enchantements"),
        ("creature", "créatures"),
    ):
        if kind not in reach:
            found.append(
                Weakness(
                    Level.WARNING,
                    f"Aucune réponse aux {label}",
                    "Aucune carte du deck ne détruit, n'exile ni ne renvoie "
                    f"les {label}.",
                )
            )
    if counts[Role.WINCON] == 0 and not has_combos:
        found.append(
            Weakness(
                Level.INFO,
                "Aucune condition de victoire identifiée",
                "Ni finisher reconnu ni combo détecté : vérifiez comment le deck "
                "conclut ses parties.",
            )
        )
    found.sort(key=lambda weakness: LEVEL_ORDER[weakness.level])
    return found
