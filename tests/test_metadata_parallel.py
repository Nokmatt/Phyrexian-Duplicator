from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import pytest

import gatherer
import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]
from tests.test_scryfall_behaviors import Card, FakeScryfallResponse


@pytest.fixture
def scryfall_request() -> Iterator[tuple[Mock, Mock]]:
    """Réserver les réponses simulées à la session de ce test."""
    session, replies = Mock(), Mock()
    original = cast(
        Callable[..., object], dynamic_attribute(gatherer, "_scryfall_api_get")
    )

    def request(
        active_session: object, url: str, *args: object, **kwargs: object
    ) -> object:
        if active_session is session:
            return replies(url, *args, **kwargs)
        return original(active_session, url, *args, **kwargs)

    with patch.object(gatherer, "_scryfall_api_get", side_effect=request):
        yield session, replies


def test_scryfall_waits_between_starts_without_serializing_http() -> None:
    """La deuxième recherche démarre pendant que la première attend le serveur."""
    first_started = threading.Event()
    second_started = threading.Event()
    release = threading.Event()
    response = Mock(status_code=200)
    api_get = cast(
        Callable[..., object], dynamic_attribute(gatherer, "_scryfall_api_get")
    )
    session = Mock()

    def reply(url: str, **_kwargs: object) -> object:
        if url.endswith("first"):
            first_started.set()
            assert release.wait(8)
        else:
            second_started.set()
        return response

    session.get.side_effect = reply
    with (
        patch.object(gatherer, "SCRYFALL_MIN_INTERVAL", 0.001),
        patch.object(gatherer, "SCRYFALL_LAST_REQUEST", 0.0),
        patch.object(gatherer, "SCRYFALL_BLOCKED_UNTIL", 0.0),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        first = pool.submit(api_get, session, "https://api.scryfall.com/first")
        try:
            assert first_started.wait(8)
            second = pool.submit(api_get, session, "https://api.scryfall.com/second")
            assert second_started.wait(8)
            assert second.result(8) is response and not first.done()
        finally:
            release.set()
        assert first.result(8) is response


def test_duplicate_printing_queries_share_one_download(
    tmp_path: Path,
    scryfall_request: tuple[Mock, Mock],
) -> None:
    """Deux workers accèdent à la même liste complète et au même cache."""
    search = cast(
        Callable[..., list[Card]],
        dynamic_attribute(gatherer, "scryfall_printings_for_name"),
    )
    card: Card = {"id": "example", "name": "Example", "lang": "fr"}
    response = FakeScryfallResponse({"data": [card], "has_more": False})
    entered = threading.Event()
    release = threading.Event()

    def read(*_args: object) -> FakeScryfallResponse:
        entered.set()
        assert release.wait(8)
        return response

    session, get = scryfall_request
    get.side_effect = read
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(search, "Example", "fr", tmp_path, session)
        try:
            assert entered.wait(8)
            two = pool.submit(search, "Example", "fr", tmp_path, session)
        finally:
            release.set()
        assert one.result(8) == two.result(8) == [card]
    get.assert_called_once()


def test_second_page_404_keeps_the_first_page_without_caching_partial(
    tmp_path: Path,
    scryfall_request: tuple[Mock, Mock],
) -> None:
    search = cast(
        Callable[..., list[Card]],
        dynamic_attribute(gatherer, "scryfall_printings_for_name"),
    )
    one: Card = {"id": "one", "name": "Example", "lang": "fr"}
    two: Card = {"id": "two", "name": "Example", "lang": "fr"}
    first = FakeScryfallResponse(
        {
            "data": [one],
            "has_more": True,
            "next_page": "https://api.scryfall.com/cards/search?page=2",
        }
    )
    missing = FakeScryfallResponse({}, status_code=404)
    last = FakeScryfallResponse({"data": [two], "has_more": False})
    session, get = scryfall_request
    get.side_effect = [first, missing, first, last]
    assert search("Example", "fr", tmp_path, session) == [one]
    assert not list(tmp_path.rglob("search-*.json"))
    assert search("Example", "fr", tmp_path, session) == [one, two]
    assert get.call_count == 4


def test_preparation_overlaps_metadata_but_preserves_source_order(
    tmp_path: Path,
) -> None:
    with _hidden_app() as app:
        catalog = Mock()
        catalog.iter_printings.return_value = [
            ("First", [], None),
            ("Second", [], None),
        ]
        events: queue.Queue[tuple[str, object]] = queue.Queue()
        app.events = events
        second_started = threading.Event()

        def prepare_card(
            _catalog: object, row: Card, index: int, *_args: object
        ) -> Card:
            if index == 0:
                assert second_started.wait(8)
            else:
                second_started.set()
            return {"kind": "card", "index": index, "name": row["input_name"]}

        prepare = cast(
            Callable[[str, bool, bool, set[str]], None],
            dynamic_attribute(app, "_prepare_worker"),
        )
        with (
            patch.object(gui, "CACHE_DIR", tmp_path),
            patch.object(gui.generator, "GathererCatalog", return_value=catalog),
            patch.object(app, "_prepare_card", side_effect=prepare_card),
        ):
            prepare("1 First\n1 Second", False, False, {"fr", "en"})

        prepared = [
            cast(dict[str, list[Card]], val)["cards"]
            for event, val in list(events.queue)
            if event == "prepared"
        ]
        assert [[card["name"] for card in cards] for cards in prepared] == [
            ["First", "Second"]
        ]


def test_french_group_loads_all_pages_and_leaves_absences_for_exact_lookup(
    tmp_path: Path,
    scryfall_request: tuple[Mock, Mock],
) -> None:
    batch = cast(
        Callable[..., None], dynamic_attribute(gatherer, "prefetch_scryfall_french")
    )
    search = cast(
        Callable[..., list[Card]],
        dynamic_attribute(gatherer, "scryfall_printings_for_name"),
    )
    alpha: Card = {
        "id": "a1",
        "name": "Alpha",
        "lang": "fr",
        "released_at": "2024-01-01",
    }
    alpha_print: Card = {"id": "a2", "name": "Alpha", "lang": "fr"}
    beta: Card = {"id": "b1", "name": "Beta", "lang": "fr"}
    unrelated: Card = {"id": "skip", "name": "Alpha II", "lang": "fr"}
    wrong_language: Card = {"id": "skip-en", "name": "Alpha", "lang": "en"}
    first = FakeScryfallResponse(
        {
            "data": [alpha, unrelated, wrong_language],
            "has_more": True,
            "next_page": "https://api.scryfall.com/cards/search?page=2",
        }
    )
    second = FakeScryfallResponse(
        {"data": [beta, alpha_print, alpha], "has_more": False}
    )
    missing = FakeScryfallResponse({}, 404)
    session, call = scryfall_request
    call.side_effect = [first, second, missing]
    batch(["Alpha", "Beta", "Gamma"], tmp_path, session)
    assert search("Alpha", "fr", tmp_path, session) == [alpha, alpha_print]
    assert search("Beta", "fr", tmp_path, session) == [beta]
    assert call.call_count == 2
    assert search("Gamma", "fr", tmp_path, session) == []
    assert call.call_count == 3

    url = str(call.call_args_list[0].args[0])
    terms = parse_qs(urlparse(url).query)
    assert terms["q"] == ['(!"Alpha" or !"Beta" or !"Gamma") lang:fr']
    assert terms["unique"] == ["prints"]


def test_incomplete_french_group_does_not_seed_any_candidate_cache(
    tmp_path: Path,
    scryfall_request: tuple[Mock, Mock],
) -> None:
    batch = cast(
        Callable[..., None], dynamic_attribute(gatherer, "prefetch_scryfall_french")
    )
    first = FakeScryfallResponse(
        {
            "data": [{"id": "a", "name": "Alpha", "lang": "fr"}],
            "has_more": True,
            "next_page": "https://api.scryfall.com/cards/search?page=2",
        }
    )
    failure = FakeScryfallResponse({}, status_code=503)
    session, call = scryfall_request
    call.side_effect = [first, failure]
    batch(["Alpha", "Beta"], tmp_path, session)
    assert not list(tmp_path.rglob("search-*.json"))
