"""Roles, mana metrics, bracket, power and weaknesses of a deck."""

from __future__ import annotations

from math import comb

import pytest

from app.core.deck_analysis.mana import (
    at_least,
    colored_pips,
    karsten_lands,
    mana_profile,
    playability,
    produced_colors,
    required_sources,
)
from app.core.deck_analysis.models import CardFace
from app.core.deck_analysis.ports import Combo, ComboReport
from app.core.deck_analysis.power import (
    bracket_explanation,
    bracket_factors,
    bracket_violations,
    estimate_bracket,
    pace_index,
    power_score,
)
from app.core.deck_analysis.roles import (
    Role,
    classify,
    game_changer_category,
    removal_reach,
)
from app.core.deck_analysis.weaknesses import Level, find_weaknesses
from tests.deck_analysis_cards import card, deck, filler


@pytest.mark.parametrize(
    ("name", "type_line", "text", "produced", "expected"),
    [
        (
            "Rampant Growth",
            "Sorcery",
            "Search your library for a basic land card, put that "
            "card onto the battlefield tapped, then shuffle.",
            "",
            {Role.RAMP},
        ),
        ("Llanowar Elves", "Creature — Elf Druid", "{T}: Add {G}.", "G", {Role.RAMP}),
        ("Harmonize", "Sorcery", "Draw three cards.", "", {Role.DRAW}),
        (
            "Beast Within",
            "Instant",
            "Destroy target permanent. Its controller creates a 3/3 "
            "green Beast creature token.",
            "",
            {Role.REMOVAL},
        ),
        (
            "Wrath of God",
            "Sorcery",
            "Destroy all creatures. They can't be regenerated.",
            "",
            {Role.WIPE},
        ),
        ("Counterspell", "Instant", "Counter target spell.", "", {Role.COUNTER}),
        (
            "Demonic Tutor",
            "Sorcery",
            "Search your library for a card, put that card into "
            "your hand, then shuffle.",
            "",
            {Role.TUTOR},
        ),
        (
            "Heroic Intervention",
            "Instant",
            "Permanents you control gain hexproof and "
            "indestructible until end of turn.",
            "",
            {Role.PROTECTION},
        ),
        (
            "Eternal Witness",
            "Creature — Human Shaman",
            "When this creature enters, return "
            "target card from your graveyard to your hand.",
            "",
            {Role.RECURSION},
        ),
        (
            "Time Warp",
            "Sorcery",
            "Target player takes an extra turn after this one.",
            "",
            {Role.EXTRA_TURN},
        ),
        ("Armageddon", "Sorcery", "Destroy all lands.", "", {Role.LAND_DENIAL}),
        (
            "Mana Vault",
            "Artifact",
            "{T}: Add {C}{C}{C}.",
            "C",
            {Role.RAMP, Role.FAST_MANA},
        ),
        (
            "Approach",
            "Sorcery",
            "If this spell was cast from your hand, you win the game.",
            "",
            {Role.WINCON},
        ),
    ],
)
def test_roles_are_read_from_oracle_text(
    name: str, type_line: str, text: str, produced: str, expected: set[Role]
) -> None:
    assert classify(card(name, type_line, text=text, produced=produced)) == expected


def test_reanimation_of_a_graveyard_card_is_not_removal() -> None:
    reanimate = card(
        "Reanimate",
        "Sorcery",
        text="Put target creature card from a graveyard "
        "onto the battlefield under your control. You lose life equal to its "
        "mana value.",
    )
    assert Role.REMOVAL not in classify(reanimate)
    assert Role.RECURSION in classify(reanimate)


def test_removal_reach_names_the_answered_types() -> None:
    naturalize = card(
        "Naturalize", "Instant", text="Destroy target artifact or enchantment."
    )
    assert removal_reach(naturalize) == {"artifact", "enchantment"}


def test_pips_split_hybrid_and_halve_phyrexian() -> None:
    assert colored_pips(card("A", cost="{2}{G}{G}")) == {"G": 2}
    assert colored_pips(card("B", cost="{W/U}")) == {"W": 0.5, "U": 0.5}
    assert colored_pips(card("C", cost="{G/P}")) == {"G": 0.5}


def test_fetch_lands_count_as_sources_of_what_they_find() -> None:
    fetch = card(
        "Wooded Foothills",
        "Land",
        text="{T}, Pay 1 life, Sacrifice this land: "
        "Search your library for a Mountain or Forest card, put it onto the "
        "battlefield, then shuffle.",
    )
    assert produced_colors(fetch, frozenset("RG")) == {"R", "G"}
    wilds = card(
        "Evolving Wilds",
        "Land",
        text="{T}, Sacrifice this land: Search your "
        "library for a basic land card, put it onto the battlefield tapped.",
    )
    assert produced_colors(wilds, frozenset("WG")) == {"W", "G"}


def test_hypergeometric_matches_hand_computation() -> None:
    # P(at least one of 10 successes in 7 cards from 99).
    expected = 1 - comb(89, 7) / comb(99, 7)
    assert at_least(99, 10, 7, 1) == pytest.approx(expected)
    assert at_least(99, 0, 7, 1) == 0
    assert at_least(99, 10, 7, 0) == 1


def test_karsten_formula() -> None:
    assert karsten_lands(3.0, 0) == 40  # 41 clamped
    assert karsten_lands(1.0, 20) == 32  # 29 clamped
    assert karsten_lands(3.0, 10) == 38
    assert karsten_lands(2.0, 12) == 34


def test_profile_counts_curve_lands_and_sources() -> None:
    elf = card(
        "Llanowar Elves",
        cost="{G}",
        cmc=1,
        text="{T}: Add {G}.",
        identity="G",
        produced="G",
    )
    mdfc = card(
        "Turntimber Symbiosis",
        "Sorcery // Land",
        cmc=7,
        identity="G",
        layout="modal_dfc",
        faces=(
            CardFace(
                name="Turntimber Symbiosis",
                type_line="Sorcery",
                mana_cost="{4}{G}{G}{G}",
            ),
            CardFace(name="Turntimber, Serpentine Wood", type_line="Land"),
        ),
    )
    profile = mana_profile(deck(elf, mdfc, lands=35))
    assert profile.lands == 35
    assert profile.mdfc_lands == 1
    assert profile.sources["G"] == 36
    assert profile.curve["creature"][1] == 1
    assert profile.curve["sorcery"][7] == 1
    assert sum(profile.opening_lands) == pytest.approx(1)


def test_bracket_follows_game_changers_combos_and_land_denial() -> None:
    plain = deck(lands=36)
    assert estimate_bracket(bracket_factors(plain, None)).bracket == 2
    three = deck(
        card("Rhystic Study", "Enchantment", game_changer=True),
        card("Demonic Tutor", "Sorcery", game_changer=True),
        card("Smothering Tithe", "Enchantment", game_changer=True),
        lands=36,
    )
    assert estimate_bracket(bracket_factors(three, None)).bracket == 3
    fast = deck(card("Mana Vault", "Artifact", game_changer=True), lands=36)
    assert estimate_bracket(bracket_factors(fast, None)).bracket == 4
    seven = deck(
        *(card(f"GC {i}", "Artifact", game_changer=True) for i in range(7)), lands=36
    )
    assert estimate_bracket(bracket_factors(seven, None)).bracket == 5
    combo = ComboReport(included=(Combo("1-2", ("A", "B"), ("Infinite mana",)),))
    assert estimate_bracket(bracket_factors(plain, combo)).bracket == 4
    mld = deck(card("Armageddon", "Sorcery", text="Destroy all lands."), lands=36)
    estimate = estimate_bracket(bracket_factors(mld, None))
    assert estimate.bracket == 5
    assert any(
        "terrains" in reason for reason in bracket_violations(estimate.factors, 4)
    )


def test_power_score_is_bounded_and_explained() -> None:
    found = deck(lands=36)
    profile = mana_profile(found)
    score = power_score(found, profile, bracket_factors(found, None), None)
    assert 1 <= score.score <= 10
    assert score.score == pytest.approx(
        1 + sum(item.points for item in score.contributions), abs=0.05
    )


def test_weaknesses_flag_missing_roles_and_lands() -> None:
    found = deck(lands=25)
    weaknesses = find_weaknesses(found, mana_profile(found), has_combos=False)
    titles = [weakness.title for weakness in weaknesses]
    assert weaknesses[0].level == Level.CRITICAL
    assert any(title.startswith("Terrains : 25") for title in titles)
    assert any(title.startswith("Rampe : 0") for title in titles)
    assert "Aucune réponse aux artefacts" in titles
    good = deck(lands=40)
    assert all(
        not w.title.startswith("Terrains")
        for w in find_weaknesses(good, mana_profile(good), has_combos=True)
    )


def test_free_spells_are_always_castable_on_time() -> None:
    mox = card(
        "Mox Opal",
        "Legendary Artifact",
        cmc=0,
        text="Metalcraft — {T}: Add one mana of any color.",
    )
    petal = card("Gitaxian Probe", "Sorcery", cost="{U/P}", cmc=1)
    elf = card("Elvish Mystic", cost="{G}", cmc=1, identity="G")
    profile = mana_profile(deck(mox, elf, lands=36))
    assert playability(mox, profile) == 1.0
    assert playability(elf, profile) < 1.0
    assert 0 < playability(petal, profile) <= 1.0
    assert required_sources(petal, profile.sources) == {}
    hybrid = card("Kitchen Finks", cost="{1}{G/W}{G/W}", cmc=3)
    assert required_sources(hybrid, {"G": 20, "W": 3}) == {"G": 2}
    assert (
        required_sources(card("Spectral Procession", cost="{2/W}{2/W}{2/W}"), {}) == {}
    )


def test_animate_dead_is_recursion() -> None:
    aura = card(
        "Animate Dead",
        "Enchantment — Aura",
        text="Enchant creature card in a graveyard\nWhen Animate Dead enters, if "
        "it's on the battlefield, it loses \"enchant creature card in a "
        'graveyard" and gains "enchant creature put onto the battlefield with '
        'Animate Dead." Return enchanted creature card to the battlefield under '
        "your control and attach Animate Dead to it.",
    )
    assert Role.RECURSION in classify(aura)


def test_multi_face_game_changers_keep_their_category() -> None:
    tergrid = card(
        "Tergrid, God of Fright // Tergrid's Lantern",
        "Legendary Creature — God // Legendary Artifact",
        game_changer=True,
    )
    assert game_changer_category(tergrid) == "disruption"
    assert game_changer_category(card("Unlisted Card", game_changer=True)) == "other"
    assert game_changer_category(card("Grizzly Bears")) is None


def test_pace_raises_a_fast_deck_without_game_changers_to_bracket_3() -> None:
    # 34 lands, 30 one-mana creatures, 4 protection spells: 2 + 1 + 1 + 1 + 1 points.
    ones = [filler(i, cmc=1) for i in range(30)]
    shields = [
        card(
            f"Shield {i}",
            "Instant",
            cost="{W}",
            cmc=1,
            text="Target creature "
            "you control gains hexproof and indestructible until end of turn.",
        )
        for i in range(4)
    ]
    fast = deck(*ones, *shields, lands=34)
    profile = mana_profile(fast)
    factors = bracket_factors(fast, None)
    pace = pace_index(fast, profile, factors)
    assert pace.maximum == 7
    assert pace.points >= 4 and pace.bracket == 3
    estimate = estimate_bracket(factors, pace)
    assert estimate.bracket == 2 and estimate.suggested == 3
    text = bracket_explanation(estimate)
    assert "Bracket estimé : 3" in text and "bracket 2 au minimum" in text
    assert f"{pace.points}/7 points, le deck joue comme un bracket 3" in text
    assert "✔ Courbe basse (2/2)" in text and "✗ Tuteurs (0/1)" in text

    slow = deck(lands=37)
    slow_pace = pace_index(slow, mana_profile(slow), bracket_factors(slow, None))
    assert slow_pace.points < 4
    assert estimate_bracket(bracket_factors(slow, None), slow_pace).suggested == 2


def test_pace_never_lowers_the_rules_floor() -> None:
    gcs = [card(f"Changer {i}", "Artifact", game_changer=True) for i in range(7)]
    heavy = deck(*gcs, lands=36)
    factors = bracket_factors(heavy, None)
    estimate = estimate_bracket(
        factors, pace_index(heavy, mana_profile(heavy), factors)
    )
    assert estimate.bracket == 5 and estimate.suggested == 5
