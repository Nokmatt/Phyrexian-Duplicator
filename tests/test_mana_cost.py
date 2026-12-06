"""Printed costs use symbols and face order, independently of color identity."""

import pytest

from app.core.mana_cost import mana_symbols


@pytest.mark.parametrize(
    ("printing", "expected"),
    [
        ({"mana_cost": "{10}{W/U}{G/P}{C}{S}"}, ("10", "W/U", "G/P", "C", "S")),
        ({"instanceManaText": "3(G/P)B"}, ("3", "G/P", "B")),
        ({"oracleManaText": "XR"}, ("X", "R")),
        ({"mana_cost": ""}, ()),
        ({"color_identity": ["G"]}, None),
        ({"mana_cost": "{R} // {4}{R}"}, ("R", "//", "4", "R")),
        ({"card_faces": [{"mana_cost": "{W}"}, {"mana_cost": ""}]}, ("W",)),
        (
            {"card_faces": [{"mana_cost": "{W}"}, {"mana_cost": "{U}"}]},
            ("W", "//", "U"),
        ),
    ],
)
def test_mana_symbols(
    printing: dict[str, object], expected: tuple[str, ...] | None,
) -> None:
    assert mana_symbols(printing) == expected
