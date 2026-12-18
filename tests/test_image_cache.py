from __future__ import annotations

from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path
from typing import TypedDict, cast
from unittest.mock import patch

import requests
from PIL import Image

import gatherer
from tests.support import dynamic_attribute


def _png_bytes(size: tuple[int, int] = (300, 420)) -> bytes:
    """Créer un PNG déterministe pour tester les téléchargements sans réseau."""
    data = BytesIO()
    image = Image.new("RGB", size, "navy")
    image.putpixel((0, 0), (1, 2, 3))
    image.save(data, format="PNG")
    return data.getvalue()


class FakeImageResponse:
    """Réponse HTTP binaire qui expose exactement les opérations du téléchargeur."""

    def __init__(
        self,
        body: bytes,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.body = body
        self.status_code = status_code
        self.headers = headers or {}
        self.content = body
        self.closed = False

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            response = cast(requests.Response, self)
            raise requests.HTTPError(f"HTTP {self.status_code}", response=response)

    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        for offset in range(0, len(self.body), chunk_size):
            yield self.body[offset : offset + chunk_size]

    def close(self) -> None:
        self.closed = True


class CardFace(TypedDict):
    image_uris: dict[str, str]


class MultifaceCard(TypedDict):
    card_faces: list[CardFace]


image_candidates = cast(
    Callable[[object], Iterator[dict[str, str]]],
    dynamic_attribute(gatherer, "image_candidates"),
)
image_downloader = cast(
    Callable[..., str | None], dynamic_attribute(gatherer, "download_image")
)
normalise_gatherer_card = cast(
    Callable[[dict[str, object]], dict[str, object]],
    dynamic_attribute(gatherer, "_normalise_card"),
)
download_card_with_selection = cast(
    Callable[..., tuple[list[str], str]],
    dynamic_attribute(gatherer, "download_card"),
)


def test_image_candidates_support_normal_and_multiface_cards() -> None:
    """Le choix d’image expose l’URI commune ou chaque face d’une carte double."""
    normal = {"image_uris": {"png": "https://images.example/front.png"}}
    double_faced = {
        "card_faces": [
            {"image_uris": {"png": "https://images.example/front.png"}},
            {"image_uris": {"png": "https://images.example/back.png"}},
        ]
    }

    assert list(image_candidates(normal)) == [normal["image_uris"]]
    assert list(image_candidates(double_faced)) == [
        double_faced["card_faces"][0]["image_uris"],
        double_faced["card_faces"][1]["image_uris"],
    ]


def _gatherer_composite_card() -> dict[str, object]:
    """Use Gatherer's generic front/composite data shape without a live request."""
    return {
        "resourceId": "front-id",
        "instanceName": "Front Name",
        "oracleName": "Front Name",
        "languageCode": "en",
        "imageUrls": {"default": "https://images.example/front.png"},
        "compositeCard": {
            "compositeType": "Doublefaced",
            "resourceId": "back-id",
            "instanceName": "Back Name",
            "oracleName": "Back Name",
            "imageUrls": {"default": "https://images.example/back.png"},
        },
    }


def test_single_surface_composites_in_picker_and_pdf(tmp_path: Path) -> None:
    """An old save can contain a synthetic reverse and a stale back-only choice."""
    import gui

    preview = cast(
        Callable[[object], tuple[str, ...]], dynamic_attribute(gui, "card_face_uris")
    )
    indexes = cast(
        Callable[[object, str], tuple[int, ...]],
        dynamic_attribute(gui, "print_face_indexes"),
    )
    for kind in ("Split", "Adventure", "Flip", "Aftermath", "Room"):
        raw = _gatherer_composite_card()
        cast(dict[str, object], raw["compositeCard"])["compositeType"] = kind
        card = normalise_gatherer_card(raw)
        assert "card_faces" not in card
        card["card_faces"] = normalise_gatherer_card(_gatherer_composite_card())[
            "card_faces"
        ]
        assert len(preview(card)) == 1
        assert indexes(card, "face2") == (0,)
        assert [uris["png"] for uris in image_candidates(card)] == [
            "https://images.example/front.png"
        ]
        assert "card_faces" not in normalise_gatherer_card(card)

    with patch.object(gatherer, "download_image", return_value=None) as download:
        paths, error = download_card_with_selection(
            card, tmp_path, requests.Session(), None, None, "face2"
        )
    assert not error and len(paths) == 1
    assert download.call_count == 1
    assert download.call_args.args[0] == "https://images.example/front.png"


def test_split_layout_keeps_the_shared_scryfall_original() -> None:
    """A pair of rules panels must not displace a shared high-resolution image."""
    front = {"png": "https://images.example/original.png"}
    card = {
        "layout": "split",
        "image_uris": front,
        "card_faces": [{"name": "Left"}, {"name": "Right"}],
    }
    assert list(image_candidates(card)) == [front]


def test_gatherer_composite_is_normalized_to_two_generic_image_faces() -> None:
    """Les deux images de compositeCard sont exposées comme card_faces."""
    normalized = normalise_gatherer_card(_gatherer_composite_card())

    assert [face["png"] for face in image_candidates(normalized)] == [
        "https://images.example/front.png",
        "https://images.example/back.png",
    ]
    faces = cast(list[dict[str, object]], normalized["card_faces"])
    assert [face["name"] for face in faces] == ["Front Name", "Back Name"]


def test_gatherer_composite_downloads_both_faces_or_the_selected_face(
    tmp_path: Path,
) -> None:
    """Les impressions Gatherer composites suivent les modes face du PDF."""
    normalized = normalise_gatherer_card(_gatherer_composite_card())
    requested: list[str] = []

    def fake_download(
        uri: str,
        destination: Path,
        _session: requests.Session,
        _logger: gatherer.ApiLogger | None = None,
    ) -> None:
        requested.append(uri)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(_png_bytes())
        return None

    with patch.object(gatherer, "download_image", fake_download):
        all_faces, all_error = download_card_with_selection(
            normalized, tmp_path / "all", requests.Session(), None, None, "both"
        )
        all_requested = list(requested)
        requested.clear()
        back_face, back_error = download_card_with_selection(
            normalized, tmp_path / "back", requests.Session(), None, None, "face2"
        )

    assert not all_error
    assert len(all_faces) == 2
    assert all_requested == [
        "https://images.example/front.png",
        "https://images.example/back.png",
    ]
    assert requested == ["https://images.example/back.png"]
    assert not back_error
    assert len(back_face) == 1


def test_image_dpi_uses_card_print_dimensions(tmp_path: Path) -> None:
    """La mesure DPI compare les deux axes aux dimensions physiques de la carte."""
    high_resolution = tmp_path / "high.png"
    low_resolution = tmp_path / "low.png"
    Image.new("RGB", (744, 1039), "white").save(high_resolution)
    Image.new("RGB", (265, 370), "white").save(low_resolution)

    assert 296 <= gatherer.image_dpi(high_resolution) <= 298
    assert 105 <= gatherer.image_dpi(low_resolution) <= 107


def test_valid_cached_image_skips_http(tmp_path: Path) -> None:
    """Un fichier cache déjà lisible est conservé sans appel au serveur."""
    destination = tmp_path / "cached.png"
    destination.write_bytes(_png_bytes())
    session = requests.Session()

    with patch.object(
        session, "get", side_effect=AssertionError("unexpected HTTP request")
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    with Image.open(destination) as image:
        assert image.size == (300, 420)


def test_corrupt_cached_image_is_replaced_by_valid_download(tmp_path: Path) -> None:
    """Un cache PNG corrompu est supprimé et retéléchargé avant d’être accepté."""
    destination = tmp_path / "cached.png"
    destination.write_bytes(b"not a png")
    session = requests.Session()
    response = FakeImageResponse(_png_bytes())

    with patch.object(session, "get", return_value=response):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    with Image.open(destination) as image:
        assert image.size == (300, 420)
    assert response.closed


def test_download_resumes_partial_file_with_http_range(tmp_path: Path) -> None:
    """Un morceau interrompu est repris à son offset puis validé comme PNG complet."""
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    image_bytes = _png_bytes()
    offset = len(image_bytes) // 2
    partial.write_bytes(image_bytes[:offset])
    response = FakeImageResponse(
        image_bytes[offset:],
        status_code=206,
        headers={"Content-Range": f"bytes {offset}-{len(image_bytes) - 1}/*"},
    )
    session = requests.Session()

    with patch.object(session, "get", return_value=response) as http_get:
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    assert destination.read_bytes() == image_bytes
    assert http_get.call_args.kwargs["headers"] == {"Range": f"bytes={offset}-"}
    assert not partial.exists()


def test_download_restarts_if_server_ignores_range_header(tmp_path: Path) -> None:
    """Une réponse 200 à une demande Range remplace le fragment au lieu de l’ajouter."""
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    partial.write_bytes(b"old incomplete bytes")
    image_bytes = _png_bytes()
    response = FakeImageResponse(image_bytes, status_code=200)
    session = requests.Session()

    with patch.object(session, "get", return_value=response):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    assert destination.read_bytes() == image_bytes
    assert not partial.exists()


def test_transient_server_error_is_retried(tmp_path: Path) -> None:
    """Une erreur 503 temporaire est retentée et le téléchargement finit par réussir."""
    destination = tmp_path / "card.png"
    session = requests.Session()
    responses = [
        FakeImageResponse(b"busy", status_code=503, headers={"Retry-After": "0"}),
        FakeImageResponse(_png_bytes()),
    ]
    with (
        patch.object(session, "get", side_effect=responses) as http_get,
        patch.object(gatherer.time, "sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    assert http_get.call_count == 2
    assert destination.is_file()


download_card = cast(
    Callable[[MultifaceCard, Path, requests.Session], tuple[list[str], str]],
    dynamic_attribute(gatherer, "download_card"),
)


def test_image_candidates_are_downloaded_once_per_face(tmp_path: Path) -> None:
    """Les cartes multifaces produisent un fichier sélectionnable pour chaque face."""
    card: MultifaceCard = {
        "card_faces": [
            {"image_uris": {"png": "https://images.example/front.png"}},
            {"image_uris": {"png": "https://images.example/back.png"}},
        ]
    }
    image_dir = tmp_path / "images"
    writes: list[str] = []

    def fake_download(
        uri: str,
        destination: Path,
        session: requests.Session,
        logger: gatherer.ApiLogger | None = None,
    ) -> None:
        writes.append(uri)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(_png_bytes())
        return None

    with patch.object(gatherer, "download_image", fake_download):
        filenames, error = download_card(card, image_dir, requests.Session())

    assert error == ""
    assert len(filenames) == 2
    assert writes == [
        "https://images.example/front.png",
        "https://images.example/back.png",
    ]
    assert all((image_dir / filename).is_file() for filename in filenames)


def test_download_returns_error_after_all_transient_retries(tmp_path: Path) -> None:
    """Cinq réponses temporaires en erreur produisent une erreur claire sans image."""
    destination = tmp_path / "card.png"
    session = requests.Session()
    responses = [
        FakeImageResponse(b"busy", status_code=503, headers={"Retry-After": "0"})
        for _ in range(5)
    ]
    with (
        patch.object(session, "get", side_effect=responses) as http_get,
        patch.object(gatherer.time, "sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error
    assert http_get.call_count == 5
    assert not destination.exists()


def test_download_card_does_not_return_a_partial_multiface_card(tmp_path: Path) -> None:
    """Si une face échoue, aucune liste partielle de fichiers n’est remise au PDF."""
    card: MultifaceCard = {
        "card_faces": [
            {"image_uris": {"png": "https://images.example/front.png"}},
            {"image_uris": {"png": "https://images.example/back.png"}},
        ]
    }
    image_dir = tmp_path / "images"
    calls = 0

    def fail_front_only(
        uri: str,
        destination: Path,
        session: requests.Session,
        logger: gatherer.ApiLogger | None = None,
    ) -> str | None:
        nonlocal calls
        calls += 1
        if uri.endswith("front.png"):
            return "simulated transfer failure"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(_png_bytes())
        return None

    with patch.object(gatherer, "download_image", fail_front_only):
        filenames, error = download_card(card, image_dir, requests.Session())

    assert calls == 2
    assert filenames == []
    assert "simulated transfer failure" in error


def test_complete_partial_image_is_promoted_without_http(tmp_path: Path) -> None:
    """Une interruption après la réception complète ne relance pas le téléchargement."""
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    body = _png_bytes()
    partial.write_bytes(body)
    session = requests.Session()

    with patch.object(session, "get", side_effect=AssertionError) as http_get:
        error = image_downloader(
            "https://images.example/card.png",
            destination,
            session,
        )
    assert error is None

    http_get.assert_not_called()
    assert destination.read_bytes() == body
    assert not partial.exists()


def test_unsatisfiable_range_restarts_incomplete_download(tmp_path: Path) -> None:
    """Un 416 invalide le fragment et la tentative suivante repart de zéro."""
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    stale = b"old incomplete bytes"
    partial.write_bytes(stale)
    body = _png_bytes()
    rejected = FakeImageResponse(b"", status_code=416)
    completed = FakeImageResponse(body)
    session = requests.Session()

    with patch.object(session, "get", side_effect=[rejected, completed]) as http_get:
        error = image_downloader(
            "https://images.example/card.png",
            destination,
            session,
        )
    assert error is None

    assert [call.kwargs["headers"] for call in http_get.call_args_list] == [
        {"Range": f"bytes={len(stale)}-"},
        {},
    ]
    assert rejected.closed and completed.closed
    assert destination.read_bytes() == body
    assert not partial.exists()


def test_a_range_from_another_offset_is_never_spliced(tmp_path: Path) -> None:
    """Un 206 qui ne commence pas à l’offset demandé repart de zéro."""
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    image_bytes = _png_bytes()
    offset = len(image_bytes) // 2
    partial.write_bytes(b"x" * offset)
    wrong = FakeImageResponse(
        image_bytes[1:], status_code=206, headers={"Content-Range": "bytes 1-9/*"}
    )
    whole = FakeImageResponse(image_bytes)
    session = requests.Session()

    with (
        patch.object(session, "get", side_effect=[wrong, whole]) as http_get,
        patch("gatherer.time.sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    assert destination.read_bytes() == image_bytes
    assert http_get.call_args.kwargs["headers"] == {}


def test_a_corrupt_png_part_is_dropped_and_downloaded_again(tmp_path: Path) -> None:
    """Un PNG au CRC invalide (SyntaxError chez Pillow) ne bloque pas l’image."""
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    image_bytes = _png_bytes()
    corrupt = bytearray(image_bytes)
    idat = corrupt.index(b"IDAT")
    corrupt[idat + 6] ^= 0xFF
    partial.write_bytes(bytes(corrupt))
    session = requests.Session()
    responses = [
        FakeImageResponse(b"", status_code=416),
        FakeImageResponse(image_bytes),
    ]

    with (
        patch.object(session, "get", side_effect=responses),
        patch("gatherer.time.sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )

    assert error is None
    assert destination.read_bytes() == image_bytes
    assert not partial.exists()


def test_an_unusable_complete_body_is_not_kept_as_a_partial(tmp_path: Path) -> None:
    destination = tmp_path / "card.png"
    session = requests.Session()
    with (
        patch.object(
            session,
            "get",
            side_effect=[
                FakeImageResponse(b"<html>erreur</html>"),
                FakeImageResponse(_png_bytes()),
            ],
        ) as http_get,
        patch("gatherer.time.sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )
    assert error is None
    assert http_get.call_args_list[1].kwargs["headers"] == {}


def test_a_partial_response_without_content_range_restarts_cleanly(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "card.png"
    partial = destination.with_suffix(".png.part")
    image_bytes = _png_bytes()
    partial.write_bytes(image_bytes[:100])
    session = requests.Session()
    with (
        patch.object(
            session,
            "get",
            side_effect=[
                FakeImageResponse(image_bytes[100:], status_code=206),
                FakeImageResponse(image_bytes),
            ],
        ),
        patch("gatherer.time.sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )
    assert error is None
    assert destination.read_bytes() == image_bytes


def test_uniform_cached_card_is_replaced_with_real_art(tmp_path: Path) -> None:
    """Une image unie ne doit pas survivre dans le cache d’une carte distante."""
    destination = tmp_path / "card.png"
    Image.new("RGB", (400, 560), "blue").save(destination)
    session = requests.Session()
    with patch.object(
        session, "get", return_value=FakeImageResponse(_png_bytes())
    ) as http:
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )
    assert error is None
    assert http.call_count == 1
    assert destination.read_bytes() == _png_bytes()


def test_uniform_remote_body_is_never_cached(tmp_path: Path) -> None:
    """Une réponse valide mais unie ne doit pas être imprimée après cinq essais."""
    data = BytesIO()
    Image.new("RGB", (400, 560), "blue").save(data, format="PNG")
    destination = tmp_path / "card.png"
    session = requests.Session()
    with (
        patch.object(
            session, "get", return_value=FakeImageResponse(data.getvalue())
        ),
        patch.object(gatherer.time, "sleep"),
    ):
        error = image_downloader(
            "https://images.example/card.png", destination, session
        )
    assert error and "unie" in error
    assert not destination.exists()
    assert not destination.with_suffix(".png.part").exists()


def test_uniform_preview_is_not_reused_for_pdf(tmp_path: Path) -> None:
    """La génération ne reprend jamais un aperçu distant uni même s’il est lisible."""
    uri = "https://images.example/card.png"
    cache = tmp_path / "cache"
    preview = gatherer.preview_image_path(cache / "previews", uri)
    preview.parent.mkdir(parents=True)
    Image.new("RGB", (400, 560), "blue").save(preview, format="PNG")
    destination = tmp_path / "images" / "card.png"
    reuse = cast(Callable[..., bool], dynamic_attribute(gatherer, "_reuse_preview"))
    assert not reuse(uri, destination, cache, None)
    assert not destination.exists()


def test_uniform_custom_image_remains_allowed(tmp_path: Path) -> None:
    """Une image personnalisée est respectée, même si elle est entièrement unie."""
    source = tmp_path / "custom.png"
    Image.new("RGB", (400, 560), "blue").save(source)
    destination = tmp_path / "copy.png"
    assert image_downloader(source.as_uri(), destination, requests.Session()) is None
    assert destination.read_bytes() == source.read_bytes()
