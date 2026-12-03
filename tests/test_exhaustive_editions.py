"""Regressions for complete language-specific edition catalogues."""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import pytest
import requests

import gatherer
import gui
from tests import test_gatherer_catalog
from tests.support import dynamic_attribute
from tests.test_scryfall_behaviors import FakeScryfallResponse

Card = dict[str, object]
_gatherer_printing = cast(
    Callable[..., Card], dynamic_attribute(test_gatherer_catalog, "_gatherer_printing")
)
_rsc_page = cast(
    Callable[..., str], dynamic_attribute(test_gatherer_catalog, "_rsc_page")
)
_seed_search_cache = cast(
    Callable[[gatherer.GathererCatalog, str, list[Card]], None],
    dynamic_attribute(test_gatherer_catalog, "_seed_search_cache"),
)


def test_gatherer_english_printings_read_every_page_and_keep_exact_card(
    tmp_path: Path,
) -> None:
    """The localized printing route can expose editions after the first page."""
    catalog = gatherer.GathererCatalog(tmp_path)
    initial = _gatherer_printing("en-first", "Birthing Pod")
    final = _gatherer_printing("en-final", "Birthing Pod")
    wrong = _gatherer_printing("wrong", "Birthing Pod Back", oracle_name="Related Card")
    wrong_language = _gatherer_printing("fr", "Cosse de gestation", language="fr")
    _seed_search_cache(catalog, "Birthing Pod", [initial])
    urls: list[str] = []

    def get(url: str) -> str:
        urls.append(url)
        if url.endswith("/en-us"):
            return _rsc_page([initial, wrong], total_pages=21)
        if url.endswith("?page=21"):
            return _rsc_page([final, wrong_language], total_pages=21)
        return _rsc_page([], total_pages=21)

    lookup = cast(
        Callable[[str, str], list[Card]],
        dynamic_attribute(catalog, "printings_for_language"),
    )
    with patch.object(catalog, "_get", side_effect=get):
        assert [card["id"] for card in lookup("Birthing Pod", "en")] == [
            "en-first",
            "en-final",
        ]
        assert [card["id"] for card in lookup("Birthing Pod", "en")] == [
            "en-first",
            "en-final",
        ]
    assert len(urls) == 21
    assert urls[-1].endswith("/prints/birthing-pod/en-us?page=21")


def test_gatherer_retries_an_incomplete_language_listing(tmp_path: Path) -> None:
    """A broken later page keeps the available editions and is retried next time."""
    catalog = gatherer.GathererCatalog(tmp_path)
    first = _gatherer_printing("first", "Birthing Pod")
    second = _gatherer_printing("second", "Birthing Pod")
    _seed_search_cache(catalog, "Birthing Pod", [first])
    lookup = cast(
        Callable[[str, str], list[Card]],
        dynamic_attribute(catalog, "printings_for_language"),
    )
    page1 = _rsc_page([first], total_pages=2)
    with patch.object(
        catalog,
        "_get",
        side_effect=[
            page1,
            requests.ConnectionError("page 2"),
            page1,
            _rsc_page([second]),
        ],
    ) as get:
        assert [card["id"] for card in lookup("Birthing Pod", "en")] == ["first"]
        assert [card["id"] for card in lookup("Birthing Pod", "en")] == [
            "first",
            "second",
        ]
    assert get.call_count == 4


def test_scryfall_group_caches_each_requested_language(tmp_path: Path) -> None:
    """A later English promo must survive a common FR/EN search and cache hit."""
    batch = cast(
        Callable[..., None], dynamic_attribute(gatherer, "prefetch_scryfall_printings")
    )
    lookup = cast(
        Callable[..., list[Card]],
        dynamic_attribute(gatherer, "scryfall_printings_for_name"),
    )
    french = {"id": "french", "name": "Alpha", "lang": "fr"}
    english = {"id": "english", "name": "Alpha", "lang": "en"}
    late_promo = {"id": "promo", "name": "Alpha", "lang": "en", "set": "promo"}
    first = FakeScryfallResponse(
        {
            "data": [french, english],
            "has_more": True,
            "next_page": "https://api.scryfall.com/cards/search?page=2",
        }
    )
    second = FakeScryfallResponse({"data": [late_promo], "has_more": False})
    with (
        requests.Session() as session,
        patch.object(gatherer, "_scryfall_api_get", side_effect=[first, second]) as get,
    ):
        batch(["Alpha", "Beta"], tmp_path, session, languages={"fr", "en"})
        assert lookup("Alpha", "fr", tmp_path, session) == [french]
        assert lookup("Alpha", "en", tmp_path, session) == [english, late_promo]
    assert get.call_count == 2
    query = parse_qs(urlparse(str(get.call_args_list[0].args[1])).query)
    assert query["q"] == ['(!"Alpha" or !"Beta") (lang:en or lang:fr)']
    assert query["unique"] == ["prints"]
    assert query["include_variations"] == ["true"]


@pytest.mark.parametrize("languages", [{"fr"}, {"en"}, {"fr", "en"}])
def test_prepare_queries_both_sources_for_each_enabled_language(
    tmp_path: Path, languages: set[str]
) -> None:
    """An available Gatherer edition must never suppress either Scryfall language."""
    prepare = cast(
        Callable[..., dict[str, object]],
        dynamic_attribute(gui.DeckPrintApp, "_prepare_card"),
    )

    def printing(print_id: str, language: str) -> Card:
        return {
            "id": print_id,
            "name": "Alpha",
            "lang": language,
            "image_uris": {"large": f"https://images.example/{print_id}.jpg"},
        }

    initial = printing("initial-en", "en")

    def gatherer_printings(_catalog: object, _name: str, language: str) -> list[Card]:
        return [printing(f"gatherer-{language}", language)]

    def scryfall_printings(_name: str, language: str, *_: object) -> list[Card]:
        return [printing(f"scryfall-{language}", language)]

    gathered = Mock(side_effect=gatherer_printings)
    scryfall = Mock(side_effect=scryfall_printings)
    with (
        requests.Session() as session,
        patch.object(gui, "CACHE_DIR", tmp_path),
        patch.object(gui.generator, "printings_for_language", gathered),
        patch.object(gui.generator, "scryfall_printings_for_name", scryfall),
    ):
        item = prepare(
            SimpleNamespace(api_logger=Mock()),
            SimpleNamespace(_request_session=lambda: session),
            {"input_name": "Alpha", "quantity": 1},
            0,
            [initial],
            None,
            languages,
        )
    candidates = cast(list[Card], item["candidates"])
    expected = {
        f"{provider}-{lang}"
        for provider in ("gatherer", "scryfall")
        for lang in languages
    }
    if "en" in languages:
        expected.add("initial-en")
    assert {card["id"] for card in candidates} == expected
    assert {call.args[2] for call in gathered.call_args_list} == languages
    assert {call.args[1] for call in scryfall.call_args_list} == languages
