"""Read printed mana costs from Scryfall and Gatherer metadata."""
import re
from collections.abc import Mapping
from typing import cast

_MANA = re.compile(r"\{([^{}]+)\}|\(([^()]+)\)|(//)|([0-9]+|[A-Z½∞])")
_FIELDS = ("mana_cost", "instanceManaText", "oracleManaText")


def _cost(printing: Mapping[str, object]) -> tuple[str, ...] | None:
    for field in _FIELDS:
        value = printing.get(field)
        if isinstance(value, str):
            return tuple(next(group for group in match.groups() if group is not None)
                         for match in _MANA.finditer(value.upper()))
    return None


def mana_symbols(printing: Mapping[str, object]) -> tuple[str, ...] | None:
    """Return None for missing metadata and () for a known absence of cost."""
    cost = _cost(printing)
    if cost:
        return cost
    faces = printing.get("card_faces")
    if isinstance(faces, list):
        face_costs = [
            tokens for face in cast(list[object], faces)
            if isinstance(face, dict)
            and (tokens := _cost(cast(dict[str, object], face))) is not None
        ]
        if face_costs:
            nonempty = [tokens for tokens in face_costs if tokens]
            return tuple(symbol for index, tokens in enumerate(nonempty)
                         for symbol in (("//", *tokens) if index else tokens))
    return cost
