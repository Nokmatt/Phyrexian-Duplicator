"""Cards to cut and cards to add, paired as swaps that keep the deck at 100.

Adds come from the commander's community data (EDHREC). A candidate is kept
only if it is legal, in the commander's colors, not already in the deck and
allowed by the target bracket. Its score is::

    synergy + 0.8 × inclusion + 0.5 × (fills a missing role) − 0.1 × max(0, MV − 4)

Cuts rank the deck's cards the other way round. Cards that break the rules or
the target bracket come first, whatever their score.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .legality import LegalityIssue
from .mana import ManaProfile
from .models import Deck, OracleCard
from .ports import ComboReport, CommanderStats, CommunityCard, community_card
from .power import EXTRA_TURN_LIMIT, FAST_MANA_LIMIT, GAME_CHANGER_LIMIT, BracketFactors
from .roles import ROLE_LABELS, Role, classify, game_changer_category
from .weaknesses import deficits, surpluses

MAX_ADDS = 30
MAX_CUTS = 30
MIN_CUT_SCORE = 0.5
ABSENT_CUT_SCORE = 0.55
MIN_ADD_SCORE = 0.4
_KEY_ROLES = (
    Role.LAND,
    Role.RAMP,
    Role.DRAW,
    Role.REMOVAL,
    Role.WIPE,
    Role.PROTECTION,
    Role.RECURSION,
    Role.COUNTER,
    Role.TUTOR,
)


@dataclass(frozen=True, slots=True)
class Suggestion:
    card: OracleCard
    score: float
    reasons: tuple[str, ...]
    roles: frozenset[Role]
    synergy: float | None
    inclusion: float | None
    forced: bool = False


@dataclass(frozen=True, slots=True)
class Swap:
    cut: Suggestion | None
    add: Suggestion | None


@dataclass(frozen=True, slots=True)
class Recommendations:
    cuts: tuple[Suggestion, ...]
    adds: tuple[Suggestion, ...]
    swaps: tuple[Swap, ...]


def _percent(value: float) -> str:
    return f"{value:.0%}"


def _bracket_blocked(
    card: OracleCard, roles: frozenset[Role], factors: BracketFactors, target: int
) -> bool:
    category = game_changer_category(card)
    if category is not None:
        if len(factors.game_changers) >= GAME_CHANGER_LIMIT[target]:
            return True
        if (
            category == "permanent_fast_mana"
            and factors.fast_mana >= FAST_MANA_LIMIT[target]
        ):
            return True
    if Role.LAND_DENIAL in roles and target <= 4:
        return True
    return (
        Role.EXTRA_TURN in roles
        and len(factors.extra_turns) >= EXTRA_TURN_LIMIT[target]
    )


def _add_score(
    card: OracleCard,
    community: CommunityCard,
    roles: frozenset[Role],
    missing: Mapping[Role, int],
) -> tuple[float, tuple[str, ...], frozenset[Role]]:
    fills = frozenset(role for role in roles if role in missing)
    score = community.synergy + 0.8 * community.inclusion + (0.5 if fills else 0.0)
    score -= 0.1 * max(0.0, card.cmc - 4)
    reasons = [
        f"Présente dans {_percent(community.inclusion)} des decks du commandant",
        f"Synergie {community.synergy:+.0%}",
    ]
    if fills:
        reasons.append(
            "Comble : " + ", ".join(ROLE_LABELS[role] for role in sorted(fills))
        )
    return score, tuple(reasons), fills


def suggest_adds(
    deck: Deck,
    stats: CommanderStats | None,
    candidates: Mapping[str, OracleCard],
    missing: Mapping[Role, int],
    factors: BracketFactors,
    target: int,
    budget: float | None = None,
) -> list[Suggestion]:
    if stats is None:
        return []
    present = deck.names()
    identity = deck.identity
    adds: list[Suggestion] = []
    for community in stats.cards:
        card = candidates.get(community.name.casefold())
        if card is None or card.name.casefold() in present or card.is_basic:
            continue
        if (
            card.commander_legality != "legal"
            or not set(card.color_identity) <= identity
        ):
            continue
        roles = classify(card)
        if _bracket_blocked(card, roles, factors, target):
            continue
        if budget is not None and (card.price or 0.0) > budget:
            continue
        if Role.LAND in roles and Role.LAND not in missing and not card.is_mdfc_land:
            continue
        score, reasons, _ = _add_score(card, community, roles, missing)
        adds.append(
            Suggestion(
                card, score, reasons, roles, community.synergy, community.inclusion
            )
        )
    adds.sort(key=lambda item: item.score, reverse=True)
    return adds[:MAX_ADDS]


def _forced_cut(
    card: OracleCard,
    issues: Mapping[str, list[LegalityIssue]],
    factors: BracketFactors,
    target: int,
    combo_cards: Mapping[str, int],
    over_gc: int,
) -> str | None:
    found = issues.get(card.name.casefold())
    if found:
        return f"Illégale ({found[0].rule}) : {found[0].message}"
    roles = classify(card)
    if Role.LAND_DENIAL in roles and target <= 4:
        return "Destruction massive de terrains : interdite sous le bracket 5"
    if Role.EXTRA_TURN in roles and len(factors.extra_turns) > EXTRA_TURN_LIMIT[target]:
        return f"Tours supplémentaires : 1 au maximum en bracket {target}"
    if over_gc > 0 and game_changer_category(card) is not None:
        return f"Game Changer en trop pour le bracket {target}"
    if target <= 3 and combo_cards.get(card.name.casefold(), 0):
        return "Pièce d'un combo à deux cartes : interdit sous le bracket 4"
    return None


def _cut_score(
    card: OracleCard,
    community: CommunityCard | None,
    roles: frozenset[Role],
    missing: Mapping[Role, int],
    extra: Mapping[Role, int],
    combo_cards: Mapping[str, int],
) -> tuple[float, list[str]]:
    reasons: list[str] = []
    inclusion = community.inclusion if community else 0.0
    synergy = community.synergy if community else 0.0
    # EDHREC lists only the most played cards: an absent card is rare, but how
    # rare is unknown, so it ranks below the cards known to be rarely played.
    score = (1 - inclusion) * 0.8 - synergy if community else ABSENT_CUT_SCORE
    if community is None:
        reasons.append("Rare avec ce commandant (absente des listes EDHREC)")
    else:
        reasons.append(
            f"Présente dans {_percent(inclusion)} des decks, synergie {synergy:+.0%}"
        )
    if card.cmc > 4:
        score += 0.1 * (card.cmc - 4)
        reasons.append(f"MV élevée ({card.cmc:g})")
    key_roles = roles & set(_KEY_ROLES)
    if key_roles & set(missing):
        score -= 0.6
    elif key_roles and key_roles <= set(extra):
        score += 0.3
        reasons.append(
            "Rôle en excédent : " + ", ".join(ROLE_LABELS[r] for r in sorted(key_roles))
        )
    if combo_cards.get(card.name.casefold()):
        score -= 0.5
    if Role.WINCON in roles:
        score -= 0.3
    return score, reasons


def suggest_cuts(
    deck: Deck,
    stats: CommanderStats | None,
    issues: list[LegalityIssue],
    missing: Mapping[Role, int],
    extra: Mapping[Role, int],
    factors: BracketFactors,
    combos: ComboReport | None,
    target: int,
) -> list[Suggestion]:
    by_card: dict[str, list[LegalityIssue]] = {}
    for issue in issues:
        if issue.card:
            by_card.setdefault(issue.card.casefold(), []).append(issue)
    combo_cards: dict[str, int] = {}
    for combo in combos.included if combos else ():
        for name in combo.cards:
            combo_cards[name.casefold()] = combo_cards.get(name.casefold(), 0) + (
                2 if combo.two_card else 1
            )
    commanders = {entry.card.name.casefold() for entry in deck.commanders}
    two_card_pieces: dict[str, int] = {}
    for combo in combos.included if combos else ():
        pieces = [
            name.casefold() for name in combo.cards if name.casefold() not in commanders
        ]
        if combo.two_card and pieces:
            two_card_pieces[pieces[-1]] = 1
    community = stats.by_name() if stats else {}
    over_gc = len(factors.game_changers) - GAME_CHANGER_LIMIT[target]
    cuts: list[Suggestion] = []
    for entry in deck.main:
        card = entry.card
        roles = classify(card)
        info = community_card(community, card.name)
        forced = _forced_cut(card, by_card, factors, target, two_card_pieces, over_gc)
        if forced is None and (
            card.is_basic or (Role.LAND in roles and Role.LAND not in extra)
        ):
            continue
        score, reasons = _cut_score(card, info, roles, missing, extra, combo_cards)
        if forced is not None:
            score += 10
            reasons.insert(0, forced)
        cuts.append(
            Suggestion(
                card,
                score,
                tuple(reasons),
                roles,
                info.synergy if info else None,
                info.inclusion if info else None,
                forced=forced is not None,
            )
        )
    cuts.sort(key=lambda item: item.score, reverse=True)
    return cuts[:MAX_CUTS]


def pair_swaps(
    cuts: list[Suggestion], adds: list[Suggestion], deck_size: int
) -> list[Swap]:
    """Pair cuts and adds by shared role, then by close mana value.

    Forced cuts are always listed. A deck above 100 cards gets extra cuts, a
    deck below 100 extra adds; otherwise only beneficial swaps are kept.
    """
    balance = deck_size - 100
    remaining = list(adds)
    swaps: list[Swap] = []
    if balance < 0:
        swaps.extend(Swap(None, add) for add in remaining[:-balance])
        remaining = remaining[-balance:]
    for cut in cuts:
        best: Suggestion | None = None
        if remaining:
            shared = [
                add for add in remaining if add.roles & cut.roles & set(_KEY_ROLES)
            ]
            pool = shared or remaining
            best = (
                min(
                    pool, key=lambda add: (abs(add.card.cmc - cut.card.cmc), -add.score)
                )
                if shared
                else max(pool, key=lambda add: add.score)
            )
        if not cut.forced and (
            best is None or cut.score < MIN_CUT_SCORE or best.score < MIN_ADD_SCORE
        ):
            continue
        if best is not None:
            remaining.remove(best)
        swaps.append(Swap(cut, best))
    size = deck_size + sum(
        (swap.add is not None) - (swap.cut is not None) for swap in swaps
    )
    unpaired = [cut for cut in cuts if all(swap.cut is not cut for swap in swaps)]
    swaps.extend(Swap(cut, None) for cut in unpaired[: max(0, size - 100)])
    return swaps


def recommend(
    deck: Deck,
    profile: ManaProfile,
    counts: Mapping[Role, int],
    stats: CommanderStats | None,
    candidates: Mapping[str, OracleCard],
    issues: list[LegalityIssue],
    factors: BracketFactors,
    combos: ComboReport | None,
    target: int,
    budget: float | None = None,
) -> Recommendations:
    full_counts = dict(counts)
    missing = deficits(full_counts, profile)
    extra = surpluses(full_counts, profile)
    adds = suggest_adds(deck, stats, candidates, missing, factors, target, budget)
    cuts = suggest_cuts(deck, stats, issues, missing, extra, factors, combos, target)
    swaps = pair_swaps(cuts, adds, deck.size)
    return Recommendations(tuple(cuts), tuple(adds), tuple(swaps))
