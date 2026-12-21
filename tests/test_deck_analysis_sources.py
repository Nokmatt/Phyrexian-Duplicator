"""Scryfall, EDHREC and Commander Spellbook adapters, and the analysis view model."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from pathlib import Path

import pytest
import requests

from app.core.deck_analysis.models import OracleCard
from app.core.deck_analysis.ports import (
    CardQuery,
    Combo,
    ComboReport,
    CommanderStats,
    CommunityCard,
)
from app.infra.commander_spellbook import CommanderSpellbook
from app.infra.edhrec_stats import EdhrecStats, commander_slug, parse_stats
from app.infra.json_http import CachedJsonClient, SourceUnavailable
from app.infra.scryfall_oracle import ScryfallOracle, parse_card
from app.viewmodels.deck_analysis_vm import (
    DeckAnalysisViewModel,
    DeckLine,
    Services,
    State,
    deck_lines,
)
from tests.deck_analysis_cards import basic, card, commander, filler

SCRYFALL_CARD: dict[str, object] = {
    "id": "abc",
    "name": "Delver of Secrets // Insectile Aberration",
    "layout": "transform",
    "cmc": 1.0,
    "type_line": "Creature — Human Wizard // Creature — Human Insect",
    "color_identity": ["U"],
    "keywords": ["Flying"],
    "legalities": {"commander": "legal"},
    "game_changer": False,
    "prices": {"eur": "0.10", "usd": None},
    "card_faces": [
        {
            "name": "Delver of Secrets",
            "mana_cost": "{U}",
            "type_line": "Creature — Human Wizard",
            "oracle_text": "At the beginning of your upkeep...",
            "power": "1",
        },
        {
            "name": "Insectile Aberration",
            "mana_cost": "",
            "type_line": "Creature — Human Insect",
            "oracle_text": "Flying",
            "power": "3",
        },
    ],
}


class FakeSession(requests.Session):
    """Answer requests from a list of (status, JSON) and record them."""

    def __init__(self, answers: list[tuple[int, object]]) -> None:
        super().__init__()
        self.answers = answers
        self.sent: list[tuple[str, str, object]] = []

    def request(
        self, method: str | bytes, url: str | bytes, *args: object, **kwargs: object
    ) -> requests.Response:
        data = kwargs.get("data")
        self.sent.append(
            (str(method), str(url), json.loads(data) if isinstance(data, str) else None)
        )
        status, body = self.answers.pop(0)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(body).encode("utf-8")  # pyright: ignore[reportPrivateUsage] -- building a canned requests.Response
        return response


def client(session: requests.Session, tmp_path: Path) -> CachedJsonClient:
    return CachedJsonClient(
        session,
        tmp_path,
        label="Test",
        interval=0,
        ttl_seconds=3600,
        sleep=lambda _seconds: None,
    )


def test_parse_card_reads_faces_legality_and_price() -> None:
    parsed = parse_card(SCRYFALL_CARD)
    assert parsed.color_identity == ("U",)
    assert parsed.front_type_line == "Creature — Human Wizard"
    assert parsed.mana_costs == ("{U}",)
    assert parsed.power == "1"
    assert parsed.price == pytest.approx(0.10)
    assert parsed.commander_legality == "legal"


def test_scryfall_batches_and_caches_by_query(tmp_path: Path) -> None:
    session = FakeSession([(200, {"data": [SCRYFALL_CARD], "not_found": []})])
    oracle = ScryfallOracle(client(session, tmp_path))
    queries = [CardQuery("Delver of Secrets"), CardQuery("Missing Card")]
    found = oracle.resolve(queries)
    assert list(found) == ["delver of secrets"]
    assert session.sent[0][2] == {
        "identifiers": [{"name": "Delver of Secrets"}, {"name": "Missing Card"}]
    }
    again = ScryfallOracle(client(FakeSession([(200, {"data": []})]), tmp_path))
    assert list(again.resolve([CardQuery("Delver of Secrets")])) == [
        "delver of secrets"
    ]


def test_unpriced_printings_take_the_price_of_the_default_printing(
    tmp_path: Path,
) -> None:
    french: dict[str, object] = {
        **SCRYFALL_CARD,
        "id": "fr-id",
        "lang": "fr",
        "prices": {},
    }
    english: dict[str, object] = {
        **SCRYFALL_CARD,
        "id": "en-id",
        "prices": {"eur": "0.25"},
    }
    session = FakeSession([(200, {"data": [french]}), (200, {"data": [english]})])
    oracle = ScryfallOracle(client(session, tmp_path))
    found = oracle.resolve([CardQuery("Délivreur de secrets", "fr-id")])
    card = found["délivreur de secrets"]
    assert card.price == 0.25
    assert session.sent[1][2] == {"identifiers": [{"name": "Delver of Secrets"}]}


def test_server_errors_become_source_unavailable(tmp_path: Path) -> None:
    session = FakeSession([(503, {}), (503, {}), (500, {})])
    with pytest.raises(SourceUnavailable):
        client(session, tmp_path).request("GET", "https://example.test", key="k")
    assert len(session.sent) == 3


def test_edhrec_slug_and_page_parsing(tmp_path: Path) -> None:
    assert commander_slug(["Atraxa, Praetors' Voice"]) == "atraxa-praetors-voice"
    assert commander_slug(["Tymna the Weaver", "Tana, the Bloodsower"]) == (
        "tana-the-bloodsower-tymna-the-weaver"
    )
    assert commander_slug(["Lim-Dûl the Necromancer"]) == "lim-dul-the-necromancer"
    page: dict[str, object] = {
        "panels": {"mana_curve": {"1": 8, "2": 18}},
        "creature": 30,
        "land": 37,
        "tag_counts": [{"count": 30, "slug": "infect", "value": "Infect"}],
        "container": {
            "json_dict": {
                "cardlists": [
                    {
                        "tag": "highsynergycards",
                        "cardviews": [
                            {
                                "name": "Doubling Season",
                                "synergy": 0.4,
                                "num_decks": 600,
                                "potential_decks": 1000,
                            }
                        ],
                    },
                    {
                        "tag": "topcards",
                        "cardviews": [
                            {
                                "name": "Doubling Season",
                                "synergy": 0.4,
                                "num_decks": 600,
                                "potential_decks": 1000,
                            },
                            {
                                "name": "Sol Ring",
                                "synergy": -0.02,
                                "num_decks": 950,
                                "potential_decks": 1000,
                            },
                        ],
                    },
                ]
            }
        },
    }
    stats = parse_stats("Atraxa", page)
    assert [c.name for c in stats.cards] == ["Doubling Season", "Sol Ring"]
    assert stats.cards[0].inclusion == pytest.approx(0.6)
    assert stats.average_curve == {1: 8, 2: 18}
    assert stats.themes == (("Infect", 30),)
    assert stats.average_types == {"creature": 30, "land": 37}
    session = FakeSession([(200, page)])
    fetched = EdhrecStats(client(session, tmp_path)).commander_stats(
        ["Atraxa, Praetors' Voice"]
    )
    assert fetched is not None and fetched.url.endswith("/atraxa-praetors-voice")
    assert session.sent[0][1].endswith("/commanders/atraxa-praetors-voice.json")


def test_spellbook_request_and_parsing(tmp_path: Path) -> None:
    variant: dict[str, object] = {
        "id": "1-2",
        "identity": "BU",
        "popularity": 42,
        "uses": [
            {"card": {"name": "Thassa's Oracle"}},
            {"card": {"name": "Demonic Consultation"}},
        ],
        "produces": [{"feature": {"name": "Win the game"}}],
        "requires": [],
    }
    session = FakeSession(
        [(200, {"results": {"included": [variant], "almostIncluded": []}})]
    )
    report = CommanderSpellbook(client(session, tmp_path)).find_combos(
        ["Kenrith"], ["Thassa's Oracle", "Demonic Consultation"]
    )
    assert report is not None
    combo = report.included[0]
    assert combo.two_card and combo.results == ("Win the game",) and combo.missing == ()
    assert session.sent[0][2] == {
        "commanders": [{"card": "Kenrith"}],
        "main": [{"card": "Thassa's Oracle"}, {"card": "Demonic Consultation"}],
    }


def test_deck_lines_read_prepared_items() -> None:
    items: list[dict[str, object]] = [
        {
            "kind": "card",
            "name": "Omnath",
            "quantity": 1,
            "board": "commander",
            "selected": {
                "id": "s-1",
                "scryfall_uri": "https://scryfall.com/x",
                "name": "Omnath, Locus of Mana",
            },
        },
        {
            "kind": "card",
            "name": "Forêt",
            "quantity": 30,
            "board": "mainboard",
            "selected": {"id": "g-1", "oracleName": "Forest"},
        },
        {"kind": "card", "name": "Removed", "quantity": 0},
        {"kind": "token", "name": "Treasure", "quantity": 1},
    ]
    assert deck_lines(items) == [
        DeckLine("Omnath, Locus of Mana", 1, "commander", "s-1", "Omnath"),
        DeckLine("Forest", 30, "mainboard", None, "Forêt"),
    ]


class FakeOracle:
    def __init__(self, cards: Sequence[OracleCard]) -> None:
        self.cards = {c.name.casefold(): c for c in cards}

    def resolve(self, queries: Sequence[CardQuery]) -> dict[str, OracleCard]:
        return {
            q.name.casefold(): self.cards[q.name.casefold()]
            for q in queries
            if q.name.casefold() in self.cards
        }


class FakeStats:
    def commander_stats(self, commanders: Sequence[str]) -> CommanderStats | None:
        return CommanderStats(
            commanders[0], 1000, (CommunityCard("Elvish Mystic", 0.5, 0.8, 800),)
        )


class BrokenCombos:
    def find_combos(
        self, commanders: Sequence[str], main: Sequence[str]
    ) -> ComboReport | None:
        raise SourceUnavailable("Commander Spellbook injoignable : test")


class Combos:
    def find_combos(
        self, commanders: Sequence[str], main: Sequence[str]
    ) -> ComboReport | None:
        return ComboReport(included=(Combo("c", ("Filler 1", "Filler 2"), ("Win",)),))


def wait_ready(model: DeckAnalysisViewModel) -> None:
    deadline = time.monotonic() + 10
    while not model.poll():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def lines() -> list[DeckLine]:
    return [
        DeckLine("Omnath, Gardien", 1, "commander"),
        DeckLine("Forest", 36),
        *(DeckLine(f"Filler {i}", 1) for i in range(63)),
    ]


def oracle() -> FakeOracle:
    elves = card(
        "Elvish Mystic",
        cost="{G}",
        cmc=1,
        text="{T}: Add {G}.",
        identity="G",
        produced="G",
    )
    return FakeOracle([commander(), basic("G"), elves, *(filler(i) for i in range(63))])


def test_view_model_analyzes_simulates_and_reports_failing_sources() -> None:
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), BrokenCombos()))
    try:
        model.start(lines())
        assert model.state == State.LOADING
        wait_ready(model)
        assert model.state == State.READY
        assert model.notices == ("Commander Spellbook injoignable : test",)
        report = model.report
        assert report is not None and report.legal
        assert model.target_bracket == report.bracket.bracket == 2
        assert model.swaps and model.swaps[0].add is not None
        model.toggle_swap(0, True)
        simulated = model.report
        assert simulated is not None and simulated is not report
        assert simulated.deck.size == 100
        assert any(e.card.name == "Elvish Mystic" for e in simulated.deck.main)
        assert model.swap_text().startswith("- 1 Filler")
        model.toggle_swap(0, False)
        assert model.report is model.base
    finally:
        model.close()


def test_view_model_target_bracket_forces_combo_cuts() -> None:
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), Combos()))
    try:
        model.start(lines())
        wait_ready(model)
        assert model.target_bracket == 4
        model.set_target_bracket(3)
        report = model.report
        assert report is not None and report.target_violations
        assert any(swap.cut is not None and swap.cut.forced for swap in model.swaps)
    finally:
        model.close()


def test_empty_deck_is_an_error() -> None:
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), Combos()))
    try:
        model.start([])
        assert model.state == State.ERROR
    finally:
        model.close()


def test_split_cards_are_queried_by_their_first_face(tmp_path: Path) -> None:
    split: dict[str, object] = {"id": "f", "name": "Fire // Ice", "layout": "split"}
    session = FakeSession([(200, {"data": [split]})])
    found = ScryfallOracle(client(session, tmp_path)).resolve(
        [CardQuery("Fire // Ice")]
    )
    assert list(found) == ["fire // ice"]
    assert session.sent[0][2] == {"identifiers": [{"name": "Fire"}]}
