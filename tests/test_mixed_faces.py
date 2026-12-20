"""The two printed sides may come from distinct editions without image conversion."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import requests

import gatherer
import gui
from src.app import deck_session
from tests.support import dynamic_attribute
from tests.test_edition_previews import LocalDeck, finish_dialog

Printing = dict[str, object]
mix = cast(
    Callable[[Printing, Printing], Printing],
    dynamic_attribute(gui, "mixed_face_printing"),
)
face_uris = cast(
    Callable[[Printing], tuple[str, ...]], dynamic_attribute(gui, "card_face_uris")
)
download_card = cast(
    Callable[[Printing, Path, requests.Session], tuple[list[str], str]],
    dynamic_attribute(gatherer, "download_card"),
)


def _printing(card_id: str, front: str, back: str) -> Printing:
    return {
        "id": card_id, "name": "Transforming Card", "lang": "en", "set": card_id,
        "set_name": card_id, "layout": "transform",
        "card_faces": [
            {"image_uris": {"png": front}},
            {"image_uris": {"png": back}},
        ],
    }


def test_mixed_printing_keeps_the_exact_two_source_images(tmp_path: Path) -> None:
    """The PDF downloader receives the front and back URIs actually selected."""
    first = _printing("a", "https://example.test/a-front.png", "https://example.test/a-back.png")
    second = _printing("b", "https://example.test/b-front.png", "https://example.test/b-back.png")
    mixed = mix(first, second)
    assert face_uris(mixed) == (
        "https://example.test/a-front.png", "https://example.test/b-back.png",
    )
    assert mixed["mixed_face_source_ids"] == ["a", "b"]
    assert mix(first, second)["id"] == mixed["id"]

    downloaded: list[str] = []

    def fake_download(
        uri: str, destination: Path, _session: requests.Session,
        _logger: gatherer.ApiLogger | None = None,
    ) -> None:
        downloaded.append(uri)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"image")
        return None

    with patch.object(gatherer, "download_image", fake_download):
        files, error = download_card(mixed, tmp_path, requests.Session())
    assert error == ""
    assert len(files) == 2
    assert downloaded == list(face_uris(mixed))


def test_split_card_is_not_mixed() -> None:
    """Two rules panels on one physical face are not a double-faced card."""
    first = _printing("a", "front", "back")
    first["layout"] = "room"
    second = _printing("b", "front2", "back2")
    try:
        mix(first, second)
    except ValueError:
        pass
    else:
        raise AssertionError("A room card cannot be mixed as two printed sides")


def test_custom_two_face_visual_uses_two_files() -> None:
    """A custom printing retains both assets and reports the weaker face's DPI."""
    app = object.__new__(gui.DeckPrintApp)
    custom_printing = cast(
        Callable[[str, tuple[str, float], str, tuple[str, float] | None],
                 tuple[Printing, float]],
        dynamic_attribute(app, "_custom_printing"),
    )
    card, dpi = custom_printing(
        "Custom", ("file:///front.png", 300.0), "fr", ("file:///back.png", 240.0),
    )
    assert face_uris(card) == ("file:///front.png", "file:///back.png")
    assert dpi == 240.0
    assert card == deck_session.snapshot_item({"selected": card})["selected"]


def test_mixed_faces_are_saved_per_copy(tmp_path: Path) -> None:
    """Changing the back of copy two leaves copy one untouched after applying."""
    deck = LocalDeck(tmp_path, 2)
    base = deck.cards[1]
    other = dict(base, id="other", set="OTHER", set_name="Other")
    other["card_faces"] = list(reversed(cast(list[object], base["card_faces"])))
    deck.cards.append(other)
    deck.item["selected"] = base
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        activate = cast(Callable[[int], None], dynamic_attribute(app, "_activate_copy"))
        activate(1)
        picker = cast(ttk.Combobox, state["back_choice"])
        ids = cast(list[str], state["back_ids"])
        picker.current(ids.index("other"))
        change_back = cast(
            Callable[[], None], dynamic_attribute(app, "_back_edition_changed")
        )
        change_back()
        finish_dialog(state, "Appliquer")
        selected_ids = cast(list[str], deck.item["copy_printing_ids"])
        assert selected_ids[0] == "two"
        assert selected_ids[1].startswith("mixed-")
        mixed = next(card for card in deck.cards if card["id"] == selected_ids[1])
        assert face_uris(mixed) == (
            "https://images.invalid/large.png", "https://images.invalid/large.png",
        )
        snapshot = deck_session.snapshot_item(deck.item)
        assert snapshot["copy_printing_ids"] == selected_ids


def test_apply_to_all_copies_includes_the_back_face(tmp_path: Path) -> None:
    """The existing apply-all action carries both sides of the active exemplar."""
    deck = LocalDeck(tmp_path, 2)
    base = deck.cards[1]
    other = dict(base, id="other", set="OTHER", set_name="Other")
    other["card_faces"] = list(reversed(cast(list[object], base["card_faces"])))
    deck.cards.append(other)
    deck.item["selected"] = base
    with deck.visible(tmp_path) as app:
        state = deck.open_dialog(app)
        picker = cast(ttk.Combobox, state["back_choice"])
        picker.current(cast(list[str], state["back_ids"]).index("other"))
        change_back = cast(
            Callable[[], None], dynamic_attribute(app, "_back_edition_changed")
        )
        change_back()
        finish_dialog(state, "Appliquer à tous")
        finish_dialog(state, "Appliquer")
        selected_ids = cast(list[str], deck.item["copy_printing_ids"])
        assert len(selected_ids) == 2
        assert selected_ids[0] == selected_ids[1]
        assert selected_ids[0].startswith("mixed-")
