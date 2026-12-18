"""Identify cards with multiple rules panels on one physical side."""

from collections.abc import Mapping
from typing import cast

_SHARED = frozenset({"split", "room", "aftermath", "fuse", "adventure", "flip"})


def shares_printed_side(card: Mapping[str, object]) -> bool:
    """Gatherer can attach another image even for a panel on the same side."""
    composite = card.get("compositeCard")
    kind = (
        cast(Mapping[str, object], composite).get("compositeType")
        if isinstance(composite, dict)
        else None
    )
    return any(
        isinstance(value, str) and value.strip().casefold() in _SHARED
        for value in (kind, card.get("compositeType"), card.get("layout"))
    )
