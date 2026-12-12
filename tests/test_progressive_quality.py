from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch

import pytest
import requests
from PIL import Image

import gatherer
import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import (
    _hidden_app,  # pyright: ignore[reportPrivateUsage]
    _virtual_items,  # pyright: ignore[reportPrivateUsage]
)

Item = dict[str, object]
Dpis = dict[str, float | None]
recommend = cast(
    Callable[[Item, float, Dpis], tuple[Item, float] | None],
    dynamic_attribute(gui, "recommend_printing"),
)
print_dpi = cast(
    Callable[[Item, str, Dpis], float | None],
    dynamic_attribute(gui, "measured_print_dpi"),
)
preview_uri = cast(Callable[[Item], str | None], dynamic_attribute(gui, "preview_uri"))
candidate_label = cast(Callable[[Item], str], dynamic_attribute(gui, "candidate_label"))


def test_partial_preparation_keeps_existing_tiles_and_editions() -> None:
    """Une section arrivée après une autre conserve les choix déjà faits."""
    with _hidden_app() as app:
        land = _virtual_items(1)[0]
        land.update(kind="card", index=0)
        printing = cast(Item, land["selected"])
        printing["type_line"] = "Land"
        commander = _virtual_items(1)[0]
        commander.update(kind="card", index=1, board="commander")
        append = cast(
            Callable[[Item], None], dynamic_attribute(app, "_append_prepared_item")
        )
        layout = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_prepared_sections")
        )
        install = cast(
            Callable[[Item], None], dynamic_attribute(app, "_install_preparation")
        )
        with (
            patch.object(app.root, "after", return_value="progressive-layout"),
            patch.object(app, "_notify_completion_async"),
            patch.object(app, "_queue_preview"),
        ):
            app.preparation_loading = True
            append(land)
            layout()
            land_index = land["grid_index"]
            land["face_mode"] = "face2"
            assert [title for _, title in app.preview_section_headers] == [
                "Terrains (1)"
            ]
            assert app.generate_button.instate(["disabled"])
            append(commander)
            layout()
            install(
                {
                    "rows": [
                        {"input_name": "Land", "quantity": 1},
                        {"input_name": "Commander", "quantity": 1},
                    ],
                    "cards": [dict(land), dict(commander)],
                    "tokens": [],
                    "languages": ["fr"],
                    "include_tokens": False,
                    "source": "1 Land",
                    "is_url": False,
                }
            )

        assert cast(list[Item], dynamic_attribute(app, "card_items"))[0] is land
        assert land["grid_index"] == land_index and land["face_mode"] == "face2"
        assert [title for _, title in app.preview_section_headers] == [
            "Commandant (1)",
            "Terrains (1)",
        ]
        assert app.generate_button.instate(["!disabled"])


def make_printing(key: str, language: str) -> Item:
    return {
        "id": key,
        "lang": language,
        "image_uris": {"png": f"https://cards.scryfall.io/{key}.png"},
    }


def test_resolution_warning_includes_offscreen_exemplars_and_prefers_french() -> None:
    """La résolution faible du deuxième choix compte même si la tuile est hors écran."""
    with _hidden_app() as app:
        first = make_printing("first", "fr")
        low = make_printing("low", "fr")
        french = make_printing("fr", "fr")
        english = make_printing("en", "en")
        item: Item = {
            "quantity": 2,
            "selected": first,
            "name": "Card",
            "candidates": [first, low, french, english],
            "copy_printing_ids": ["first", "low"],
            "kind": "card",
            "grid_index": 12,
        }
        app.card_items = [item]
        app.image_dpis = {
            f"https://cards.scryfall.io/{key}.png": dpi
            for key, dpi in (
                ("first", 300.0),
                ("low", 120.0),
                ("fr", 244.0),
                ("en", 297.0),
            )
        }
        with (
            patch.object(app, "_schedule_variant_scan"),
            patch.object(app, "_maybe_search_placeholder_editions"),
        ):
            refresh = cast(
                Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
            )
            refresh()
        assert app.quality_status.get() == "1 visuel(s) sous 200 DPI"
        assert recommend(item, 120.0, app.image_dpis) == (first, 300.0)
        app.image_dpis.pop("https://cards.scryfall.io/first.png")
        assert recommend(item, 120.0, app.image_dpis) == (french, 244.0)
        app.image_dpis.pop("https://cards.scryfall.io/fr.png")
        assert recommend(item, 120.0, app.image_dpis) is None
        app.image_dpis["https://cards.scryfall.io/first.png"] = None
        app.image_dpis["https://cards.scryfall.io/fr.png"] = None
        item["placeholder_search_state"] = "running"
        assert recommend(item, 120.0, app.image_dpis) is None
        item["placeholder_search_state"] = "complete"
        assert recommend(item, 120.0, app.image_dpis) == (english, 297.0)
        assert item["selected"] is first
        assert item["copy_printing_ids"] == ["first", "low"]


def test_quality_of_double_face_follows_the_face_to_be_printed() -> None:
    printing: Item = {
        "card_faces": [
            {"image_uris": {"png": "front"}},
            {"image_uris": {"png": "back"}},
        ]
    }
    resolutions: Dpis = {"front": 297.0, "back": 106.0}
    assert print_dpi(printing, "face1", resolutions) == 297.0
    assert print_dpi(printing, "both", resolutions) == 106.0
    assert print_dpi(printing, "face2", resolutions) == 106.0


def test_visible_work_precedes_background_resolution_scans() -> None:
    jobs = gui.PreviewJobs()
    put = cast(Callable[..., None], dynamic_attribute(jobs, "put"))
    take = cast(Callable[[], gui.PreviewJob], dynamic_attribute(jobs, "take"))
    put(("full scan",), priority=3)
    put(("selected card offscreen",), priority=2)
    put(("visible menu",), priority=1)
    put(("visible preview",))
    assert [take().arguments for _ in range(4)] == [
        ("visible preview",),
        ("visible menu",),
        ("selected card offscreen",),
        ("full scan",),
    ]


def measure_fallback(
    app: gui.DeckPrintApp, payload: tuple[object, ...], measurements: dict[str, float]
) -> Item:
    measure = cast(
        Callable[..., None], dynamic_attribute(app, "_measure_format_fallbacks")
    )

    def measure_url(url: str, *_args: object) -> float:
        return measurements[url]

    with (
        patch.object(app, "_measure_preview_image", side_effect=measure_url),
        patch.object(dynamic_attribute(app, "events"), "put") as event,
    ):
        measure(*payload[1:], requests.Session(), measurements)
    assert event.call_count == 1
    ready = cast(tuple[str, tuple[object, ...]], event.call_args.args[0])
    assert ready[0] == "format_ready"
    return cast(Item, ready[1][3])


def test_failed_png_adds_an_explicit_fallback_without_switching_editions() -> None:
    with _hidden_app() as app:
        item = _virtual_items(1)[0]
        card = cast(Item, item["selected"])
        card["image_uris"] = {"png": "primary", "large": "large", "normal": "normal"}
        item.update(kind="card", grid_index=0, candidate_dpis={})
        app.card_items = [item]
        app.image_dpis = {"primary": None}
        fallback = cast(
            Callable[[Item], None], dynamic_attribute(app, "_format_fallbacks")
        )
        with patch.object(app.preview_jobs, "put") as queued:
            fallback(item)
        payload = cast(tuple[object, ...], queued.call_args.args[0])
        assert payload[-1] == [("large", "normal")]
        alternative = measure_fallback(app, payload, {"large": 267.4})
        received = cast(
            Callable[..., None], dynamic_attribute(app, "_offer_format_fallback")
        )
        received("card", 0, alternative, {"large": 267.4}, "both")
        assert item["selected"] is card
        assert preview_uri(card) == "primary"
        assert preview_uri(alternative) == "large"
        assert "JPEG large de secours" in candidate_label(alternative)
        assert item["candidate_dpis"] == {1: 267.4}


def test_explicit_fallback_export_reuses_original_preview_bytes(tmp_path: Path) -> None:
    output = tmp_path / "images"
    output.mkdir()
    cache = tmp_path / "cache"
    (cache / "previews").mkdir(parents=True)
    card = make_printing("original", "fr")
    jpeg = "https://cards.scryfall.io/large/front/image.jpg"
    card.update(image_format="large", image_uris={"png": "primary", "large": jpeg})
    preview = gatherer.preview_image_path(cache / "previews", jpeg)
    old = output / (preview.stem + ".png")
    with Image.new("RGB", (265, 370), "navy") as image:
        image.save(old)
    with Image.new("RGB", (672, 936), "navy") as image:
        image.paste("white", (0, 0, 100, 100))
        image.save(preview, format="JPEG")
    download = cast(
        Callable[..., tuple[list[str], str]],
        dynamic_attribute(gatherer, "download_card"),
    )
    session = requests.Session()
    with patch.object(session, "get", side_effect=AssertionError) as http:
        files, error = download(card, output, session, cache_dir=cache)
    assert not error and len(files) == 1
    assert (output / files[0]).read_bytes() == preview.read_bytes()
    http.assert_not_called()


@pytest.mark.parametrize(("status", "attempts"), [(400, 2), (404, 1)])
def test_unavailable_image_has_bounded_requests(
    tmp_path: Path, status: int, attempts: int
) -> None:
    response = requests.Response()
    response.status_code = status
    response.url = "https://cards.scryfall.io/missing.png"
    download = cast(
        Callable[..., str | None], dynamic_attribute(gatherer, "download_image")
    )
    session = requests.Session()
    with (
        patch.object(session, "get", return_value=response) as get,
        patch.object(response, "close", Mock()),
        patch.object(gatherer.time, "sleep"),
    ):
        error = download(response.url, tmp_path / "missing.png", session)
    assert error and str(status) in error
    assert get.call_count == attempts


def test_face_one_fallback_does_not_require_or_replace_the_back() -> None:
    with _hidden_app() as app:
        selected: Item = {
            "id": "transform",
            "lang": "fr",
            "card_faces": [
                {"image_uris": {"png": "front.png", "large": "front.jpg"}},
                {"image_uris": {"png": "back.png"}},
            ],
        }
        item: Item = {
            "name": "Transform",
            "quantity": 1,
            "kind": "card",
            "grid_index": 0,
            "face_mode": "face1",
            "selected": selected,
            "candidates": [selected],
        }
        app.card_items = [item]
        app.image_dpis = {"front.png": None}
        fallback = cast(
            Callable[[Item], None], dynamic_attribute(app, "_format_fallbacks")
        )
        with patch.object(app.preview_jobs, "put") as queued:
            fallback(item)
        payload = cast(tuple[object, ...], queued.call_args.args[0])
        alternative = measure_fallback(app, payload, {"front.jpg": 267.4})
        uri_for_face = cast(
            Callable[[Item, int], str | None], dynamic_attribute(gui, "preview_uri")
        )
        assert payload[4] == "face1"
        assert uri_for_face(alternative, 0) == "front.jpg"
        assert uri_for_face(alternative, 1) == "back.png"


def test_quality_dialog_updates_while_open() -> None:
    with _hidden_app() as app:
        low = make_printing("low", "fr")
        better = make_printing("better", "fr")
        app.card_items = [
            {
                "name": "Card",
                "quantity": 1,
                "kind": "card",
                "grid_index": 0,
                "selected": low,
                "candidates": [low, better],
            }
        ]
        app.image_dpis = {"https://cards.scryfall.io/low.png": 106.0}
        open_dialog = cast(
            Callable[[], None], dynamic_attribute(app, "_open_quality_details")
        )
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        open_dialog()
        table = app.quality_table
        assert table is not None
        row = table.get_children()[0]
        app.image_dpis["https://cards.scryfall.io/better.png"] = 297.0
        with (
            patch.object(app, "_schedule_variant_scan"),
            patch.object(app, "_maybe_search_placeholder_editions"),
        ):
            refresh()
        assert "297 DPI" in str(table.item(row, "values"))


def test_export_waits_for_the_selected_visuels(tmp_path: Path) -> None:
    with _hidden_app() as app:
        app.prepared = True
        app.quality_enabled = True
        app.prepared_include_tokens = True
        app.deck_text.insert("1.0", "1 Card")
        app.output_dir.set(str(tmp_path))
        selected = make_printing("pending", "fr")
        app.card_items = [{"name": "Card", "quantity": 1, "selected": selected}]
        with (
            patch.object(gui.threading, "Thread") as worker,
            patch.object(gui.messagebox, "askyesno") as confirm,
        ):
            app.generate()
        worker.assert_not_called()
        confirm.assert_not_called()
        assert "1 en attente" in app.status.get()


def test_truncated_jpeg_is_redownloaded_before_marking_it_valid(tmp_path: Path) -> None:
    image = tmp_path / "card.jpg"
    with Image.new("RGB", (672, 936), "navy") as source:
        source.paste("white", (0, 0, 100, 100))
        source.save(image, format="JPEG")
    complete = image.read_bytes()
    image.write_bytes(complete[:-10])
    response = requests.Response()
    response.status_code = 200
    response.url = "https://cards.scryfall.io/card.jpg"
    download = cast(
        Callable[..., str | None], dynamic_attribute(gatherer, "download_image")
    )
    session = requests.Session()
    with (
        patch.object(session, "get", return_value=response) as get,
        patch.object(response, "close"),
        patch.object(response, "iter_content", return_value=[complete]),
    ):
        assert download(response.url, image, session) is None
    assert image.read_bytes() == complete
    get.assert_called_once()


def test_fallback_waits_for_both_faces_and_can_mix_formats() -> None:
    with _hidden_app() as app:
        selected: Item = {
            "id": "transform",
            "lang": "fr",
            "card_faces": [
                {"image_uris": {"png": "front.png", "large": "front.jpg"}},
                {"image_uris": {"png": "back.png", "normal": "back.jpg"}},
            ],
        }
        item: Item = {
            "name": "Transform",
            "quantity": 1,
            "kind": "card",
            "grid_index": 0,
            "face_mode": "both",
            "selected": selected,
            "candidates": [selected],
        }
        app.card_items = [item]
        app.image_dpis = {"front.png": None}
        fallback = cast(
            Callable[[Item], None], dynamic_attribute(app, "_format_fallbacks")
        )
        with patch.object(app.preview_jobs, "put") as queued:
            fallback(item)
            queued.assert_not_called()
            app.image_dpis["back.png"] = None
            fallback(item)
        payload = cast(tuple[object, ...], queued.call_args.args[0])
        alternative = measure_fallback(
            app, payload, {"front.jpg": 267.4, "back.jpg": 194.3}
        )
        assert alternative["image_formats_by_face"] == {"0": "large", "1": "normal"}
        assert alternative["image_format"] == "mixed"


def test_quality_refresh_can_precede_layout_of_unavailable_card() -> None:
    """Le rappel DPI peut passer avant la création de la tuile suivante."""
    with _hidden_app() as app:
        app.card_items = [{"name": "Absent", "kind": "card", "quantity": 1}]
        refresh = cast(
            Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
        )
        refresh()
        assert "1 visuel(s) indisponible(s)" in app.quality_status.get()


@pytest.mark.parametrize(
    "low_quality,accepted", [(False, True), (True, True), (True, False)]
)
def test_export_resumes_after_pending_quality_checks(
    tmp_path: Path, low_quality: bool, accepted: bool
) -> None:
    """Un clic suffit, y compris si un avertissement doit être confirmé."""
    with _hidden_app() as app:
        app.prepared = True
        app.quality_enabled = True
        app.output_dir.set(str(tmp_path))
        app.rows = [{"input_name": "Card", "quantity": 1}]
        selected = make_printing("pending", "fr")
        item = {"name": "Card", "quantity": 1, "selected": selected}
        app.card_items = [item]
        app.token_items = []
        with (
            patch.object(app, "_quality_findings", return_value=([], 1)) as quality,
            patch.object(app, "_queue_item_quality"),
            patch.object(gui.threading, "Thread") as worker,
            patch.object(gui.messagebox, "askyesno", return_value=accepted) as confirm,
        ):
            app.generate()
            worker.assert_not_called()
            findings = [(item, 106.0, False)] if low_quality else []
            quality.return_value = (findings, 0)
            refresh = cast(
                Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
            )
            refresh()
            app.root.update()
            assert worker.call_count == int(not low_quality or accepted)
            assert confirm.call_count == int(low_quality)


def test_stopping_quality_checks_cancels_pending_export(tmp_path: Path) -> None:
    """Un arrêt après la fin des mesures annule aussi le rappel différé."""
    with _hidden_app() as app:
        app.prepared = True
        app.quality_enabled = True
        app.output_dir.set(str(tmp_path))
        app.rows = [{"input_name": "Card", "quantity": 1}]
        app.card_items = [
            {"name": "Card", "quantity": 1, "selected": make_printing("pending", "fr")}
        ]
        with (
            patch.object(app, "_quality_findings", return_value=([], 1)) as quality,
            patch.object(app, "_queue_item_quality"),
            patch.object(gui.threading, "Thread") as worker,
        ):
            app.generate()
            quality.return_value = ([], 0)
            refresh = cast(
                Callable[[], None], dynamic_attribute(app, "_refresh_print_quality")
            )
            refresh()
            stop = cast(
                Callable[[], None], dynamic_attribute(app, "_stop_visual_checks")
            )
            stop()
            app.root.update()
            worker.assert_not_called()