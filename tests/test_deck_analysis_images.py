"""Card pictures of the hover preview, final decklist and selected-swap simulation."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from PIL import Image

from app.infra.card_images import (
    PREVIEW_HEIGHT,
    ScryfallCardImages,
    image_urls,
    pick_printing,
)
from app.viewmodels.deck_analysis_vm import DeckAnalysisViewModel, Services
from tests.test_deck_analysis_sources import (
    Combos,
    FakeStats,
    client,
    lines,
    oracle,
    wait_ready,
)


def printing(
    lang: str, highres: bool, *, faces: int = 1, label: str = ""
) -> dict[str, object]:
    url = f"https://cards.example/{label or lang}"
    if faces == 1:
        return {"lang": lang, "highres_image": highres, "image_uris": {"large": url}}
    return {
        "lang": lang,
        "highres_image": highres,
        "card_faces": [{"image_uris": {"large": f"{url}-{i}"}} for i in range(faces)],
    }


def jpeg(size: tuple[int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "red").save(buffer, format="JPEG")
    return buffer.getvalue()


class PictureSession(requests.Session):
    """Scryfall search answers by card name, and pictures for any other URL."""

    def __init__(self, prints: dict[str, list[dict[str, object]]]) -> None:
        super().__init__()
        self.prints = prints
        self.urls: list[str] = []

    def request(
        self, method: str | bytes, url: str | bytes, *args: object, **kwargs: object
    ) -> requests.Response:
        address = str(url)
        self.urls.append(address)
        response = requests.Response()
        response.status_code = 200
        if address.startswith("https://api.scryfall.com/cards/search"):
            query = parse_qs(urlsplit(address).query)["q"][0]
            name = query.split('"')[1]
            found = self.prints.get(name)
            response.status_code = 200 if found else 404
            body = json.dumps({"data": found or []}).encode()
        else:
            body = jpeg((672, 936))
        response._content = body  # pyright: ignore[reportPrivateUsage] -- building a canned requests.Response
        return response


def test_pick_prefers_high_resolution_then_french() -> None:
    low_fr = printing("fr", False, label="low-fr")
    high_en = printing("en", True, label="high-en")
    high_fr = printing("fr", True, label="high-fr")
    assert pick_printing([low_fr, high_en]) is high_en
    assert pick_printing([low_fr, high_en, high_fr]) is high_fr
    assert pick_printing([printing("en", False), low_fr]) is low_fr
    assert pick_printing([{"lang": "fr"}]) is None
    assert image_urls(printing("en", True, faces=2)) == (
        "https://cards.example/en-0",
        "https://cards.example/en-1",
    )


def test_preview_downloads_once_and_joins_faces(tmp_path: Path) -> None:
    session = PictureSession(
        {
            "Delver of Secrets // Insectile Aberration": [
                printing("en", True, faces=2)
            ],
            "Sol Ring": [printing("fr", True)],
        }
    )
    images = ScryfallCardImages(
        client(session, tmp_path / "json"), session, tmp_path / "images"
    )
    path = images.preview("Delver of Secrets // Insectile Aberration")
    assert path is not None
    with Image.open(path) as picture:
        assert picture.height == PREVIEW_HEIGHT
        assert picture.width > 2 * picture.height * 0.7
    count = len(session.urls)
    assert images.preview("Delver of Secrets // Insectile Aberration") == path
    assert len(session.urls) == count
    assert images.preview("Unknown card") is None


def test_split_name_falls_back_to_the_first_face(tmp_path: Path) -> None:
    session = PictureSession({"Fire": [printing("fr", True)]})
    images = ScryfallCardImages(
        client(session, tmp_path / "json"), session, tmp_path / "images"
    )
    assert images.preview("Fire // Ice") is not None


class FakeImages:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.asked: list[str] = []

    def preview(self, name: str) -> Path | None:
        self.asked.append(name)
        return self.path if name != "Missing" else None


def test_view_model_final_list_selection_and_images(tmp_path: Path) -> None:
    picture = tmp_path / "card.png"
    Image.new("RGB", (10, 14)).save(picture)
    images = FakeImages(picture)
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), Combos(), images))
    try:
        model.start(lines())
        wait_ready(model)
        text = model.final_list_text()
        assert text.startswith("// Commander\n1 Omnath")
        assert "// Deck\n36 Forest" in text
        model.simulate_only([0, 99])
        assert model.simulated == {0}
        swap = model.swaps[0]
        assert swap.add is not None and swap.cut is not None
        final = model.final_list_text() + "\n"
        assert f"\n1 {swap.add.card.name}\n" in final
        assert f"\n1 {swap.cut.card.name}\n" not in final
        assert f"\n1 {swap.cut.card.name}\n" in text + "\n"

        deadline = time.monotonic() + 5
        while (found := model.card_image("Sol Ring")) is None:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert found == picture
        model.card_image("Sol Ring")
        assert images.asked == ["Sol Ring"]
        while model.card_image("Missing") is None and model.image_pending("Missing"):
            time.sleep(0.01)
        assert model.card_image("Missing") is None
    finally:
        model.close()
