"""Card pictures for the hover preview of the « Analyser » tab.

A card name is looked up among its English and French printings on Scryfall.
The first printing with a high-resolution scan wins (the ``large`` image is
672 × 936 px, about 270 DPI), then the first French one, then the first one.
Every face of a double-faced card is shown side by side.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast
from urllib.parse import urlencode

import requests
from PIL import Image, ImageOps

from .json_http import USER_AGENT, CachedJsonClient, SourceUnavailable

SEARCH_URL = "https://api.scryfall.com/cards/search"
PREVIEW_HEIGHT = 480
"""Height in pixels of the preview picture."""
FACE_GAP = 12
SIZES = ("large", "png", "normal")


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, dict) else {}


def _items(value: object) -> list[Mapping[str, object]]:
    raw = cast(list[object], value) if isinstance(value, list) else []
    return [_mapping(item) for item in raw]


def _image(uris: Mapping[str, object]) -> str | None:
    for size in SIZES:
        url = uris.get(size)
        if isinstance(url, str) and url:
            return url
    return None


def image_urls(card: Mapping[str, object]) -> tuple[str, ...]:
    """The picture of each printed face (one for a single-faced card)."""
    own = _image(_mapping(card.get("image_uris")))
    if own is not None:
        return (own,)
    faces = (
        _image(_mapping(face.get("image_uris")))
        for face in _items(card.get("card_faces"))
    )
    return tuple(url for url in faces if url is not None)


def pick_printing(
    cards: Sequence[Mapping[str, object]],
) -> Mapping[str, object] | None:
    """The first high-resolution printing, French first among equals."""
    usable = [card for card in cards if image_urls(card)]
    if not usable:
        return None
    return min(
        usable,
        key=lambda card: (
            card.get("highres_image") is not True,
            card.get("lang") != "fr",
        ),
    )


def search_url(name: str) -> str:
    query = f'!"{name}" (lang:fr or lang:en)'
    return (
        SEARCH_URL
        + "?"
        + urlencode(
            {
                "q": query,
                "unique": "prints",
                "include_multilingual": "true",
                "include_extras": "true",
            }
        )
    )


def compose(pictures: Sequence[bytes], height: int = PREVIEW_HEIGHT) -> bytes:
    """The faces side by side at ``height`` pixels, as PNG."""
    faces: list[Image.Image] = []
    for data in pictures:
        with Image.open(io.BytesIO(data)) as source:
            face = source.convert("RGB")
        faces.append(
            ImageOps.contain(
                face, (face.width * height, height), Image.Resampling.LANCZOS
            )
        )
    total = sum(face.width for face in faces) + FACE_GAP * (len(faces) - 1)
    canvas = Image.new("RGB", (total, height), "white")
    offset = 0
    for face in faces:
        canvas.paste(face, (offset, 0))
        offset += face.width + FACE_GAP
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


class ScryfallCardImages:
    """Find, download and cache the preview picture of a card."""

    def __init__(
        self,
        client: CachedJsonClient,
        session: requests.Session,
        cache_dir: Path,
        *,
        timeout: float = 20.0,
    ) -> None:
        self.client = client
        self.session = session
        self.cache_dir = cache_dir
        self.timeout = timeout

    def _printings(self, name: str) -> list[Mapping[str, object]]:
        url = search_url(name)
        return _items(_mapping(self.client.request("GET", url, key=url)).get("data"))

    def _download(self, url: str) -> bytes:
        try:
            response = self.session.get(
                url, headers={"User-Agent": USER_AGENT}, timeout=self.timeout
            )
        except requests.RequestException as error:
            raise SourceUnavailable(f"Image injoignable : {error}") from error
        if response.status_code >= 400:
            raise SourceUnavailable(f"Image : réponse {response.status_code}.")
        return response.content

    def preview(self, name: str) -> Path | None:
        """A PNG of the card, or None when Scryfall has no picture of it."""
        digest = hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()
        path = self.cache_dir / f"{digest}.png"
        if path.is_file():
            return path
        cards = self._printings(name)
        if not cards and " // " in name:
            cards = self._printings(name.split(" // ")[0])
        printing = pick_printing(cards)
        if printing is None:
            return None
        data = compose([self._download(url) for url in image_urls(printing)])
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(path)
        return path
