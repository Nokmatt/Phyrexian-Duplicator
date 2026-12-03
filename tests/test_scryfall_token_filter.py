from __future__ import annotations

from collections.abc import Callable
from typing import cast

import gatherer
from tests.support import dynamic_attribute


def test_scryfall_token_filter_rejects_stickers_and_wrong_token_identity() -> None:
    """Le layout et l’oracle ID empêchent de confondre cartes et tokens homonymes."""
    is_token = cast(
        Callable[..., bool], dynamic_attribute(gatherer, "is_scryfall_token_printing")
    )
    sticker_goblin: dict[str, str] = {
        "id": "sticker-goblin",
        "name": "_____ Goblin",
        "oracle_id": "different-oracle",
        "layout": "normal",
        "type_line": "Creature — Goblin Guest",
    }
    goblin_token: dict[str, str] = {
        "id": "goblin-token",
        "name": "Goblin",
        "oracle_id": "goblin-token-oracle",
        "layout": "token",
        "type_line": "Token Creature — Goblin",
    }
    other_goblin_token: dict[str, str] = {
        "id": "other-goblin-token",
        "name": "Goblin",
        "oracle_id": "different-token-oracle",
        "layout": "token",
    }

    assert not is_token(sticker_goblin)
    assert is_token(goblin_token, "goblin-token-oracle")
    assert not is_token(other_goblin_token, "goblin-token-oracle")
