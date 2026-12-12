from __future__ import annotations

import io
import queue
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
import requests
from PIL import Image

import gatherer
import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]
from tests.test_image_cache import FakeImageResponse


def test_image_requests_share_cooldown_per_host() -> None:
    """Pendant une pause Gatherer, le CDN des images Scryfall reste accessible."""
    pacer = gatherer.ImageRequestPacer(interval=0.025)
    first = "https://gatherer-static.wizards.com/image.png"
    other = "https://cards.scryfall.io/image.png"
    clock = 5.0
    delays: list[float] = []

    def current_time() -> float:
        return clock

    def sleep(seconds: float) -> None:
        nonlocal clock
        delays.append(seconds)
        clock += seconds

    with (
        patch.object(gatherer.time, "monotonic", current_time),
        patch.object(gatherer.time, "sleep", sleep),
    ):
        pacer.wait(first)
        pacer.defer(first, 2)
        pacer.wait(other)
        assert delays == []
        with pytest.raises(gatherer.ImageDownloadDeferred) as pending:
            pacer.wait(first)
        assert pending.value.retry_at == 7.0
        clock = 7.0
        pacer.wait(first)
        assert delays == []


def test_distinct_originals_download_together_and_same_uri_downloads_once(
    tmp_path: Path,
) -> None:
    """Deux aperçus du même fichier ne partagent jamais une écriture concurrente."""
    buffer = io.BytesIO()
    with Image.new("RGBA", (80, 112), (16, 48, 64, 128)) as image:
        image.putpixel((0, 0), (255, 255, 255, 255))
        image.save(buffer, format="PNG")
    original = buffer.getvalue()
    first_started = threading.Event()
    second_started = threading.Event()
    release = threading.Event()
    urls: list[str] = []
    first = "https://cards.scryfall.io/first.png"
    with _hidden_app() as app:
        lock_for = cast(
            Callable[[str], object], dynamic_attribute(app, "_preview_image_lock")
        )
        other = next(
            url
            for index in range(100)
            if lock_for(url := f"https://cards.scryfall.io/{index}.png")
            is not lock_for(first)
        )
        download = cast(
            Callable[[str, Path, requests.Session], bool],
            dynamic_attribute(app, "_download_preview_file"),
        )

        def get(uri: str, **_kwargs: object) -> FakeImageResponse:
            urls.append(uri)
            (first_started if uri == first else second_started).set()
            assert release.wait(5)
            return FakeImageResponse(original)

        def fetch(uri: str, name: str) -> None:
            with requests.Session() as session:
                with patch.object(session, "get", side_effect=get):
                    download(uri, tmp_path / name, session)

        with ThreadPoolExecutor(max_workers=3) as pool:
            future_a = pool.submit(fetch, first, "first.img")
            try:
                assert first_started.wait(5)
                future_duplicate = pool.submit(fetch, first, "first.img")
                future_other = pool.submit(fetch, other, "other.img")
                assert second_started.wait(5)
            finally:
                release.set()
            future_a.result(timeout=5)
            future_duplicate.result(timeout=5)
            future_other.result(timeout=5)

    assert urls == [first, other]
    assert (tmp_path / "first.img").read_bytes() == original
    assert (tmp_path / "other.img").read_bytes() == original
    assert not list(tmp_path.glob("*.part"))


def test_background_download_failure_cannot_erase_a_valid_dpi() -> None:
    """Les événements peuvent arriver dans un ordre différent de leurs requêtes."""
    with _hidden_app() as app:
        record = cast(
            Callable[[str, float | None], None],
            dynamic_attribute(app, "_record_image_dpi"),
        )
        record("https://cards.scryfall.io/card.png", 297.1)
        record("https://cards.scryfall.io/card.png", None)
        assert app.image_dpis == {"https://cards.scryfall.io/card.png": 297.1}


def test_binary_pdf_configuration_is_restored_when_export_fails() -> None:
    """Le réglage du processus d'export ne s'applique pas aux autres appelants."""
    config = dynamic_attribute(gatherer, "rl_config")
    original = dynamic_attribute(config, "useA85")
    create_pdf = cast(Callable[[], int], dynamic_attribute(gatherer, "run_cli"))

    def fail() -> int:
        assert dynamic_attribute(config, "useA85") == 0
        raise RuntimeError("Export impossible")

    with (
        patch.object(gatherer, "main", fail),
        patch.object(config, "useA85", 1),
    ):
        with pytest.raises(RuntimeError, match="Export impossible"):
            create_pdf()
        assert dynamic_attribute(config, "useA85") == 1
    assert dynamic_attribute(config, "useA85") == original


def test_long_http_date_cooldown_prevents_retry_on_the_same_host(
    tmp_path: Path,
) -> None:
    """Une date Retry-After s'applique à tous les téléchargements du CDN."""
    date = 1_764_000_000.0
    pacer = gatherer.ImageRequestPacer()
    response = FakeImageResponse(
        b"busy",
        status_code=429,
        headers={"Retry-After": formatdate(date + 120, usegmt=True)},
    )
    download = cast(
        Callable[..., str | None], dynamic_attribute(gatherer, "download_image")
    )
    session = requests.Session()
    prefix = "https://cards.scryfall.io"
    with (
        patch.object(gatherer.time, "time", return_value=date),
        patch.object(gatherer.time, "monotonic", return_value=3.0),
        patch.object(gatherer.time, "sleep") as sleep,
        patch.object(session, "get", return_value=response) as get,
    ):
        with pytest.raises(gatherer.ImageDownloadDeferred) as first:
            download(f"{prefix}/one.png", tmp_path / "one.png", session, pacer=pacer)
        with pytest.raises(gatherer.ImageDownloadDeferred) as second:
            download(f"{prefix}/two.png", tmp_path / "two.png", session, pacer=pacer)
    assert first.value.retry_at == second.value.retry_at == 123.0
    assert first.value.request_failed and not second.value.request_failed
    get.assert_called_once()
    sleep.assert_not_called()
    assert response.closed


def test_preview_queue_defers_blocked_host_work_without_blocking_ready_jobs() -> None:
    jobs = gui.PreviewJobs()
    jobs.put(("before retry",), priority=0)
    deferred = jobs.take()
    assert deferred is not None
    jobs.defer(deferred, time.monotonic() + 120, retries=1)
    jobs.put(("other host",), priority=3)

    ready = jobs.take()
    assert ready is not None and ready.arguments == ("other host",)
    jobs.close()
    assert jobs.take() is None and jobs.qsize() == 0


def test_wait_for_work_leaves_the_job_queued_and_returns_on_close() -> None:
    """Un aperçu attend son premier travail sans le prendre, ni bloquer la fermeture."""
    jobs = gui.PreviewJobs()
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(jobs.wait_for_work)
        time.sleep(0.05)
        assert not waiting.done()
        jobs.put(("visible",), priority=0)
        waiting.result(timeout=5)
        assert jobs.qsize() == 1
        taken = jobs.take()
        assert taken is not None and taken.arguments == ("visible",)

        stopped = pool.submit(jobs.wait_for_work)
        jobs.close()
        stopped.result(timeout=5)
    assert jobs.closed


def test_paused_queue_preserves_priority_and_close_discards_waiting_work() -> None:
    jobs = gui.PreviewJobs()
    jobs.pause()
    jobs.put(("background",), priority=3)
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(jobs.take)
        jobs.put(("visible",), priority=0)
        assert not worker.done()
        jobs.resume()
        selected = worker.result(timeout=5)
        assert selected is not None and selected.arguments == ("visible",)

        jobs.pause()
        stopped = pool.submit(jobs.take)
        jobs.close()
        assert stopped.result(timeout=5) is None
    assert jobs.qsize() == 0


def test_worker_remeasures_after_retry_after_without_publishing_failure(
    tmp_path: Path,
) -> None:
    """La mesure reste différée jusqu'à la réception du même original."""
    uri = "https://cards.scryfall.io/selected.png"
    buffer = io.BytesIO()
    with Image.new("RGB", (745, 1040), "navy") as image:
        image.putpixel((0, 0), (255, 255, 255))
        image.save(buffer, format="PNG")
    throttled = FakeImageResponse(b"", status_code=429, headers={"Retry-After": "0.05"})
    success = FakeImageResponse(buffer.getvalue())
    with _hidden_app() as app:
        events: queue.Queue[tuple[str, object]] = queue.Queue()
        app.events = events
        replies = iter((throttled, success))
        get_original = cast(Callable[..., object], requests.Session.get)

        def get_target(session: requests.Session, url: str, **kwargs: object) -> object:
            if url != uri:
                return get_original(session, url, **kwargs)
            return next(replies)

        with (
            patch.object(gui, "PREVIEW_DIR", tmp_path),
            patch.object(
                requests.Session, "get", autospec=True, side_effect=get_target
            ) as get,
        ):
            app.preview_jobs.put(("quality_dpi", app.preview_generation, uri))
            while True:
                name, value = events.get(timeout=5)
                if name == "quality_dpi":
                    generation, measured_uri, dpi = cast(
                        tuple[object, str, float], value
                    )
                    break
        assert generation is app.preview_generation and measured_uri == uri
        assert dpi == pytest.approx(297.142857)
        requested_urls = [
            str(call.args[1]) for call in get.call_args_list if len(call.args) > 1
        ]
        assert requested_urls.count(uri) == 2


def test_cli_respects_long_cooldown_across_cards(tmp_path: Path) -> None:
    session = requests.Session()
    pacer = gatherer.ImageRequestPacer(interval=0)
    download = cast(
        Callable[..., tuple[list[str], str]],
        dynamic_attribute(gatherer, "download_card"),
    )
    prefix = "https://gatherer-static.wizards.com"
    later = FakeImageResponse(b"", status_code=429, headers={"Retry-After": "120"})
    with patch.object(session, "get", return_value=later) as get:
        files, first_error = download(
            {"image_uris": {"png": f"{prefix}/first.png"}},
            tmp_path,
            session,
            pacer=pacer,
        )
        files_2, second_error = download(
            {"image_uris": {"png": f"{prefix}/second.png"}},
            tmp_path,
            session,
            pacer=pacer,
        )

    assert not files and not files_2
    assert "HTTP 429" in first_error and "délai de reprise" in second_error
    get.assert_called_once()
