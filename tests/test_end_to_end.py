"""Offline end-to-end scenario: decklist, preparation, preview, edition, PDF.

Gatherer, Scryfall and image downloads are replaced by deterministic doubles;
everything else (parsing, preparation workers, preview thumbnails, the
edition window, the export selections and the generator) is the real code.
The final PDF is checked by the quality comparator of ``quality_guards``.
"""

from __future__ import annotations

import hashlib
import io
import sys
from collections.abc import Callable
from pathlib import Path
from queue import Queue
from typing import cast
from unittest.mock import Mock, patch

import pytest
from PIL import Image
from reportlab import rl_config

import gatherer
import gui
from tests.quality_guards import check_fingerprint, pdf_fingerprint, placed_images
from tests.support import dynamic_attribute
from tests.synthetic_cards import FULL_SIZE, SourceKind, card_image, resized
from tests.test_edition_previews import choose_edition, finish_dialog, wait_for
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]

Card = dict[str, object]
DECKLIST = "2 Alpha Card\n1 Double Card\n1 Plain Card\n"
# Image of every URI: (seed, format). Only lossless sources, to compare pixels.
IMAGES: dict[str, tuple[int, SourceKind]] = {
    "https://gatherer.invalid/alpha-1.png": (51, "png"),
    "https://gatherer.invalid/alpha-2.png": (52, "png_alpha"),
    "https://gatherer.invalid/double-front.png": (53, "png"),
    "https://gatherer.invalid/double-back.png": (54, "png_palette"),
    "https://gatherer.invalid/plain.png": (55, "webp"),
}


def printing(card_id: str, name: str, number: str, **extra: object) -> Card:
    return {
        "id": card_id,
        "name": name,
        "oracleName": name,
        "oracle_id": f"{name}-oracle",
        "lang": "fr",
        "set": "TST",
        "set_name": "Test Set",
        "collector_number": number,
        "type_line": "Créature — Test",
        "image_uris": {"png": f"https://gatherer.invalid/{card_id}.png"},
    } | extra


PRINTINGS: dict[str, list[Card]] = {
    "Alpha Card": [
        printing("alpha-1", "Alpha Card", "1"),
        printing("alpha-2", "Alpha Card", "2"),
    ],
    "Double Card": [
        printing(
            "double",
            "Double Card",
            "3",
            image_uris=None,
            card_faces=[
                {"image_uris": {"png": "https://gatherer.invalid/double-front.png"}},
                {"image_uris": {"png": "https://gatherer.invalid/double-back.png"}},
            ],
        )
    ],
    "Plain Card": [printing("plain", "Plain Card", "4")],
}


def source_bytes(uri: str) -> bytes:
    seed, kind = IMAGES[uri]
    image = card_image(seed, FULL_SIZE)
    buffer = io.BytesIO()
    if kind == "png_alpha":
        image.putalpha(resized(Image.linear_gradient("L"), FULL_SIZE))
        image.save(buffer, "PNG")
    elif kind == "png_palette":
        image.quantize(colors=64).save(buffer, "PNG")
    elif kind == "webp":
        image.save(buffer, "WEBP", lossless=True)
    else:
        image.save(buffer, "PNG")
    return buffer.getvalue()


def fake_download_image(
    uri: str, dest: Path, *_args: object, **_options: object
) -> str | None:
    """Network double: the image of a known URI, a 404 message otherwise."""
    if uri not in IMAGES:
        return "404 (réseau désactivé)"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(source_bytes(uri))
    return None


def fake_catalog() -> Mock:
    catalog = Mock()
    catalog.session = Mock()

    def iter_printings(
        names: list[str], *_args: object, **_options: object
    ) -> list[tuple[str, list[Card], None]]:
        return [(name, PRINTINGS[name], None) for name in names]

    def printings_for_language(name: str, language: str) -> list[Card]:
        return PRINTINGS.get(name, []) if language == "fr" else []

    catalog.iter_printings.side_effect = iter_printings
    catalog.printings_for_language.side_effect = printings_for_language
    catalog.related_token_refs.return_value = {}
    return catalog


def no_scryfall(*_args: object, **_options: object) -> list[Card]:
    return []


def drain(app: gui.DeckPrintApp) -> None:
    poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
    events = cast(Queue[tuple[str, object]], dynamic_attribute(app, "events"))
    while not events.empty():
        poll()


def item_named(app: gui.DeckPrintApp, name: str) -> Card:
    items = cast(list[Card], dynamic_attribute(app, "card_items"))
    return next(item for item in items if item["name"] == name)


def test_decklist_to_pdf_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setattr(gui, "CACHE_DIR", cache)
    monkeypatch.setattr(gui, "PREVIEW_DIR", cache / "previews")
    monkeypatch.setattr(rl_config, "invariant", 1)
    catalog = fake_catalog()
    out = tmp_path / "pdf"
    with (
        _hidden_app() as app,
        patch.object(gui.generator, "GathererCatalog", return_value=catalog),
        patch.object(gui.generator, "scryfall_printings_for_name", no_scryfall),
        patch.object(gui.generator, "prefetch_scryfall_printings", no_scryfall),
        patch.object(gui.generator, "download_image", fake_download_image),
        patch.object(gatherer, "download_image", fake_download_image),
        patch.object(app, "_maybe_search_placeholder_editions"),
    ):
        # 1. Decklist and preparation, with the real worker thread.
        app.deck_text.insert("1.0", DECKLIST)
        app.prepare()
        assert app.worker is not None
        app.worker.join(10)
        assert not app.worker.is_alive()
        wait_for(app.root, lambda: (drain(app), app.prepared)[1])
        alpha = item_named(app, "Alpha Card")
        double = item_named(app, "Double Card")
        assert [item["quantity"] for item in (alpha, double)] == [2, 1]

        # 2. The previews are rendered and shown on the visible tiles.
        app.root.deiconify()
        wait_for(
            app.root,
            lambda: all(
                len(cast(dict[int, object], item.get("preview_thumbnail_bytes", {})))
                >= faces
                for item, faces in ((alpha, 1), (double, 2))
            ),
        )
        tiles = cast(dict[object, Card], dynamic_attribute(app, "preview_active_tiles"))
        assert len(tiles) == 3

        # 3. Edition window: the first copy of Alpha Card takes the other printing.
        app.quality_enabled = False
        open_editions = cast(
            Callable[[str, int], None], dynamic_attribute(app, "_open_copy_editions")
        )
        open_editions("card", int(str(alpha["grid_index"])))
        state = cast(Card, dynamic_attribute(app, "copy_popup_state"))
        candidates = cast(list[Card], alpha["candidates"])
        other = next(i for i, card in enumerate(candidates) if card["id"] == "alpha-2")
        choose_edition(app, 0, other)
        finish_dialog(state, "Appliquer")
        assert alpha["copy_printing_ids"] == ["alpha-2", "alpha-1"]

        # 4. Export: the GUI hands its selections to the real generator.
        app.output_dir.set(str(out))
        app.pdf_name.set("end-to-end.pdf")
        with patch.object(gui.threading, "Thread") as thread:
            app.generate()
        argv, env, inputs = thread.call_args.kwargs["args"]
        run = cast(Callable[..., None], thread.call_args.kwargs["target"])
        with patch.object(gui.subprocess, "Popen", return_value=Mock(stdout=[])):
            run(argv, env, inputs)
        with (
            patch.object(sys, "argv", argv[1:]),
            patch.object(gatherer, "GathererCatalog", return_value=catalog),
        ):
            assert gatherer.run_cli() == 0

    pdf = out / "end-to-end.pdf"
    check_fingerprint("pdf_fingerprints.json", "end_to_end", pdf_fingerprint(pdf))
    expected = [
        "https://gatherer.invalid/alpha-2.png",
        "https://gatherer.invalid/alpha-1.png",
        "https://gatherer.invalid/double-front.png",
        "https://gatherer.invalid/double-back.png",
        "https://gatherer.invalid/plain.png",
    ]
    placed = [image for page in placed_images(pdf) for image in page]
    assert len(placed) == len(expected)
    for uri, image in zip(expected, placed, strict=True):
        with Image.open(io.BytesIO(source_bytes(uri))) as source:
            pixels = source.convert("RGBA").convert("RGB")
        assert image.convert("RGB").tobytes() == pixels.tobytes(), uri
        stored = gatherer.preview_image_path(cache / "previews", uri)
        assert (
            hashlib.sha256(stored.read_bytes()).digest()
            == hashlib.sha256(source_bytes(uri)).digest()
        )


def test_restored_deck_exports_after_one_click(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reprise d'un deck puis génération réelle après les mesures de qualité."""
    cache = tmp_path / "cache"
    monkeypatch.setattr(gui, "CACHE_DIR", cache)
    monkeypatch.setattr(gui, "PREVIEW_DIR", cache / "previews")
    catalog = fake_catalog()
    output = tmp_path / "pdf"
    saved = tmp_path / "deck.json"
    with (
        patch.object(gui.generator, "GathererCatalog", return_value=catalog),
        patch.object(gui.generator, "scryfall_printings_for_name", no_scryfall),
        patch.object(gui.generator, "prefetch_scryfall_printings", no_scryfall),
        patch.object(gui.generator, "download_image", fake_download_image),
        patch.object(gatherer, "download_image", fake_download_image),
        patch.object(gui.DeckPrintApp, "_maybe_search_placeholder_editions"),
    ):
        with _hidden_app() as app:
            app.deck_text.insert("1.0", DECKLIST)
            app.prepare()
            assert app.worker is not None
            app.worker.join(10)
            assert not app.worker.is_alive()
            wait_for(app.root, lambda: (drain(app), app.prepared)[1])
            app.output_dir.set(str(output))
            save = cast(
                Callable[[Path], bool], dynamic_attribute(app, "_save_session_file")
            )
            assert save(saved)

        with _hidden_app() as restored:
            restore = cast(
                Callable[[Path], None],
                dynamic_attribute(restored, "_restore_session_file"),
            )
            restore(saved)
            assert restored.prepared
            with (
                patch.object(
                    restored, "_quality_findings", return_value=([], 1)
                ) as quality,
                patch.object(restored, "_queue_item_quality"),
                patch.object(gui.threading, "Thread") as thread,
            ):
                restored.generate()
                thread.assert_not_called()
                quality.return_value = ([], 0)
                refresh = cast(
                    Callable[[], None],
                    dynamic_attribute(restored, "_refresh_print_quality"),
                )
                refresh()
                restored.root.update()
                thread.assert_called_once()
                argv, env, inputs = thread.call_args.kwargs["args"]
                run = cast(Callable[..., None], thread.call_args.kwargs["target"])
                with patch.object(
                    gui.subprocess, "Popen", return_value=Mock(stdout=[])
                ):
                    run(argv, env, inputs)
            with (
                patch.object(sys, "argv", argv[1:]),
                patch.object(gatherer, "GathererCatalog", return_value=catalog),
            ):
                assert gatherer.run_cli() == 0
    assert (output / "deck-a4.pdf").is_file()