"""Deterministic role tags read from the Oracle text of a card.

The patterns favor precision: a card that a pattern misses can be corrected in
``data/role_overrides.json``. A card may carry several roles.
"""

from __future__ import annotations

import json
import re
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import cast

from .models import OracleCard

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class Role(StrEnum):
    LAND = "land"
    RAMP = "ramp"
    DRAW = "draw"
    REMOVAL = "removal"
    WIPE = "wipe"
    COUNTER = "counter"
    TUTOR = "tutor"
    PROTECTION = "protection"
    RECURSION = "recursion"
    WINCON = "wincon"
    FAST_MANA = "fast_mana"
    EXTRA_TURN = "extra_turn"
    LAND_DENIAL = "land_denial"


ROLE_LABELS: dict[Role, str] = {
    Role.LAND: "Terrains",
    Role.RAMP: "Rampe",
    Role.DRAW: "Pioche / avantage",
    Role.REMOVAL: "Interaction ciblée",
    Role.WIPE: "Interaction de masse",
    Role.COUNTER: "Contresorts",
    Role.TUTOR: "Tuteurs",
    Role.PROTECTION: "Protection",
    Role.RECURSION: "Récursion",
    Role.WINCON: "Conditions de victoire",
    Role.FAST_MANA: "Fast mana",
    Role.EXTRA_TURN: "Tours supplémentaires",
    Role.LAND_DENIAL: "Destruction massive de terrains",
}

_NUMBER = r"(?:a|an|one|two|three|four|five|six|seven|x|that many|\d+|cards equal to)"
_LAND_WORD = r"(?:land|plains|island|swamp|mountain|forest)s?"
_KINDS = r"(?:creature|permanent|artifact|enchantment)"
_TARGET = r"(?:another )?(?:target|up to (?:one|two|three|x) target)"

_RAMP_TEXT = (
    re.compile(
        r"search your library for [^.]*\blands?\b[^.]*"
        r"(?:onto|put (?:it|them|that card) onto) the battlefield"
    ),
    re.compile(rf"search your library for [^.]*\b{_LAND_WORD}\b card[^.]*battlefield"),
    re.compile(
        r"put (?:a|an|up to \w+) [^.]*land cards? from your hand onto the battlefield"
    ),
    re.compile(r"you may play (?:an|two|\w+) additional lands?"),
    re.compile(r"create (?:a|an|one|two|three|x|\d+) [^.]*treasure tokens?"),
    re.compile(r"\badd (?:\{[wubrgcs]\}|one mana|two mana|three mana|x mana|mana)"),
)
_DRAW = (
    re.compile(
        rf"(?<!opponent )(?<!each player )\bdraws? {_NUMBER} (?:additional )?cards?"
    ),
    re.compile(r"\bdraw cards equal to"),
    re.compile(r"\binvestigate\b"),
    re.compile(
        r"exile the top [^.]*cards? of your library[^.]*\.[^.]*you may (?:play|cast)"
    ),
    re.compile(r"look at the top [^.]*put [^.]*into your hand"),
)
_REMOVAL = (
    re.compile(rf"(?:destroy|exile) {_TARGET} (?![^.]*you control)[^.]*"),
    re.compile(
        r"deals? (?:\d+|x|damage equal to [^.]*?) (?:damage )?to "
        rf"(?:any target|{_TARGET} (?:creature|planeswalker|permanent)[^.]*)"
    ),
    re.compile(rf"return {_TARGET} (?:nonland )?{_KINDS}[^.]* to its owner's hand"),
    re.compile(rf"{_TARGET} (?:creature|permanent)[^.]* gets? -(?:\d+|x)/-(?:\d+|x)"),
    re.compile(r"(?:target|each) opponent sacrifices"),
    re.compile(r"\bfights? (?:target|up to one target|another target)"),
    re.compile(rf"(?:gain control of|put) {_TARGET} [^.]*{_KINDS}"),
)
_WIPE = (
    re.compile(
        r"(?:destroy|exile) (?:all|each) (?!lands)[^.]*"
        r"(?:creatures?|permanents?|artifacts?|enchantments?|planeswalkers?)"
    ),
    re.compile(
        r"all (?:other )?(?:creatures|non\w+ creatures) get -(?:\d+|x)/-(?:\d+|x)"
    ),
    re.compile(
        r"deals? (?:\d+|x) damage to each (?:other )?(?:creature|non\w+ creature)"
    ),
    re.compile(
        r"return (?:all|each) [^.]*(?:creatures?|permanents?) "
        r"to (?:their|its) owners?'? hands?"
    ),
    re.compile(
        r"each (?:player|opponent) sacrifices (?:all|each|\w+) "
        r"(?:creatures|permanents|non\w+ permanents)"
    ),
)
_COUNTER = re.compile(r"counter (?:target|up to one target|that) ")
_SEARCH = re.compile(
    r"search your (?:library|library and(?:/or)? graveyard) for "
    r"([^.]*?)(?:,|\.| and put| then)"
)
_TUTORED_LAND = re.compile(rf"\b(?:basic )?{_LAND_WORD}\b")
_TUTORED_SPELL = re.compile(
    r"\b(?:creature|artifact|enchantment|instant|sorcery|planeswalker"
    r"|card with|card named|a card)\b"
)
_PROTECTION = (
    re.compile(
        r"(?:gains?|have|has) [^.]*(?:hexproof|indestructible|shroud|protection from)"
    ),
    re.compile(r"phases? out"),
    re.compile(
        r"can't be (?:countered|the target)[^.]*(?:you control|spells you cast)"
    ),
)
_RECURSION = (
    re.compile(
        r"return [^.]*cards? from your graveyard to (?:your hand|the battlefield)"
    ),
    re.compile(
        r"return [^.]*from your graveyard (?:to|onto) (?:your hand|the battlefield)"
    ),
    re.compile(r"(?:you may )?(?:cast|play) [^.]*from your graveyard"),
    re.compile(
        r"put [^.]*cards? from (?:your|a) graveyard onto the battlefield "
        r"under your control"
    ),
    # Animate Dead, Dance of the Dead: the aura brings its creature back.
    re.compile(r"return enchanted creature card to the battlefield"),
)
_WINCON = (
    re.compile(r"you win the game"),
    re.compile(r"(?:each opponent|that player|target player) loses the game"),
    re.compile(r"each opponent loses (?:\d+|x|that much|life equal)"),
    re.compile(r"additional combat phase"),
    re.compile(r"creatures you control get \+\d+/\+\d+ and gain trample"),
    re.compile(r"deals? (?:\d+|x|damage equal to [^.]*) (?:damage )?to each opponent"),
)
_EXTRA_TURN = (re.compile(r"takes? an extra turn"),)
_LAND_DENIAL = (
    re.compile(r"(?:destroy|exile) all (?:non\w+ )?lands"),
    re.compile(r"each player sacrifices (?:all|\w+) lands"),
    re.compile(r"lands (?:your opponents control )?don't untap"),
    re.compile(r"players can't untap more than"),
)


def _json_mapping(name: str) -> dict[str, object]:
    raw: object = json.loads((DATA_DIR / name).read_text(encoding="utf-8"))
    return cast(dict[str, object], raw) if isinstance(raw, dict) else {}


def _strings(value: object) -> list[str]:
    items = cast(list[object], value) if isinstance(value, list) else []
    return [item for item in items if isinstance(item, str)]


@cache
def _overrides() -> dict[str, frozenset[Role]]:
    return {
        name.casefold(): frozenset(Role(role) for role in _strings(roles))
        for name, roles in _json_mapping("role_overrides.json").items()
    }


@cache
def _game_changers() -> dict[str, str]:
    categories = _json_mapping("game_changers_2026-12-14.json").get("categories")
    mapping = (
        cast(dict[str, object], categories) if isinstance(categories, dict) else {}
    )
    return {
        name.casefold(): category
        for category, names in mapping.items()
        for name in _strings(names)
    }


GAME_CHANGER_LABELS = {
    "disruption": "Disruption",
    "tutors": "Tuteurs",
    "resource_advantage": "Avantage de ressources",
    "permanent_fast_mana": "Fast mana permanent",
    "combo_pieces": "Pièces de combo",
    "other": "Autre",
}


def game_changer_category(card: OracleCard) -> str | None:
    """The bracket category of a Game Changer, or None for any other card."""
    known = _game_changers()
    # Multi-face cards are listed under their front face (Tergrid, God of Fright).
    for name in (card.name, *card.name.split(" // ")):
        category = known.get(name.strip().casefold())
        if category is not None:
            return category
    return "other" if card.game_changer else None


def _any(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def _any_sentence(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    """Match sentence by sentence, ignoring what targets cards in graveyards."""
    return any(
        _any(patterns, sentence)
        for sentence in re.split(r"[.\n]", text)
        if "graveyard" not in sentence
    )


def _is_tutor(text: str) -> bool:
    for match in _SEARCH.finditer(text):
        wanted = match.group(1)
        if not _TUTORED_LAND.search(wanted) or _TUTORED_SPELL.search(
            wanted.replace("land card", "")
        ):
            return True
    return False


def _ramp(card: OracleCard, text: str) -> bool:
    if card.is_land:
        return False
    permanent = not ({"instant", "sorcery"} & set(card.front_types.split()))
    if permanent and card.produced_mana and re.search(r": add", text):
        return True
    patterns = _RAMP_TEXT if permanent else _RAMP_TEXT[:5]
    return _any(patterns, text)


_TEXT_ROLES: tuple[tuple[Role, tuple[re.Pattern[str], ...]], ...] = (
    (Role.DRAW, _DRAW),
    (Role.WIPE, _WIPE),
    (Role.COUNTER, (_COUNTER,)),
    (Role.PROTECTION, _PROTECTION),
    (Role.RECURSION, _RECURSION),
    (Role.WINCON, _WINCON),
    (Role.EXTRA_TURN, _EXTRA_TURN),
    (Role.LAND_DENIAL, _LAND_DENIAL),
)


def classify(card: OracleCard) -> frozenset[Role]:
    """Every role of a card; the overrides replace the detected roles."""
    override = _overrides().get(card.name.casefold())
    if override is not None:
        return override
    text = card.rules_text
    roles = {role for role, patterns in _TEXT_ROLES if _any(patterns, text)}
    checks = (
        (Role.LAND, card.is_land),
        (Role.RAMP, _ramp(card, text)),
        (Role.REMOVAL, _any_sentence(_REMOVAL, text)),
        (Role.TUTOR, _is_tutor(text)),
        (
            Role.WINCON,
            bool({"infect", "toxic"} & {k.casefold() for k in card.keywords}),
        ),
        (Role.FAST_MANA, game_changer_category(card) == "permanent_fast_mana"),
        (Role.TUTOR, game_changer_category(card) == "tutors"),
    )
    roles.update(role for role, matched in checks if matched)
    return frozenset(roles)


def removal_reach(card: OracleCard) -> frozenset[str]:
    """Which permanent types the card's interaction can answer."""
    text = card.rules_text
    reach: set[str] = set()
    for sentence in re.split(r"[.\n]", text):
        if not (
            _any(_REMOVAL, sentence)
            or _any(_WIPE, sentence)
            or _COUNTER.search(sentence)
        ):
            continue
        if re.search(r"\b(?:nonland )?permanents?\b|any target", sentence):
            reach.update({"creature", "artifact", "enchantment", "planeswalker"})
        for kind in ("creature", "artifact", "enchantment", "planeswalker"):
            if kind in sentence:
                reach.add(kind)
    return frozenset(reach)
