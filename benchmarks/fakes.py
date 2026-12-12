"""A deterministic, offline card world for the benchmark scenarios.

The same inputs give the same deck, printings and image bytes on every run:

- :class:`CardWorld` describes synthetic cards: names, types, printings in
  French and English, Gatherer-like and Scryfall-like image addresses.
- :class:`FakeCatalog` and the Scryfall doubles replace the metadata lookups
  of ``generator`` (Gatherer pages and the Scryfall API), returning that
  world instantly: offline scenarios measure the application's own work.
- :func:`offline` also replaces ``requests.Session.send``: image addresses
  (``*.bench.invalid``, never resolvable) get synthetic Pillow images, with
  the real download, cache, thumbnail and DPI code paths of the application.
  Any other request answers 404 and is counted as unexpected.
"""

from __future__ import annotations

import copy
import io
import random
import threading
import time
from collections.abc import Callable, Generator, Iterable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from unittest.mock import patch
from urllib.parse import urlparse

import requests
from PIL import Image, ImageFilter
from requests.structures import CaseInsensitiveDict

Printing = dict[str, object]

GATHERER_HOST = "gatherer-static.bench.invalid"
# Contains "scryfall.io" so the application treats it as a Scryfall image.
SCRYFALL_HOST = "cards.scryfall.io.bench.invalid"
IMAGE_HOSTS = frozenset({GATHERER_HOST, SCRYFALL_HOST})

# Print sizes: 745 x 1040 is a Scryfall PNG (about 298 DPI); 488 x 680 is
# under 200 DPI and starts the application's low-resolution follow-ups.
SIZES: dict[str, tuple[int, int]] = {
    "hi": (745, 1040),
    "mid": (672, 936),
    "low": (488, 680),
    "large": (672, 936),
    "normal": (488, 680),
    "small": (146, 204),
}
VARIANTS = 3
TYPE_LINES = (
    ("Creature — Bench", "Créature — banc"),
    ("Instant", "Éphémère"),
    ("Sorcery", "Rituel"),
    ("Artifact", "Artefact"),
    ("Enchantment", "Enchantement"),
    ("Planeswalker — Bench", "Planeswalker — banc"),
    ("Land", "Terrain"),
    ("Creature — Bench", "Créature — banc"),
)


def size_class(index: int) -> str:
    """Resolution class of a card: 70 % high, 20 % medium, 10 % low."""
    remainder = index % 10
    if remainder == 7:
        return "low"
    if remainder in {1, 5}:
        return "mid"
    return "hi"


@dataclass(frozen=True, slots=True)
class CardWorld:
    """Synthetic cards ``Bench Card 000`` … with several printings each."""

    seed: str = "phyrexian-bench"
    count: int = 400
    printings_override: dict[int, int] = field(default_factory=lambda: {})
    # Journal lines the metadata services write per card, as the real
    # Gatherer and Scryfall requests do (0: only the image downloads log).
    api_log_lines: int = 0

    @staticmethod
    def name(index: int) -> str:
        return f"Bench Card {index:03d}"

    @staticmethod
    def index_of(name: str) -> int | None:
        prefix = "bench card "
        lowered = name.strip().lower()
        if lowered.startswith(prefix) and lowered[len(prefix) :].isdigit():
            return int(lowered[len(prefix) :])
        return None

    def printing_count(self, index: int) -> int:
        return self.printings_override.get(index, 3 + (index * 7) % 10)

    def decklist(self, count: int, *, start: int = 0) -> str:
        """One copy of ``count`` distinct cards, a few with two or three copies."""
        lines: list[str] = []
        for index in range(start, start + count):
            quantity = 2 if index % 13 == 4 else 1
            lines.append(f"{quantity} {self.name(index)}")
        return "\n".join(lines)

    def printing(self, index: int, number: int) -> Printing:
        name = self.name(index)
        english, french = TYPE_LINES[index % len(TYPE_LINES)]
        lang = "fr" if number % 3 != 2 else "en"
        scryfall = number % 2 == 1
        card_id = f"bench-{index:03d}-{number:03d}"
        two_faces = index % 10 == 3
        quality = size_class(index + number) if number else size_class(index)
        printing: Printing = {
            "id": card_id,
            "name": name,
            "oracleName": name,
            "printed_name": f"Carte de banc {index:03d}" if lang == "fr" else name,
            "oracle_id": f"bench-oracle-{index:03d}",
            "lang": lang,
            "set": f"b{number % 40:02d}",
            "set_name": f"Bench Set {number % 40:02d}",
            "collector_number": str(index + 1),
            "released_at": f"{2000 + number % 25}-{1 + number % 12:02d}-01",
            "type_line": french if lang == "fr" else english,
            "image_status": "highres_scan" if scryfall else "gatherer",
        }
        if scryfall:
            printing["scryfall_uri"] = f"https://scryfall.bench.invalid/card/{card_id}"
        faces = [
            self._image_uris(card_id, face, quality, scryfall)
            for face in range(2 if two_faces else 1)
        ]
        if two_faces:
            printing["card_faces"] = [
                {"name": f"{name} face {face + 1}", "image_uris": uris}
                for face, uris in enumerate(faces)
            ]
        else:
            printing["image_uris"] = faces[0]
        return printing

    @staticmethod
    def _image_uris(
        card_id: str, face: int, quality: str, scryfall: bool
    ) -> dict[str, str]:
        if not scryfall:
            uri = f"https://{GATHERER_HOST}/{quality}/{card_id}-{face}.png"
            return {"png": uri, "large": uri, "normal": uri}
        base = f"https://{SCRYFALL_HOST}"
        return {
            "png": f"{base}/png/{quality}/{card_id}-{face}.png",
            "large": f"{base}/large/{card_id}-{face}.jpg",
            "normal": f"{base}/normal/{card_id}-{face}.jpg",
            "small": f"{base}/small/{card_id}-{face}.jpg",
        }

    def printings(self, index: int) -> list[Printing]:
        return [
            self.printing(index, number) for number in range(self.printing_count(index))
        ]

    def gatherer_printings(
        self, name: str, language: str | None = None
    ) -> list[Printing]:
        index = self.index_of(name)
        if index is None:
            return []
        return [
            card
            for card in self.printings(index)
            if card.get("image_status") == "gatherer"
            and (language is None or card.get("lang") == language)
        ]

    def scryfall_printings(self, name: str, language: str) -> list[Printing]:
        index = self.index_of(name)
        if index is None:
            return []
        return [
            card
            for card in self.printings(index)
            if card.get("image_status") != "gatherer" and card.get("lang") == language
        ]

    def by_id(self, card_id: str) -> Printing | None:
        parts = card_id.split("-")
        if len(parts) != 3 or parts[0] != "bench":
            return None
        try:
            index, number = int(parts[1]), int(parts[2])
        except ValueError:
            return None
        return (
            self.printing(index, number)
            if number < self.printing_count(index)
            else None
        )


class ImageFactory:
    """Card-like image bytes: seeded noise, so files and decoding are realistic."""

    def __init__(self, seed: str = "phyrexian-bench") -> None:
        self.seed = seed
        self._cache: dict[tuple[str, int, str], bytes] = {}
        self._lock = threading.Lock()

    def image(self, quality: str, variant: int, fmt: str) -> bytes:
        key = (quality, variant % VARIANTS, fmt)
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached
        width, height = SIZES[quality]
        noise = random.Random(f"{self.seed}:{quality}:{key[1]}").randbytes(
            width * height * 3
        )
        # Blurred noise: a 745 x 1040 PNG weighs about 1.4 MB, like a real scan.
        base = Image.frombytes("RGB", (width, height), noise).filter(
            ImageFilter.BoxBlur(2)
        )
        buffer = io.BytesIO()
        if fmt == "JPEG":
            base.save(buffer, format="JPEG", quality=85)
        else:
            base.save(buffer, format="PNG")
        data = buffer.getvalue()
        with self._lock:
            self._cache[key] = data
        return data

    def for_url(self, url: str) -> tuple[bytes, str]:
        path = urlparse(url).path
        parts = [part for part in path.split("/") if part]
        variant = sum(path.encode()) % VARIANTS
        if parts and parts[0] in {"small", "normal", "large"}:
            return self.image(parts[0], variant, "JPEG"), "image/jpeg"
        quality = next((part for part in parts if part in {"hi", "mid", "low"}), "hi")
        return self.image(quality, variant, "PNG"), "image/png"

    def prewarm(self) -> None:
        for quality in SIZES:
            for variant in range(VARIANTS):
                fmt = "JPEG" if quality in {"small", "normal", "large"} else "PNG"
                self.image(quality, variant, fmt)


@dataclass(slots=True)
class NetworkLog:
    """Requests served by the fake transport since the last reset."""

    images: int = 0
    image_bytes: int = 0
    unexpected: list[str] = field(default_factory=lambda: list[str]())
    lock: threading.Lock = field(default_factory=threading.Lock)

    def reset(self) -> None:
        with self.lock:
            self.images = 0
            self.image_bytes = 0
            self.unexpected.clear()


class FakeCatalog:
    """Stands for ``generator.GathererCatalog``: same methods, no network."""

    def __init__(self, world: CardWorld, cache: Path, logger: object = None) -> None:
        self.world = world
        self.cache = cache / "gatherer"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.logger = logger
        self.session = requests.Session()

    def _request_session(self) -> requests.Session:
        return self.session

    def reserve_request_slot(self) -> float:
        return time.monotonic()

    def iter_printings(
        self, names: list[str], *, cancel: threading.Event | None = None
    ) -> Generator[tuple[str, list[Printing], None]]:
        seen: set[str] = set()
        for name in names:
            key = name.strip().lower()
            if key in seen:
                continue
            seen.add(key)
            if cancel is not None and cancel.is_set():
                return
            self._log_requests(name)
            yield name, self.world.gatherer_printings(name), None

    def prefetch_printings(
        self,
        names: Iterable[str],
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> tuple[dict[str, list[Printing]], dict[str, requests.RequestException]]:
        listed = list(names)
        for name in listed:
            self._log_requests(name)
        results = {
            name.strip().lower(): self.world.gatherer_printings(name) for name in listed
        }
        if progress_callback is not None:
            for done, name in enumerate(listed, 1):
                progress_callback(done, len(listed), name)
        return results, {}

    def _log_requests(self, name: str) -> None:
        write = getattr(self.logger, "write", None)
        if not callable(write):
            return
        for number in range(self.world.api_log_lines):
            write(
                f"[API] Gatherer GET gatherer.bench.invalid/search « {name} » "
                f"page {number + 1} -> 200 OK (cache MISS)"
            )

    def printings_for_name(self, name: str) -> list[Printing]:
        return self.world.gatherer_printings(name)

    def printings_for_language(self, name: str, language: str) -> list[Printing]:
        return self.world.gatherer_printings(name, language)

    def printings_for_oracle(self, oracle_id: str) -> list[Printing]:
        suffix = oracle_id.rsplit("-", 1)[-1]
        if not suffix.isdigit():
            return []
        return self.world.gatherer_printings(self.world.name(int(suffix)))

    def print_by_id(self, card_id: str) -> Printing | None:
        return self.world.by_id(card_id)

    def related_token_refs(
        self, card: Printing, candidates: Iterable[Printing] = ()
    ) -> dict[str, Printing]:
        del card, candidates
        return {}


def _image_response(
    request: requests.PreparedRequest, status: int, body: bytes, content_type: str
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.reason = "OK" if status == 200 else "Not Found"
    response.url = request.url or ""
    response.request = request
    response.headers = CaseInsensitiveDict(
        {"Content-Type": content_type, "Content-Length": str(len(body))}
    )
    response.raw = io.BytesIO(body)
    return response


@dataclass(slots=True)
class Offline:
    world: CardWorld
    images: ImageFactory
    network: NetworkLog
    latency_s: float = 0.0
    catalogs: list[FakeCatalog] = field(default_factory=lambda: list[FakeCatalog]())

    def catalog(self, cache: Path, logger: object = None) -> FakeCatalog:
        catalog = FakeCatalog(self.world, cache, logger)
        self.catalogs.append(catalog)
        return catalog

    def send(
        self,
        session: requests.Session,
        request: requests.PreparedRequest,
        **_options: object,
    ) -> requests.Response:
        del session
        url = request.url or ""
        if self.latency_s:
            time.sleep(self.latency_s)
        if urlparse(url).hostname in IMAGE_HOSTS:
            body, content_type = self.images.for_url(url)
            with self.network.lock:
                self.network.images += 1
                self.network.image_bytes += len(body)
            return _image_response(request, 200, body, content_type)
        with self.network.lock:
            self.network.unexpected.append(url)
        return _image_response(request, 404, b"", "text/plain")

    def scryfall_printings_for_name(
        self,
        name: str,
        language: str,
        cache_dir: Path,
        session: requests.Session,
        logger: object = None,
        oracle_id: str | None = None,
        *,
        tokens_only: bool = False,
    ) -> list[Printing]:
        del cache_dir, session, logger, oracle_id
        return [] if tokens_only else self.world.scryfall_printings(name, language)

    def scryfall_card_by_id(
        self,
        card_id: str,
        cache_dir: Path,
        session: requests.Session,
        logger: object = None,
    ) -> Printing | None:
        del cache_dir, session, logger
        found = self.world.by_id(card_id)
        return copy.deepcopy(found) if found is not None else None


def _no_prefetch(*_arguments: object, **_options: object) -> None:
    return None


def _no_alternate_name(*_arguments: object, **_options: object) -> None:
    return None


def _no_moxfield(*_arguments: object, **_options: object) -> list[Printing]:
    raise requests.ConnectionError(
        "Moxfield n’est pas joignable dans un scénario hors ligne."
    )


@contextmanager
def offline(
    generator: ModuleType,
    world: CardWorld | None = None,
    *,
    latency_ms: float = 0.0,
) -> Generator[Offline]:
    """Replace the network of this process by the deterministic world."""
    images = ImageFactory()
    images.prewarm()
    state = Offline(world or CardWorld(), images, NetworkLog(), latency_ms / 1000)

    def send(
        session: requests.Session, request: requests.PreparedRequest, **options: object
    ) -> requests.Response:
        return state.send(session, request, **options)

    with ExitStack() as stack:
        stack.enter_context(patch.object(requests.Session, "send", send))
        stack.enter_context(patch.object(generator, "GathererCatalog", state.catalog))
        stack.enter_context(
            patch.object(
                generator,
                "scryfall_printings_for_name",
                state.scryfall_printings_for_name,
            )
        )
        stack.enter_context(
            patch.object(generator, "scryfall_card_by_id", state.scryfall_card_by_id)
        )
        stack.enter_context(
            patch.object(generator, "prefetch_scryfall_printings", _no_prefetch)
        )
        stack.enter_context(
            patch.object(generator, "scryfall_alternate_name", _no_alternate_name)
        )
        stack.enter_context(patch.object(generator, "parse_deck_url", _no_moxfield))
        yield state
