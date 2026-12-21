"""Commander deck construction rules (CR 903 and 702.124)."""

from __future__ import annotations

from app.core.deck_analysis.legality import (
    Severity,
    can_be_commander,
    check_legality,
    valid_pair,
)
from app.core.deck_analysis.models import Deck, DeckEntry
from tests.deck_analysis_cards import basic, card, commander, deck


def rules(found: Deck) -> list[str]:
    return [
        issue.rule
        for issue in check_legality(found)
        if issue.severity == Severity.ERROR
    ]


def test_a_100_card_singleton_deck_in_colors_is_legal() -> None:
    assert check_legality(deck(lands=36)) == []


def test_99_cards_break_the_deck_size_rule() -> None:
    assert rules(deck(fill_to=99)) == ["903.5a"]


def test_duplicates_break_singleton_but_basics_and_any_number_cards_do_not() -> None:
    relentless = card(
        "Relentless Rats",
        text="A deck can have any number of cards named Relentless Rats.",
        identity="B",
    )
    dwarves = card(
        "Seven Dwarves",
        text="A deck can have up to seven cards named Seven Dwarves.",
        identity="R",
    )
    found = Deck(
        commanders=(DeckEntry(card=commander(identity="BRG")),),
        main=(
            DeckEntry(card=basic("G"), quantity=40),
            DeckEntry(card=relentless, quantity=30),
            DeckEntry(card=dwarves, quantity=8),
            DeckEntry(card=card("Sol Ring", "Artifact"), quantity=2),
            *(DeckEntry(card=card(f"Spell {i}", "Sorcery")) for i in range(19)),
        ),
    )
    issues = check_legality(found)
    assert [(issue.rule, issue.card) for issue in issues] == [
        ("903.5b", "Seven Dwarves"),
        ("903.5b", "Sol Ring"),
    ]


def test_color_identity_must_fit_the_commander() -> None:
    blue = card("Counterspell", "Instant", cost="{U}{U}", cmc=2, identity="U")
    issues = check_legality(deck(blue))
    assert [(issue.rule, issue.card) for issue in issues] == [
        ("903.5c", "Counterspell")
    ]


def test_colorless_identity_allows_only_colorless_cards() -> None:
    leader = card(
        "Kozilek, the Great Distortion", "Legendary Creature — Eldrazi", cmc=10
    )
    found = deck(basic("G"), commanders=(leader,))
    assert set(rules(found)) == {"903.5c"}


def test_banned_and_not_legal_cards_are_reported() -> None:
    banned = card("Mana Crypt", "Artifact", legality="banned")
    silver = card("Unknown Event", "Sorcery", legality="not_legal")
    assert rules(deck(banned, silver)) == ["Liste de bannissement", "100.6"]


def test_commander_must_be_a_legendary_creature_or_say_so() -> None:
    assert not can_be_commander(card("Grizzly Bears", "Creature — Bear"))
    assert can_be_commander(card("Shorikai", "Legendary Artifact — Vehicle"))
    assert can_be_commander(
        card(
            "Teferi",
            "Legendary Planeswalker — Teferi",
            text="Teferi can be your commander.",
        )
    )
    assert not can_be_commander(card("Ship", "Legendary Artifact — Spacecraft"))
    assert can_be_commander(card("Ship", "Legendary Artifact — Spacecraft", power="5"))
    bears = card("Grizzly Bears", "Creature — Bear", identity="G")
    assert rules(deck(commanders=(bears,))) == ["903.3"]


def test_partner_pairs_follow_702_124() -> None:
    plain_a = card(
        "Thrasios", "Legendary Creature — Merfolk", text="Partner", identity="G"
    )
    plain_b = card("Tymna", "Legendary Creature — Human", text="Partner")
    friends = card("Cecily", "Legendary Creature — Human", text="Friends forever")
    friends_b = card("Mike", "Legendary Creature — Human", text="Friends forever")
    pir = card(
        "Pir, Imaginative Rascal",
        "Legendary Creature — Human",
        text="Partner with Toothy, Imaginary Friend (When this creature enters...)",
    )
    toothy = card(
        "Toothy, Imaginary Friend",
        "Legendary Creature — Illusion",
        text="Partner with Pir, Imaginative Rascal",
    )
    wilson = card(
        "Wilson", "Legendary Creature — Bear", text="Choose a Background", identity="G"
    )
    background = card("Raised by Giants", "Legendary Enchantment — Background")
    companion = card(
        "Clara Oswald", "Legendary Creature — Human", text="Doctor's companion"
    )
    doctor = card("The Tenth Doctor", "Legendary Creature — Time Lord Doctor")
    assert valid_pair(plain_a, plain_b)
    assert valid_pair(friends, friends_b)
    assert not valid_pair(plain_a, friends)
    assert valid_pair(pir, toothy)
    assert not valid_pair(pir, plain_a)
    assert valid_pair(wilson, background)
    assert valid_pair(companion, doctor)
    assert not valid_pair(plain_a, card("Solo", "Legendary Creature — Human"))
    assert rules(deck(commanders=(wilson, background))) == []
    assert rules(deck(commanders=(plain_a, friends))) == ["702.124"]


def test_basic_land_types_must_produce_colors_of_the_identity() -> None:
    dual = card("Tropical Island", "Land — Forest Island", produced="GU", identity="")
    assert rules(deck(dual)) == ["903.5d"]


def test_unknown_cards_are_warnings() -> None:
    found = deck(fill_to=99).model_copy(update={"unresolved": ("Mystery Card",)})
    issues = check_legality(found)
    assert issues[-1].severity == Severity.WARNING
    assert issues[-1].card == "Mystery Card"
