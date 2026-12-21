"""On-screen image guards: every resize the GUI shows must keep its exact pixels.

Each case feeds fixed synthetic sources to one display path and compares the
size, mode and SHA-256 of the resulting pixels with ``fixtures/
image_fingerprints.json`` (regeneration: see ``tests/quality_guards.py``).
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from PIL import Image, ImageTk

import gatherer
import gui
from tests.quality_guards import Json, JsonValue, check_fingerprint, image_fingerprint
from tests.support import dynamic_attribute
from tests.synthetic_cards import FULL_SIZE, SourceKind, save_card
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]

FIXTURE = "image_fingerprints.json"
SOURCES: dict[str, tuple[SourceKind, tuple[int, int]]] = {
    "png": ("png", FULL_SIZE),
    "png_alpha": ("png_alpha", FULL_SIZE),
    "png_palette": ("png_palette", FULL_SIZE),
    "png_gray": ("png_gray", FULL_SIZE),
    "jpeg": ("jpeg", FULL_SIZE),
    "webp": ("webp", FULL_SIZE),
    "low_res": ("png", (372, 520)),
}
# Grid tile, list hover (3 × zoom), a small gallery cell, a large dialog pane.
BOUNDS = ((220, 308), (312, 438), (146, 204), (1200, 900))
ThumbnailFaces = Callable[[dict[str, object], int], tuple[tuple[str, str], ...]]
thumbnail_faces = cast(ThumbnailFaces, dynamic_attribute(gui, "thumbnail_faces"))
CopyThumbnail = Callable[
    [tuple[tuple[Path, int, int], ...], tuple[int, int], bool], bytes
]


@pytest.fixture(scope="module")
def sources(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("sources")
    return {
        name: folder / save_card(folder, f"{name}.img", seed, kind, size)
        for seed, (name, (kind, size)) in enumerate(SOURCES.items(), 20)
    }


def png_pixels(data: bytes) -> Json:
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        return image_fingerprint(image)


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_preview_thumbnails_and_list_reduction(
    sources: dict[str, Path], name: str
) -> None:
    """Grid tile (one face and paired face) and the reduced list thumbnail."""
    dpi, standard, paired = gui.render_preview_thumbnails(sources[name], True)
    single_dpi, single, unpaired = gui.render_preview_thumbnails(sources[name], False)

    assert (single_dpi, single, unpaired) == (dpi, standard, None)
    assert paired is not None
    with gui.compact_preview_thumbnail(standard) as compact:
        compact_print = image_fingerprint(compact)
    check_fingerprint(
        FIXTURE,
        f"preview_thumbnails/{name}",
        {
            "dpi": round(dpi, 6),
            "standard": png_pixels(standard),
            "paired": png_pixels(paired),
            "compact": compact_print,
        },
    )


def _popup_cases(sources: dict[str, Path]) -> Iterator[tuple[str, tuple[Path, ...]]]:
    yield "single", (sources["png"],)
    yield "single_alpha", (sources["png_alpha"],)
    yield "single_low_res", (sources["low_res"],)
    # Faces of different resolutions are resized to a common height or width.
    yield "two_faces", (sources["jpeg"], sources["low_res"])
    yield "two_faces_palette", (sources["png_palette"], sources["png_gray"])


@pytest.mark.parametrize("stacked", [False, True], ids=["side_by_side", "stacked"])
@pytest.mark.parametrize("upscale", [True, False], ids=["upscale", "no_upscale"])
def test_render_popup_image(
    sources: dict[str, Path], stacked: bool, upscale: bool
) -> None:
    """Hover zoom, edition hover (upscale) and gallery or dialog (no upscale)."""
    result: Json = {}
    for case, paths in _popup_cases(sources):
        for bounds in BOUNDS:
            with gui.render_popup_image(
                paths, bounds, stacked=stacked, upscale=upscale
            ) as image:
                result[f"{case}@{bounds[0]}x{bounds[1]}"] = image_fingerprint(image)
    single = gui.render_popup_image(sources["webp"], (312, 438), upscale=upscale)
    result["path_argument"] = image_fingerprint(single)
    check_fingerprint(
        FIXTURE, f"popup/{'stacked' if stacked else 'side'}/upscale={upscale}", result
    )


@pytest.mark.parametrize("stacked", [False, True], ids=["side_by_side", "stacked"])
def test_edition_window_copy_thumbnails(
    sources: dict[str, Path], stacked: bool
) -> None:
    """The dialog's large image, directly and through its per-copy cache."""
    cached = cast(CopyThumbnail, dynamic_attribute(gui, "_cached_copy_thumbnail"))
    result: Json = {}
    for case, paths in _popup_cases(sources):
        for bounds in BOUNDS:
            direct = gui.render_copy_popup_thumbnail(paths, bounds, stacked)
            files = tuple(
                (path, stat.st_mtime_ns, stat.st_size)
                for path in paths
                for stat in (path.stat(),)
            )
            assert cached(files, bounds, stacked) == direct
            result[f"{case}@{bounds[0]}x{bounds[1]}"] = png_pixels(direct)
    check_fingerprint(FIXTURE, f"copy_popup/{'stacked' if stacked else 'side'}", result)


def test_gallery_thumbnail_path(tmp_path: Path, sources: dict[str, Path]) -> None:
    """Edition list cells: face URIs, then the never-enlarged side-by-side image."""
    cards: dict[str, dict[str, object]] = {
        "single": {
            "id": "a",
            "image_uris": {
                "png": "https://cards.scryfall.io/png/a.png",
                "normal": "https://cards.scryfall.io/normal/a.jpg",
                "small": "https://cards.scryfall.io/small/a.jpg",
            },
        },
        "gatherer": {
            "id": "b",
            "image_uris": {"png": "https://gatherer.invalid/b.png"},
        },
        "double": {
            "id": "c",
            "card_faces": [
                {
                    "image_uris": {
                        "png": "https://cards.scryfall.io/png/c1.png",
                        "small": "https://cards.scryfall.io/small/c1.jpg",
                    }
                },
                {"image_uris": {"png": "https://cards.scryfall.io/png/c2.png"}},
            ],
        },
    }
    files = iter((sources["png"], sources["jpeg"], sources["low_res"], sources["webp"]))
    result: Json = {}
    for case, card in cards.items():
        for bounds in ((146, 204), (230, 322)):
            faces = thumbnail_faces(card, bounds[0])
            paths: list[Path] = []
            for preview, _reduced in faces:
                path = gatherer.preview_image_path(tmp_path, preview)
                if not path.exists():
                    path.write_bytes(next(files).read_bytes())
                paths.append(path)
            with gui.render_popup_image(tuple(paths), bounds, upscale=False) as image:
                result[f"{case}@{bounds[0]}"] = {
                    "faces": [list(face) for face in faces],
                    "image": image_fingerprint(image),
                }
    check_fingerprint(FIXTURE, "gallery_thumbnails", result)


def test_bundled_placeholder_and_mana_icons() -> None:
    """The 404 card (tile and list sizes) and the mana symbols of the list view."""
    missing = gui.missing_card_image()
    icons = gui.list_mana_icons()
    check_fingerprint(
        FIXTURE,
        "bundled_assets",
        {
            "missing_card": image_fingerprint(missing),
            "missing_card_list": image_fingerprint(
                missing.reduce(gui.LIST_THUMBNAIL_DIVISOR)
            ),
            "mana_icons": {
                name: image_fingerprint(icon) for name, icon in icons.items()
            },
        },
    )


def test_preview_rgb_modes(sources: dict[str, Path]) -> None:
    result: Json = {}
    for name, path in sorted(sources.items()):
        with Image.open(path) as source, gui.preview_rgb(source) as rgb:
            result[name] = image_fingerprint(rgb)
    check_fingerprint(FIXTURE, "preview_rgb", result)


def test_theme_images_drawn_by_the_application() -> None:
    """Check boxes, radios, scroll thumbs, action icons and type badges per theme."""
    drawn: list[JsonValue] = []
    real_photo = ImageTk.PhotoImage

    def recording_photo(
        image: Image.Image | None = None,
        size: tuple[int, int] | None = None,
        **options: object,
    ) -> ImageTk.PhotoImage:
        if isinstance(image, Image.Image):
            drawn.append(image_fingerprint(image))
        return real_photo(image, size, **options)

    result: Json = {}
    # Keep the reference at 96 DPI even on a scaled Windows desktop.
    with (
        patch("tkinter.Tk.winfo_fpixels", return_value=24.0),
        patch.object(ImageTk, "PhotoImage", recording_photo),
        _hidden_app() as app,
    ):
        result["startup"] = drawn.copy()
        for step, toggle in (
            ("light", "_toggle_theme"),
            ("light_classic", "_toggle_palette"),
            ("dark_classic", "_toggle_theme"),
        ):
            drawn.clear()
            cast(Callable[[], None], dynamic_attribute(app, toggle))()
            result[step] = drawn.copy()
    check_fingerprint(FIXTURE, "theme_images", result)
