from __future__ import annotations

import io
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NotRequired, TypedDict, cast

import requests

import gatherer
from tests.support import dynamic_attribute


class DeckRow(TypedDict):
    quantity: int
    input_name: str
    line: int
    board: str
    scryfall_id: NotRequired[str]


class FakeResponse:
    """Réponse HTTP minimale pour simuler l’API Moxfield sans réseau."""

    def __init__(self, payload: dict[str, object], status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code
        self.content = b"fixture response"

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            response = cast(requests.Response, self)
            raise requests.HTTPError(f"HTTP {self.status_code}", response=response)

    def json(self) -> dict[str, object]:
        return self.payload


class FakeSession:
    """Enregistre l’URL sollicitée et retourne une réponse prédéfinie."""

    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.url = ""
        self.headers: dict[str, object] = {}

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        self.url = url
        self.headers = cast(dict[str, object], kwargs.get("headers", {}))
        return self.response


parse_text = cast(
    Callable[[str], list[DeckRow]], dynamic_attribute(gatherer, "parse_list_text")
)
parse_file = cast(
    Callable[[Path], list[DeckRow]], dynamic_attribute(gatherer, "parse_list")
)
parse_moxfield = cast(
    Callable[[str, requests.Session], list[DeckRow]],
    dynamic_attribute(gatherer, "parse_moxfield"),
)


def test_decklist_parser_keeps_quantities_sections_and_set_suffixes() -> None:
    """Le parseur conserve la quantité et la section, puis retire le code d’édition."""
    source = """\ufeff# commentaire de deck
2x Lightning Bolt (M10) 146
Sideboard:
1 Sol Ring
Commander:
1 Atraxa, Praetors' Voice
// commentaire ignoré
"""
    warnings = io.StringIO()
    with redirect_stderr(warnings):
        rows = parse_text(source)

    assert rows == [
        {
            "quantity": 2,
            "input_name": "Lightning Bolt",
            "line": 2,
            "board": "mainboard",
        },
        {"quantity": 1, "input_name": "Sol Ring", "line": 4, "board": "sideboard"},
        {
            "quantity": 1,
            "input_name": "Atraxa, Praetors' Voice",
            "line": 6,
            "board": "commander",
        },
    ]
    assert warnings.getvalue() == ""


def test_decklist_parser_warns_and_skips_malformed_lines() -> None:
    """Une ligne invalide est signalée sans empêcher la lecture des autres cartes."""
    warnings = io.StringIO()
    with redirect_stderr(warnings):
        rows = parse_text("1 Forest\nnot a deck entry\n0 Island\n")

    assert [row["input_name"] for row in rows] == ["Forest", "Island"]
    assert "Ligne 2 ignorée" in warnings.getvalue()


def test_deck_file_reader_accepts_utf8_bom(tmp_path: Path) -> None:
    """Le lecteur de fichier décode l’export UTF-8 BOM sans polluer le nom."""
    deck_file = tmp_path / "deck.txt"
    deck_file.write_text("\ufeff1 Île\n", encoding="utf-8")

    assert parse_file(deck_file)[0]["input_name"] == "Île"


def test_moxfield_parser_keeps_deck_commander_and_tokens_but_skips_considering() -> (
    None
):
    """L’import garde les sections utiles et ignore considering/sideboard."""
    payload: dict[str, object] = {
        "boards": {
            "mainboard": {"cards": {"a": {"quantity": 2, "card": {"name": "Forest"}}}},
            "commanders": {"cards": [{"quantity": 1, "card": {"name": "Savra"}}]},
            "tokens": {"cards": [{"quantity": 1, "card": {"name": "Goblin"}}]},
            "Considering": {
                "cards": {"x": {"quantity": 50, "card": {"name": "Wrong Card"}}}
            },
            "sideboard": {
                "cards": {"y": {"quantity": 3, "card": {"name": "Also Wrong"}}}
            },
        }
    }
    fake_session = FakeSession(FakeResponse(payload))
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        rows = parse_moxfield(
            "https://www.moxfield.com/decks/example-id",
            cast(requests.Session, fake_session),
        )

    assert [(row["input_name"], row["quantity"], row["board"]) for row in rows] == [
        ("Forest", 2, "mainboard"),
        ("Savra", 1, "commanders"),
        ("Goblin", 1, "tokens"),
    ]
    assert fake_session.url.endswith("/example-id")
    assert fake_session.headers == {"x-moxfield-version": "2026.03.10.1"}
    assert "Considering (1 entrées)" in stdout.getvalue()


def test_moxfield_parser_rejects_non_moxfield_urls_before_http_call() -> None:
    """Une URL d’un autre site est rejetée avant toute requête HTTP."""
    fake_session = FakeSession(FakeResponse({"boards": {}}))

    try:
        parse_moxfield(
            "https://example.com/decks/id", cast(requests.Session, fake_session)
        )
    except ValueError as error:
        assert "URL doit être" in str(error)
    else:
        raise AssertionError("Une URL qui n’est pas Moxfield doit être rejetée.")

    assert fake_session.url == ""


def test_moxfield_parser_reports_empty_decks_and_http_failures() -> None:
    """Les réponses vides sont expliquées et les erreurs HTTP restent visibles."""
    empty_session = FakeSession(FakeResponse({"boards": {}}))
    with redirect_stdout(io.StringIO()):
        try:
            parse_moxfield(
                "https://moxfield.com/decks/empty",
                cast(requests.Session, empty_session),
            )
        except ValueError as error:
            assert "Aucune carte lisible" in str(error)
        else:
            raise AssertionError("Un deck sans cartes doit être refusé.")

    failed_session = FakeSession(FakeResponse({}, status_code=503))
    try:
        parse_moxfield(
            "https://moxfield.com/decks/offline", cast(requests.Session, failed_session)
        )
    except requests.HTTPError as error:
        assert "503" in str(error)
    else:
        raise AssertionError(
            "L’erreur HTTP du service doit être transmise à l’appelant."
        )


def test_decklist_parser_recognizes_inline_and_section_commanders() -> None:
    """Les déclarations inline et les sections //Commander marquent les cartes."""
    source = """commander : "Savra, Queen of the Golgari"
COMMANDER: Yawgmoth, Thran Physician
// Commander
1 Atraxa, Praetors' Voice
// note ignorée
2 Tymna the Weaver

// Mainboard
1 Forest
//Commander
1 Thrasios, Triton Hero
"""
    warnings = io.StringIO()
    with redirect_stderr(warnings):
        rows = parse_text(source)

    assert [(row["quantity"], row["input_name"], row["board"]) for row in rows] == [
        (1, "Savra, Queen of the Golgari", "commander"),
        (1, "Yawgmoth, Thran Physician", "commander"),
        (1, "Atraxa, Praetors' Voice", "commander"),
        (2, "Tymna the Weaver", "commander"),
        (1, "Forest", "mainboard"),
        (1, "Thrasios, Triton Hero", "commander"),
    ]
    assert warnings.getvalue() == ""


def test_moxfield_imports_top_level_tokens_by_printing_id() -> None:
    payload: dict[str, object] = {
        "boards": {
            "mainboard": {"cards": [{"quantity": 1, "card": {"name": "Ranar"}}]},
        },
        "tokens": [
            {"name": "Foretell", "layout": "token", "scryfall_id": "foretell"},
            {"name": "Bird", "layout": "token", "scryfall_id": "blue-bird"},
            {"name": "Bird", "layout": "token", "scryfall_id": "white-bird"},
            {
                "name": "Experience",
                "layout": "normal",
                "set_type": "token",
                "scryfall_id": "experience",
            },
            {"name": "Vega", "layout": "normal", "scryfall_id": "vega"},
        ],
        "tokenMappings": {
            "duplicate": {
                "name": "Foretell",
                "layout": "token",
                "scryfall_id": "foretell",
            },
        },
    }
    rows = parse_moxfield(
        "https://moxfield.com/decks/ranar",
        cast(requests.Session, FakeSession(FakeResponse(payload))),
    )
    assert len(rows) == 5
    assert [row.get("scryfall_id") for row in rows if row["board"] == "tokens"] == [
        "foretell",
        "blue-bird",
        "white-bird",
        "experience",
    ]


def test_moxfield_foil_and_etched_marks_are_not_part_of_the_name() -> None:
    rows = parse_text(
        "1 Sol Ring (CMM) 464 *F*\n"
        "1 Arcane Signet (CMM) 1 *E*\n"
        "Commander: Atraxa (ONE) 196 *F*"
    )
    assert [row["input_name"] for row in rows] == [
        "Sol Ring",
        "Arcane Signet",
        "Atraxa",
    ]


def test_command_line_export_skips_zero_quantity_lines() -> None:
    """Sans ce filtre, « 0 Island » faisait refuser tout le PDF."""
    printable = cast(
        Callable[[list[DeckRow]], list[DeckRow]],
        dynamic_attribute(gatherer, "printable_rows"),
    )
    rows = printable(parse_text("0 Island\n2 Forest\n"))
    assert [row["input_name"] for row in rows] == ["Forest"]
