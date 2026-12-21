"""Bilingual token regressions. All artwork and network calls stay local."""

import json
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import Mock, patch
from uuid import UUID

import pytest
import requests
from PIL import Image

import gatherer
import gui
from src.app.core.token_art import matching_artwork
from src.app.infra.wizards_tokens import artwork_index
from tests.support import dynamic_attribute
from tests.test_edition_previews import LocalDeck, finish_dialog, popup_rows

Card = dict[str, object]
GOBLIN = "4465eff4-5851-4721-a248-866c686c2ab8"
SHAMAN = "4ece8767-a2e0-42fc-aadf-86a4ae863343"


def test_gallery_has_stable_distinct_language_and_printing_ids() -> None:
    ids: set[object] = set()
    urls: set[str] = set()
    for oracle, group in artwork_index().items():
        assert str(UUID(oracle)) == oracle
        for art in group:
            assert art.oracle == oracle and art.french
            for lang in ("fr", "en"):
                card = art.printing(lang)
                uri = cast(dict[str, str], card["image_uris"])["png"]
                assert uri.startswith("https://media.wizards.com/")
                assert f"/{lang}_" in uri and uri not in urls
                assert card["id"] not in ids
                assert card["native_dpi"] in (370 / 3.5, 902 / 3.5, 1039 / 3.5)
                ids.add(card["id"])
                urls.add(uri)
    assert len(ids) >= 292


def test_unknown_or_ambiguous_goblins_never_inherit_another_tokens_art() -> None:
    index = artwork_index()
    other = "43b2d6cb-ddbd-4053-921b-b462a74525d4"
    assert not matching_artwork(index, {"oracle_id": other, "name": "Goblin"}, [])
    assert not matching_artwork(index, {"name": "Goblin"}, [])
    assert not matching_artwork(
        index, {"name": "Goblin"}, [{"oracle_id": GOBLIN}, {"oracle_id": other}]
    )
    assert matching_artwork(index, {"oracle_id": GOBLIN}, [])[0].name == "Goblin"
    assert matching_artwork(index, {"oracle_id": SHAMAN}, [])[0].name == "Goblin Shaman"


@pytest.mark.parametrize(
    "name", ["Energy Reserve", "Réserve d’énergie", "Réserve d'énergie"]
)
@pytest.mark.parametrize("languages", [{"fr"}, {"en"}, {"fr", "en"}])
def test_local_edition_survives_provider_outage(
    name: str, languages: set[str],
) -> None:
    app = object.__new__(gui.DeckPrintApp)
    app.api_logger = Mock()
    catalog = Mock()
    catalog.printings_for_language.side_effect = requests.Timeout()
    prepare = cast(Callable[..., Card], dynamic_attribute(app, "_prepare_token"))
    with (
        patch.object(gui.generator, "scryfall_printings_for_name",
                     side_effect=requests.Timeout()) as lookups,
        patch.object(requests.Session, "get") as http,
    ):
        result = prepare(catalog, {"name": name, "quantity": 3}, languages)
    assert result["quantity"] == 3
    assert {c["lang"] for c in cast(list[Card], result["candidates"])} == languages
    chosen = cast(Card, result["selected"])
    assert chosen["lang"] == ("fr" if "fr" in languages else "en")
    label = cast(Callable[[Card], str], dynamic_attribute(gui, "candidate_label"))
    assert "Wizards" in label(chosen)
    assert lookups.call_count == len(languages)
    http.assert_not_called()


def test_cli_shaman_thumbnail_does_not_replace_high_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A low-resolution gallery image must not suppress the Scryfall lookup."""
    deck = tmp_path / "prepared.json"
    deck.write_text(json.dumps({"rows": [], "tokens": [{"name": "Goblin Shaman"}]}))
    monkeypatch.setattr(sys, "argv", [
        "prototype.py", "--out", str(tmp_path), "--prepared-deck", str(deck),
        "--include-tokens", "--no-pdf",
    ])
    en = {
        "id": "sharp", "lang": "en", "name": "Goblin Shaman", "oracle_id": SHAMAN,
        "layout": "token", "image_uris": {"png": "https://images.invalid/en.png"},
    }
    catalog = Mock()
    catalog.printings_for_name.return_value = []
    catalog.printings_for_oracle.return_value = []
    with (
        patch.object(gatherer, "GathererCatalog", return_value=catalog),
        patch.object(gatherer, "scryfall_printings_for_name",
                     side_effect=[[en], []]) as search,
        patch.object(gatherer, "download_card", return_value=(["sharp.png"], "")) as dl,
    ):
        assert gatherer.main() == 0
    assert search.call_count == 2
    assert dl.call_args.args[0]["id"] == "sharp"


def test_token_menu_imports_webp_in_both_languages(tmp_path: Path) -> None:
    """Reusing a file with another language must not select the previous copy."""
    deck = LocalDeck(tmp_path, 2)
    image = tmp_path / "original.webp"
    Image.new("RGB", (744, 1039), "red").save(image, lossless=True)
    with (
        deck.visible(tmp_path, token=True) as app,
        patch.object(gui, "WORK_DIR", tmp_path),
        patch.object(gui.filedialog, "askopenfilename", return_value=str(image)),
    ):
        state = deck.open_dialog(app)
        pending = [cast(tk.Misc, state["window"])]
        while pending:
            widget = pending.pop()
            if isinstance(widget, ttk.Menubutton) and widget.cget("text") == (
                "Sources de jetons"
            ):
                menu = cast(tk.Menu, widget.nametowidget(str(widget.cget("menu"))))
                break
            pending.extend(widget.winfo_children())
        else:
            pytest.fail("Menu des sources de jetons absent")
        for lang in ("EN", "FR"):
            menu.invoke(f"Importer un visuel {lang}…")
            assert deck.cards[-1]["lang"] == lang.lower()
            assert popup_rows(state)[0]["selected_id"] == deck.cards[-1]["id"]
            assert popup_rows(state)[1]["selected_id"] == "front"
        assert deck.cards[-1]["id"] != deck.cards[-2]["id"]
        finish_dialog(state, "Appliquer")
        original = next((tmp_path / "custom-assets").glob("*.webp"))
        assert original.read_bytes() == image.read_bytes()
