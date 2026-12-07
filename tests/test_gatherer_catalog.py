from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast
from unittest.mock import patch

import requests

import gatherer
from tests.support import dynamic_attribute

Card = dict[str, object]
CatalogSearch = Callable[[str], list[Card]]


def _rsc_page(cards: list[Card], total_pages: int = 1) -> str:
    """Emballer les cartes dans le flux de données React utilisé par Gatherer."""
    stream = "0:" + json.dumps(
        {"totalPages": total_pages, "cards": {"items": cards}}, separators=(",", ":")
    )
    return f"<script>self.__next_f.push([1,{json.dumps(stream)}])</script>"


def _gatherer_printing(
    resource_id: str,
    name: str,
    *,
    oracle_name: str = "Birthing Pod",
    language: str = "en",
    slug: str = "birthing-pod",
) -> Card:
    """Créer une impression réaliste sans utiliser les données du cache utilisateur."""
    return {
        "resourceId": resource_id,
        "instanceName": name,
        "oracleName": oracle_name,
        "languageCode": language,
        "language": {"code": "fr-fr" if language == "fr" else "en-us"},
        "setCode": "NPH",
        "setName": "New Phyrexia",
        "setReleaseDate": "2011-05-13",
        "cardNumber": "104",
        "nameKebab": slug,
        "imageUrls": {"default": f"https://images.example/{resource_id}.png"},
    }


def _search(catalog: gatherer.GathererCatalog) -> CatalogSearch:
    return cast(CatalogSearch, dynamic_attribute(catalog, "printings_for_name"))


def _seed_search_cache(
    catalog: gatherer.GathererCatalog, name: str, cards: list[Card]
) -> None:
    key = hashlib.sha256(gatherer.norm(name).encode()).hexdigest()
    writer = cast(
        Callable[[str, object], None], dynamic_attribute(catalog, "_cache_write")
    )
    writer("search-v3-" + key, cards)


def test_search_cache_hit_avoids_gatherer_http_requests(tmp_path: Path) -> None:
    """Une recherche en cache ne doit déclencher aucune requête Gatherer."""
    catalog = gatherer.GathererCatalog(tmp_path)
    cached_card: Card = {
        "resourceId": "cache-1",
        "id": "cache-1",
        "name": "Birthing Pod",
        "oracleName": "Birthing Pod",
        "lang": "en",
        "image_uris": {"png": "https://images.example/cache.png"},
        "imageUrls": {"default": "https://images.example/cache.png"},
        "compositeCard": {
            "compositeType": "Doublefaced",
            "resourceId": "cache-back",
            "instanceName": "Birthing Pod Back Face",
            "oracleName": "Birthing Pod Back Face",
            "imageUrls": {"default": "https://images.example/cache-back.png"},
        },
    }
    _seed_search_cache(catalog, "Birthing Pod", [cached_card])
    with patch.object(catalog.session, "get", side_effect=AssertionError("cache miss")):
        results = _search(catalog)("Birthing Pod")

    assert [card["id"] for card in results] == ["cache-1"]
    faces = cast(list[Card], results[0]["card_faces"])
    assert [cast(dict[str, str], face["image_uris"])["png"] for face in faces] == [
        "https://images.example/cache.png",
        "https://images.example/cache-back.png",
    ]


def test_cached_search_does_not_match_a_card_only_mentioned_in_its_name(
    tmp_path: Path,
) -> None:
    """Une carte double homonyme ne devient pas une fausse impression."""
    catalog = gatherer.GathererCatalog(tmp_path)
    exact: Card = {
        "resourceId": "wheel",
        "id": "wheel",
        "name": "Wheel of Fortune",
        "oracleName": "Wheel of Fortune",
        "lang": "en",
        "image_uris": {"png": "https://images.example/wheel.png"},
        "imageUrls": {"default": "https://images.example/wheel.png"},
    }
    unrelated: Card = {
        "resourceId": "naktamun",
        "id": "naktamun",
        "name": "Naktamun Lorespinner // Wheel of Fortune",
        "oracleName": "Naktamun Lorespinner",
        "lang": "en",
        "image_uris": {"png": "https://images.example/naktamun.png"},
        "imageUrls": {"default": "https://images.example/naktamun.png"},
    }
    _seed_search_cache(catalog, "Wheel of Fortune", [exact, unrelated])

    results = _search(catalog)("Wheel of Fortune")

    assert [card["id"] for card in results] == ["wheel"]


def test_search_reads_later_pages_and_adds_localized_french_printings(
    tmp_path: Path,
) -> None:
    """La page 2 et la route localized Gatherer alimentent la même liste exacte."""
    catalog = gatherer.GathererCatalog(tmp_path)
    english = _gatherer_printing("en-1", "Birthing Pod")
    french = _gatherer_printing(
        "fr-1", "Cosse de gestation", language="fr", slug="cosse-de-gestation"
    )
    requested: list[str] = []

    def fake_get(url: str) -> str:
        requested.append(url)
        if "page=2" in url:
            return _rsc_page([english], total_pages=2)
        if "/search?" in url:
            return _rsc_page([], total_pages=2)
        if "/prints/" in url:
            return _rsc_page([french])
        return ""

    with patch.object(catalog, "_get", side_effect=fake_get):
        results = _search(catalog)("Birthing Pod")

    assert {card["id"] for card in results} == {"en-1", "fr-1"}
    assert any("page=2" in url for url in requested)
    assert any("/prints/birthing-pod/fr-fr" in url for url in requested)
    assert next(card for card in results if card["id"] == "fr-1")["lang"] == "fr"


def test_missing_detail_page_keeps_the_exact_search_result(tmp_path: Path) -> None:
    """Une page détail 404 n’efface pas l’impression exacte déjà trouvée."""
    catalog = gatherer.GathererCatalog(tmp_path)
    english = _gatherer_printing("en-1", "Birthing Pod")
    requested: list[str] = []

    def fake_get(url: str) -> str:
        requested.append(url)
        if "/search?" in url:
            return _rsc_page([english])
        if "/prints/" in url:
            return _rsc_page([])
        error_response = cast(object, type("Response", (), {"status_code": 404})())
        raise requests.HTTPError("404 detail route", response=error_response)

    with patch.object(catalog, "_get", side_effect=fake_get):
        results = _search(catalog)("Birthing Pod")

    assert [card["id"] for card in results] == ["en-1"]
    assert any("/NPH/en-us/104/" in url for url in requested)


def test_prefetch_printings_is_bounded_and_deduplicates_card_names(
    tmp_path: Path,
) -> None:
    """Independent Gatherer lookups overlap, stay bounded, and reuse duplicate names."""
    catalog = gatherer.GathererCatalog(tmp_path)
    simultaneous = threading.Barrier(3)
    names_seen: list[str] = []
    progress: list[tuple[int, int, str]] = []
    progress_lock = threading.Lock()

    def fake_lookup(name: str) -> list[Card]:
        simultaneous.wait(timeout=10)
        names_seen.append(name)
        return [{"name": name}]

    def record_progress(done: int, total: int, name: str) -> None:
        with progress_lock:
            progress.append((done, total, name))

    with (
        patch.object(gatherer, "GATHERER_LOOKUP_WORKERS", 3),
        patch.object(catalog, "printings_for_name", side_effect=fake_lookup),
    ):
        results, errors = catalog.prefetch_printings(
            [
                "Lightning Bolt",
                " lightning bolt ",
                "Counterspell",
                "Swords to Plowshares",
            ],
            record_progress,
        )

    assert errors == {}
    assert set(results) == {"lightning bolt", "counterspell", "swords to plowshares"}
    assert sorted(names_seen) == sorted(
        ["Lightning Bolt", "Counterspell", "Swords to Plowshares"]
    )
    assert sorted(done for done, _, _ in progress) == [1, 2, 3]
    assert all(total == 3 for _, total, _ in progress)


def test_gatherer_request_slots_remain_rate_limited_across_threads(
    tmp_path: Path,
) -> None:
    """Parallel workers reserve globally spaced request starts instead of bursting."""
    catalog = gatherer.GathererCatalog(tmp_path)

    def reserve(_index: int) -> float:
        return catalog.reserve_request_slot()

    with ThreadPoolExecutor(max_workers=4) as pool:
        starts = sorted(pool.map(reserve, range(4)))

    intervals = [
        later - earlier for earlier, later in zip(starts, starts[1:], strict=False)
    ]
    assert len(intervals) == 3
    assert all(interval >= gatherer.REQUEST_DELAY - 0.02 for interval in intervals)


def test_reading_cached_oracle_does_not_mutate_its_index(tmp_path: Path) -> None:
    """Deux lectures du même oracle ne réindexent pas ses impressions."""
    catalog = gatherer.GathererCatalog(tmp_path)
    printing: Card = {
        "id": "cached-printing",
        "oracle_id": "oracle",
        "image_uris": {"png": "https://images.example/cached.png"},
    }
    remember = cast(Callable[[Card], None], dynamic_attribute(catalog, "_remember"))
    read = cast(CatalogSearch, dynamic_attribute(catalog, "printings_for_oracle"))
    remember(printing)

    # Échouer immédiatement si la lecture tente de modifier la liste parcourue.
    with patch.object(catalog, "_remember", side_effect=AssertionError) as writer:
        assert read("oracle") == [printing]
        assert read("oracle") == [printing]
        assert read("absent") == []

    writer.assert_not_called()


def test_punctuated_name_is_retried_and_still_matched_exactly(tmp_path: Path) -> None:
    catalog = gatherer.GathererCatalog(tmp_path)
    name = "Fight the Horde!"
    english = _gatherer_printing("right-en", name, oracle_name=name, slug="fight")
    localized = _gatherer_printing(
        "right-fr",
        "Combattez la horde !",
        oracle_name=name,
        language="fr",
        slug="fight",
    )
    nearby = _gatherer_printing("wrong", "Fight the Horde Again", slug="wrong")
    _seed_search_cache(catalog, name, [])

    def fetch(url: str) -> str:
        if "searchTerm=Fight+the+Horde%21" in url:
            response = requests.Response()
            response.status_code = 404
            raise requests.HTTPError(response=response)
        if "searchTerm=Fight+the+Horde&" in url:
            return _rsc_page([nearby, english])
        if "/prints/fight/fr-fr" in url:
            return _rsc_page([localized])
        assert url.endswith("/NPH/en-us/104/fight")
        return _rsc_page([english])

    with patch.object(catalog, "_get", side_effect=fetch) as get:
        results = _search(catalog)(name)
        assert {card["id"] for card in results} == {"right-en", "right-fr"}
        assert get.call_count == 4
        _search(catalog)(name)
        assert get.call_count == 4


def test_an_empty_gatherer_page_is_not_cached_for_a_month(tmp_path: Path) -> None:
    """Page vide (maintenance) : la carte est recherchée de nouveau ensuite."""
    catalog = gatherer.GathererCatalog(tmp_path)
    english = _gatherer_printing("en-1", "Birthing Pod")
    pages = {"empty": True}

    def fake_get(url: str) -> str:
        if pages["empty"]:
            return "<html>Maintenance</html>"
        if "/search?" in url:
            return _rsc_page([english])
        return _rsc_page([])

    with patch.object(catalog, "_get", side_effect=fake_get):
        assert _search(catalog)("Birthing Pod") == []
        pages["empty"] = False
        assert [card["id"] for card in _search(catalog)("Birthing Pod")] == ["en-1"]


def test_a_remote_identifier_never_becomes_a_cache_path() -> None:
    key = cast(Callable[[str], str], dynamic_attribute(gatherer, "_detail_cache_key"))
    assert key("4f0c2a6e-1d2b-4b6c-9e3f-0a1b2c3d4e5f") == (
        "detail-4f0c2a6e-1d2b-4b6c-9e3f-0a1b2c3d4e5f"
    )
    unsafe = key("../../evil")
    assert unsafe.startswith("detail-") and "/" not in unsafe and ".." not in unsafe


class _RateLimited:
    status_code = 429
    content = b""

    def __init__(self, retry_after: str) -> None:
        self.headers = {"Retry-After": retry_after}

    def raise_for_status(self) -> None:
        raise requests.HTTPError("429", response=cast(requests.Response, self))

    def close(self) -> None:
        pass


def test_a_long_retry_after_stops_instead_of_retrying_early(tmp_path: Path) -> None:
    """Retry-After: 120 → abandon, sans nouvelles tentatives au bout de 30 s."""
    catalog = gatherer.GathererCatalog(tmp_path)
    session = requests.Session()
    with (
        patch.object(catalog, "_request_session", return_value=session),
        patch.object(session, "get", return_value=_RateLimited("120")) as get,
        patch("gatherer.time.sleep") as sleep,
    ):
        fetch = cast(Callable[[str], str], dynamic_attribute(catalog, "_get"))
        try:
            fetch("https://gatherer.wizards.com/search?x")
        except requests.HTTPError:
            pass
        else:
            raise AssertionError("HTTP 429 attendu")
    assert get.call_count == 1
    assert all(call.args[0] < 60 for call in sleep.call_args_list)


class _Ok:
    status_code = 200
    content = b"ok"
    text = "ok"
    headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_giving_up_on_a_long_retry_after_does_not_freeze_other_lookups(
    tmp_path: Path,
) -> None:
    """Retry-After: 3600 sur une carte : les suivantes attendent au plus 60 s."""
    catalog = gatherer.GathererCatalog(tmp_path)
    session = requests.Session()
    clock = [1000.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] += seconds

    with (
        patch.object(catalog, "_request_session", return_value=session),
        patch.object(session, "get", side_effect=[_RateLimited("3600"), _Ok()]),
        patch("gatherer.time.sleep", side_effect=sleep),
        patch("gatherer.time.monotonic", side_effect=lambda: clock[0]),
    ):
        fetch = cast(Callable[[str], str], dynamic_attribute(catalog, "_get"))
        try:
            fetch("https://gatherer.wizards.com/search?a")
        except requests.HTTPError:
            pass
        assert fetch("https://gatherer.wizards.com/search?b") == "ok"
    assert waits and max(waits) <= 60


def test_an_empty_french_prints_page_keeps_the_search_out_of_the_cache(
    tmp_path: Path,
) -> None:
    catalog = gatherer.GathererCatalog(tmp_path)
    english = _gatherer_printing("en-1", "Birthing Pod")
    french = _gatherer_printing(
        "fr-1", "Cosse de gestation", language="fr", slug="cosse-de-gestation"
    )
    state = {"maintenance": True}

    def fake_get(url: str) -> str:
        if "/search?" in url:
            return _rsc_page([english])
        if "/prints/" in url:
            return (
                "<html>Maintenance</html>"
                if state["maintenance"]
                else _rsc_page([french])
            )
        return _rsc_page([english])

    with patch.object(catalog, "_get", side_effect=fake_get):
        assert [card["id"] for card in _search(catalog)("Birthing Pod")] == ["en-1"]
        state["maintenance"] = False
        found = {card["id"] for card in _search(catalog)("Birthing Pod")}
    assert found == {"en-1", "fr-1"}
