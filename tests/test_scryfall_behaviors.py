from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import requests

import gatherer
from tests.support import dynamic_attribute

Card = dict[str, object]
OracleSearch = Callable[..., list[Card]]


class FakeScryfallResponse:
    """Réponse Scryfall déterministe utilisable par les tests de pagination."""

    def __init__(self, payload: Card, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code
        self.content = b"fixture response"

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            response = cast(requests.Response, self)
            raise requests.HTTPError(f"HTTP {self.status_code}", response=response)

    def json(self) -> Card:
        return self.payload


def _search_printings() -> OracleSearch:
    return cast(
        OracleSearch, dynamic_attribute(gatherer, "scryfall_printings_for_name")
    )


def _related_tokens(catalog: gatherer.GathererCatalog, card: Card) -> dict[str, Card]:
    method = cast(
        Callable[[Card], dict[str, Card]],
        dynamic_attribute(catalog, "related_token_refs"),
    )
    return method(card)


def test_scryfall_api_retries_rate_limits_and_observes_retry_after() -> None:
    """A temporary Scryfall 429 is retried and written to the API log."""
    session = Mock()
    first = Mock(status_code=429, headers={"Retry-After": "0.01"}, content=b"slow down")
    second = Mock(status_code=200, headers={}, content=b"ok")
    session.get.side_effect = [first, second]
    logger = Mock()

    with (
        patch.object(gatherer, "SCRYFALL_MIN_INTERVAL", 0.001),
        patch.object(gatherer, "SCRYFALL_LAST_REQUEST", 0.0),
        patch.object(gatherer, "SCRYFALL_BLOCKED_UNTIL", 0.0),
        patch.object(gatherer, "SCRYFALL_REQUEST_LOCK", threading.Lock()),
    ):
        api_get = cast(
            Callable[..., object],
            dynamic_attribute(gatherer, "_scryfall_api_get"),
        )
        response = api_get(
            session, "https://api.scryfall.com/cards/search?q=test", logger
        )

    assert response is second
    assert session.get.call_count == 2
    first.close.assert_called_once_with()
    logger.request.assert_called_once()


def test_scryfall_search_paginates_filters_identity_and_uses_cache(
    tmp_path: Path,
) -> None:
    """La pagination filtre les faux résultats et remplit le cache."""
    oracle_id = "11111111-2222-4333-8444-555555555555"
    first_page: Card = {
        "data": [
            {
                "id": "print-1",
                "name": "Birthing Pod",
                "lang": "en",
                "oracle_id": oracle_id,
            },
            {
                "id": "wrong-name",
                "name": "Other Card",
                "lang": "en",
                "oracle_id": "99999999-2222-4333-8444-555555555555",
            },
            {
                "id": "wrong-language",
                "name": "Birthing Pod",
                "lang": "fr",
                "oracle_id": oracle_id,
            },
        ],
        "has_more": True,
        "next_page": "https://api.scryfall.com/cards/search?page=2",
    }
    second_page: Card = {
        "data": [
            {
                "id": "print-2",
                "name": "Birthing Pod",
                "lang": "en",
                "oracle_id": oracle_id,
            },
            {
                "id": "print-1",
                "name": "Birthing Pod",
                "lang": "en",
                "oracle_id": oracle_id,
            },
        ],
        "has_more": False,
    }
    responses = [FakeScryfallResponse(first_page), FakeScryfallResponse(second_page)]
    requested: list[str] = []

    def fake_api(_session: requests.Session, url: str) -> FakeScryfallResponse:
        requested.append(url)
        return responses.pop(0)

    session = requests.Session()
    search = _search_printings()
    with patch.object(gatherer, "_scryfall_api_get", fake_api):
        results = search("Birthing Pod", "en", tmp_path, session, oracle_id=oracle_id)

    assert [card["id"] for card in results] == ["print-1", "print-2"]
    assert len(requested) == 2
    assert "oracleid%3A" in requested[0]
    with patch.object(
        gatherer,
        "_scryfall_api_get",
        side_effect=AssertionError("la recherche aurait dû venir du cache"),
    ):
        cached = search("Birthing Pod", "en", tmp_path, session, oracle_id=oracle_id)
    assert [card["id"] for card in cached] == ["print-1", "print-2"]


def test_scryfall_name_search_requires_exact_name_and_requested_language(
    tmp_path: Path,
) -> None:
    """Une recherche sans oracle ID ne garde que le nom exact dans la bonne langue."""
    payload: Card = {
        "data": [
            {"id": "exact", "name": "Birthing Pod", "lang": "fr"},
            {
                "id": "substring",
                "name": "Naktamun Lorespinner // Birthing Pod",
                "lang": "fr",
            },
            {"id": "english", "name": "Birthing Pod", "lang": "en"},
        ],
        "has_more": False,
    }
    session = requests.Session()
    search = _search_printings()
    with patch.object(
        gatherer, "_scryfall_api_get", return_value=FakeScryfallResponse(payload)
    ):
        results = search("Birthing Pod", "fr", tmp_path, session)

    assert [card["id"] for card in results] == ["exact"]


def test_exact_scryfall_print_must_match_set_collector_number_and_language(
    tmp_path: Path,
) -> None:
    """Une impression voisine ne remplace jamais celle demandée à l’identique."""
    session = requests.Session()
    lookup = cast(
        Callable[..., Card | None], dynamic_attribute(gatherer, "scryfall_print_for")
    )
    gatherer_card: Card = {"set": "me1", "collector_number": "94", "lang": "en"}
    wrong_print = FakeScryfallResponse(
        {"set": "me1", "collector_number": "95", "lang": "en", "id": "wrong"}
    )
    exact_print = FakeScryfallResponse(
        {"set": "me1", "collector_number": "94", "lang": "en", "id": "exact"}
    )
    with patch.object(gatherer, "_scryfall_api_get", return_value=wrong_print):
        assert lookup(gatherer_card, tmp_path, session) is None
    with patch.object(gatherer, "_scryfall_api_get", return_value=exact_print):
        result = lookup(gatherer_card, tmp_path, session)

    assert result is not None
    assert result["id"] == "exact"


def test_scryfall_404_is_cached_as_a_negative_result(tmp_path: Path) -> None:
    """Une impression absente n’est pas redemandée à chaque préparation."""
    session = requests.Session()
    search = _search_printings()
    not_found = FakeScryfallResponse({}, status_code=404)
    with patch.object(session, "get", return_value=not_found) as api_call:
        assert search("No Such Card", "fr", tmp_path, session) == []
        assert search("No Such Card", "fr", tmp_path, session) == []

    assert api_call.call_count == 1


def test_related_token_discovery_merges_gatherer_and_scryfall_relations(
    tmp_path: Path,
) -> None:
    """Les relations token des deux fournisseurs sont fusionnées par nom exact."""
    catalog = gatherer.GathererCatalog(tmp_path)
    card: Card = {
        "lang": "en",
        "scryfall_uri": "https://scryfall.com/card/example/1/test-card",
        "relatedCardInstances": [
            {
                "instanceName": "Goblin",
                "oracleName": "Goblin token",
                "isToken": True,
                "resourceId": "gatherer-goblin",
            },
            {
                "instanceName": "City's Blessing",
                "isToken": False,
                "resourceId": "not-token",
            },
        ],
        "all_parts": [
            {"component": "token", "name": "Goblin", "id": "scryfall-goblin"},
            {"component": "token", "name": "Treasure", "id": "scryfall-treasure"},
            {"component": "combo_piece", "name": "Related Card", "id": "unrelated"},
        ],
    }

    tokens = _related_tokens(catalog, card)

    assert set(tokens) == {"goblin", "treasure"}
    assert tokens["goblin"]["id"] == "gatherer-goblin"
    assert tokens["treasure"]["source"] == "Scryfall"


def test_token_rule_text_fallback_reads_structured_scryfall_relations(
    tmp_path: Path,
) -> None:
    """Le repli structuré récupère le token Army mentionné par Amass."""
    catalog = gatherer.GathererCatalog(tmp_path)
    card: Card = {"oracleText": "Amass Orcs 1."}
    scryfall_printing: Card = {
        "all_parts": [{"component": "token", "name": "Orc Army", "id": "orc-token"}]
    }
    with patch.object(gatherer, "scryfall_print_for", return_value=scryfall_printing):
        tokens = _related_tokens(catalog, card)

    assert list(tokens) == ["orc army"]
    assert tokens["orc army"]["scryfall_id"] == "orc-token"


def test_manifest_dread_finds_the_related_manifest_helper_without_hardcoding_its_name(
    tmp_path: Path,
) -> None:
    """Manifest dread consulte all_parts pour découvrir son aide de jeu liée."""
    catalog = gatherer.GathererCatalog(tmp_path)
    card: Card = {
        "name": "Abhorrent Oculus",
        "oracleText": "At the beginning of each opponent's upkeep, manifest dread.",
    }
    scryfall_printing: Card = {
        "all_parts": [
            {
                "component": "combo_piece",
                "name": "Abhorrent Oculus",
                "id": "source-card",
            },
            {
                "component": "combo_piece",
                "name": "Manifest",
                "id": "manifest-helper",
            },
        ]
    }

    with patch.object(
        gatherer, "scryfall_print_for", return_value=scryfall_printing
    ) as lookup:
        tokens = _related_tokens(catalog, card)

    lookup.assert_called_once()
    assert list(tokens) == ["manifest"]
    assert tokens["manifest"]["scryfall_id"] == "manifest-helper"


def test_french_manifest_keyword_also_triggers_related_part_lookup(
    tmp_path: Path,
) -> None:
    """Le texte français « manifester » déclenche le même repli structuré."""
    catalog = gatherer.GathererCatalog(tmp_path)
    card: Card = {
        "name": "Abhorrent Oculus",
        "instanceText": "Au début de chaque entretien, manifestez l'effroi.",
    }
    scryfall_printing: Card = {
        "all_parts": [
            {
                "component": "combo_piece",
                "name": "Abhorrent Oculus",
                "id": "source-card",
            },
            {
                "component": "combo_piece",
                "name": "Manifest",
                "id": "manifest-helper",
            },
        ]
    }

    with patch.object(gatherer, "scryfall_print_for", return_value=scryfall_printing):
        tokens = _related_tokens(catalog, card)

    assert list(tokens) == ["manifest"]


def test_scryfall_token_filter_requires_token_layout_and_matching_identity() -> None:
    """Une carte sticker ou un token de même nom mais d’un autre ID est refusé."""
    is_token = cast(
        Callable[..., bool], dynamic_attribute(gatherer, "is_scryfall_token_printing")
    )
    sticker_goblin: Card = {
        "name": "_____ Goblin",
        "layout": "normal",
        "oracle_id": "sticker-oracle",
    }
    right_token: Card = {
        "name": "Goblin",
        "layout": "token",
        "oracle_id": "goblin-oracle",
    }
    wrong_token: Card = {
        "name": "Goblin",
        "layout": "token",
        "oracle_id": "other-oracle",
    }

    assert not is_token(sticker_goblin)
    assert is_token(right_token, "goblin-oracle")
    assert not is_token(wrong_token, "goblin-oracle")


def test_related_scryfall_card_lookup_is_cached_by_card_id(tmp_path: Path) -> None:
    """Une carte Scryfall liée n’est chargée qu’une fois grâce au cache local."""
    lookup = cast(
        Callable[..., Card | None], dynamic_attribute(gatherer, "scryfall_card_by_id")
    )
    response = FakeScryfallResponse({"id": "token-card", "layout": "token"})
    session = requests.Session()
    with patch.object(gatherer, "_scryfall_api_get", return_value=response) as api_call:
        first = lookup("token-card", tmp_path, session)
        second = lookup("token-card", tmp_path, session)

    assert first == second
    assert first is not None and first["layout"] == "token"
    assert api_call.call_count == 1


def test_foretell_and_creature_token_are_discovered_together(tmp_path: Path) -> None:
    """Une impression française sans all_parts reprend les relations anglaises."""
    catalog = gatherer.GathererCatalog(tmp_path)
    ravenform: Card = {
        "name": "Ravenform",
        "oracle_text": "Its controller creates a Bird token.\nForetell {U}.",
        "lang": "fr",
        "all_parts": [{"component": "token", "name": "Bird", "id": "bird"}],
    }
    english: Card = {
        "all_parts": [
            {"component": "token", "name": "Bird", "id": "bird"},
            {"component": "combo_piece", "name": "Foretell", "id": "foretell",
             "type_line": "Card"},
            {"component": "combo_piece", "name": "Vega", "id": "vega",
             "type_line": "Legendary Creature — Bird Spirit"},
        ],
    }
    with (
        patch.object(gatherer, "scryfall_print_for", return_value=ravenform),
        patch.object(gatherer, "scryfall_printings_for_name", return_value=[english]),
    ):
        refs = _related_tokens(catalog, ravenform)
    assert set(refs) == {"bird", "foretell"}
    assert refs["foretell"]["scryfall_id"] == "foretell"


def test_token_search_includes_extras_and_keeps_separate_cache(tmp_path: Path) -> None:
    search = _search_printings()
    session = requests.Session()
    helper = {"id": "foretell", "layout": "token", "name": "Foretell", "lang": "en"}
    non_token = dict(helper, id="wrong", layout="normal")
    with patch.object(session, "get", side_effect=[
        FakeScryfallResponse({}, status_code=404),
        FakeScryfallResponse({"data": [helper, non_token], "has_more": False}),
    ]) as api:
        assert search("Foretell", "en", tmp_path, session) == []
        assert search("Foretell", "en", tmp_path, session, tokens_only=True) == [helper]
        assert search("Foretell", "en", tmp_path, session, tokens_only=True) == [helper]
    assert api.call_count == 2
    request_url = cast(str, api.call_args.args[0])
    assert "include:extras" in parse_qs(urlparse(request_url).query)["q"][0]


def test_token_resolution_merges_prints_but_keeps_distinct_birds() -> None:
    resolve = cast(
        Callable[[list[Card], Callable[[str], Card]], list[Card]],
        dynamic_attribute(gatherer, "resolve_token_refs"),
    )
    refs: list[Card] = [
        {"name": "Bird", "scryfall_id": "blue-a", "source": "Moxfield"},
        {"name": "Bird", "scryfall_id": "blue-b", "source": "Scryfall"},
        {"name": "Bird", "scryfall_id": "white", "source": "Moxfield"},
        {"name": "Foretell", "scryfall_id": "ordinary", "helper": True},
    ]
    def lookup(printing_id: str) -> Card:
        identities = {"blue-a": "blue", "blue-b": "blue", "white": "white"}
        return (
            {"id": printing_id, "layout": "token", "oracle_id": identities[printing_id]}
            if printing_id in identities else {"layout": "normal"}
        )
    resolved = resolve(refs, lookup)
    assert [ref["oracle_id"] for ref in resolved] == ["blue", "white"]
    assert resolved[0]["scryfall_id"] == "blue-a"
