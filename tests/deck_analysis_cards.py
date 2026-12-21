"""Small Oracle card factory for the deck analysis tests."""

from __future__ import annotations

from app.core.deck_analysis.models import CardFace, Deck, DeckEntry, OracleCard


def card(
    name: str,
    type_line: str = "Creature — Human",
    *,
    cost: str = "",
    cmc: float = 0,
    text: str = "",
    identity: str = "",
    produced: str = "",
    legality: str = "legal",
    game_changer: bool = False,
    power: str | None = None,
    layout: str = "normal",
    faces: tuple[CardFace, ...] = (),
    price: float | None = None,
    keywords: tuple[str, ...] = (),
) -> OracleCard:
    return OracleCard(
        name=name,
        type_line=type_line,
        mana_cost=cost,
        cmc=cmc,
        oracle_text=text,
        color_identity=tuple(identity),
        produced_mana=tuple(produced),
        commander_legality=legality,
        game_changer=game_changer,
        power=power,
        layout=layout,
        faces=faces,
        price_eur=price,
        keywords=keywords,
    )


def basic(color: str) -> OracleCard:
    names = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest"}
    return card(
        names[color], f"Basic Land — {names[color]}", identity=color, produced=color
    )


def commander(
    name: str = "Omnath, Gardien", identity: str = "G", text: str = ""
) -> OracleCard:
    return card(
        name,
        "Legendary Creature — Elemental",
        cost="{2}{G}",
        cmc=3,
        identity=identity,
        text=text,
        power="4",
    )


def filler(index: int, cmc: int = 3, identity: str = "G", text: str = "") -> OracleCard:
    cost = "{" + str(max(0, cmc - 1)) + "}{G}" if cmc else ""
    return card(
        f"Filler {index}",
        "Creature — Beast",
        cost=cost,
        cmc=cmc,
        identity=identity,
        text=text,
    )


def deck(
    *main: OracleCard,
    commanders: tuple[OracleCard, ...] | None = None,
    lands: int = 0,
    land_color: str = "G",
    fill_to: int | None = 100,
) -> Deck:
    """A deck with the given cards, basic lands, then fillers up to ``fill_to``."""
    leaders = commanders if commanders is not None else (commander(),)
    entries = [DeckEntry(card=c) for c in main]
    if lands:
        entries.append(DeckEntry(card=basic(land_color), quantity=lands))
    size = len(leaders) + sum(entry.quantity for entry in entries)
    if fill_to is not None:
        entries.extend(DeckEntry(card=filler(i)) for i in range(fill_to - size))
    return Deck(
        commanders=tuple(DeckEntry(card=c) for c in leaders), main=tuple(entries)
    )
