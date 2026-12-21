"""Cards to cut and add never break the rules and keep the deck at 100."""

from __future__ import annotations

from app.core.deck_analysis.analysis import analyze, combos_after
from app.core.deck_analysis.models import OracleCard
from app.core.deck_analysis.ports import (
    Combo,
    ComboReport,
    CommanderStats,
    CommunityCard,
)
from tests.deck_analysis_cards import card, deck

RAMP = "{T}: Add {G}."


def stats(*cards: CommunityCard) -> CommanderStats:
    return CommanderStats("Omnath, Gardien", 1000, cards)


def candidates(*cards: OracleCard) -> dict[str, OracleCard]:
    return {c.name.casefold(): c for c in cards}


def test_adds_are_legal_new_in_colors_and_fit_the_bracket() -> None:
    elves = card(
        "Elvish Mystic", cost="{G}", cmc=1, text=RAMP, identity="G", produced="G"
    )
    blue = card("Rhystic Study", "Enchantment", cmc=3, identity="U", game_changer=True)
    banned = card("Primeval Titan", cmc=6, identity="G", legality="banned")
    gc = card(
        "Survival of the Fittest", "Enchantment", cmc=2, identity="G", game_changer=True
    )
    present = card("Filler 3", identity="G")
    community = stats(
        *(
            CommunityCard(c.name, 0.4, 0.6, 600)
            for c in (elves, blue, banned, gc, present)
        )
    )
    report = analyze(
        deck(lands=36),
        stats=community,
        combos=None,
        candidates=candidates(elves, blue, banned, gc, present),
        target_bracket=2,
    )
    names = [add.card.name for add in report.recommendations.adds]
    assert names == ["Elvish Mystic"]
    assert any("Rampe" in reason for reason in report.recommendations.adds[0].reasons)
    at_three = analyze(
        deck(lands=36),
        stats=community,
        combos=None,
        candidates=candidates(elves, gc),
        target_bracket=3,
    )
    assert {add.card.name for add in at_three.recommendations.adds} == {
        "Elvish Mystic",
        "Survival of the Fittest",
    }


def test_illegal_and_bracket_breaking_cards_are_forced_cuts() -> None:
    blue = card("Counterspell", "Instant", cmc=2, identity="U")
    turns = [
        card(
            f"Time Warp {i}",
            "Sorcery",
            text="Target player takes an extra turn after this one.",
        )
        for i in range(2)
    ]
    report = analyze(
        deck(blue, *turns, lands=36),
        stats=stats(),
        combos=None,
        candidates={},
        target_bracket=3,
    )
    forced = {cut.card.name for cut in report.recommendations.cuts if cut.forced}
    assert forced == {"Counterspell", "Time Warp 0", "Time Warp 1"}
    assert all(
        swap.cut is not None and swap.cut.forced
        for swap in report.recommendations.swaps
        if swap.cut
    )


def test_swaps_keep_100_cards_and_basics_are_never_cut() -> None:
    elves = card(
        "Elvish Mystic", cost="{G}", cmc=1, text=RAMP, identity="G", produced="G"
    )
    community = stats(CommunityCard("Elvish Mystic", 0.5, 0.8, 800))
    report = analyze(
        deck(lands=36),
        stats=community,
        combos=None,
        candidates=candidates(elves),
        target_bracket=4,
    )
    swaps = report.recommendations.swaps
    assert swaps and all(
        swap.cut is not None and swap.add is not None for swap in swaps
    )
    assert all(not swap.cut.card.is_basic for swap in swaps if swap.cut)
    removed = frozenset(swap.cut.card.name for swap in swaps if swap.cut)
    added = tuple(swap.add.card for swap in swaps if swap.add)
    assert report.deck.with_swaps(removed, added).size == 100


def test_a_short_deck_gets_adds_without_cuts() -> None:
    elves = card(
        "Elvish Mystic", cost="{G}", cmc=1, text=RAMP, identity="G", produced="G"
    )
    community = stats(CommunityCard("Elvish Mystic", 0.5, 0.8, 800))
    report = analyze(
        deck(lands=36, fill_to=99),
        stats=community,
        combos=None,
        candidates=candidates(elves),
        target_bracket=4,
    )
    assert any(
        swap.cut is None and swap.add is not None
        for swap in report.recommendations.swaps
    )


def test_combos_follow_swaps() -> None:
    a, b = card("Piece A"), card("Piece B")
    found = deck(a, lands=36)
    known = ComboReport(
        almost_included=(
            Combo("x", ("Piece A", "Piece B"), ("Win",), missing=("Piece B",)),
        )
    )
    after = combos_after(found.with_swaps(frozenset({"Filler 0"}), (b,)), known)
    assert after is not None and [combo.id for combo in after.included] == ["x"]
    removed = combos_after(found.with_swaps(frozenset({"Piece A"}), ()), known)
    assert removed is not None and not removed.included and not removed.almost_included
