"""Vérifier l'alignement physique et le contenu du PDF recto verso."""

from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
import requests
from PIL import Image, ImageDraw

import gatherer
from tests.quality_guards import Json, pdf_fingerprint, pdfium

build_pdf = cast(Callable[..., tuple[Path | None, str]], gatherer.__dict__["build_pdf"])


@pytest.mark.parametrize("count", [1, 9, 10])
def test_duplex_mirrors_occupied_slots_and_preserves_images(
    tmp_path: Path, count: int
) -> None:
    images = tmp_path / "images"
    images.mkdir()
    colors = (("front.png", "red"), ("other.png", "green"), ("back.png", "blue"))
    for name, color in colors:
        image = Image.new("RGB", (300, 420), color)
        ImageDraw.Draw(image).rectangle((0, 0, 50, 50), fill="white")
        image.save(images / name)
    copies = [["front.png"] for _ in range(count)]
    copies[0] = ["front.png", "other.png"]
    if count > 1:
        copies[1] = ["other.png"]
    rows = [
        {
            "input_name": "Carte",
            "quantity": count,
            "image_files": copies[0],
            "copy_image_files": copies,
        }
    ]
    output = tmp_path / "deck.pdf"
    progress: list[tuple[int, int]] = []

    def report(page: int, total: int) -> None:
        progress.append((page, total))

    path, _ = build_pdf(
        rows,
        images,
        output,
        duplex=True,
        card_back=images / "back.png",
        progress_callback=report,
    )
    assert path == output
    doc = pdfium.PdfDocument(str(output))
    pages = (count + 8) // 9 * 2
    assert len(doc) == pages
    assert progress == [(i, pages) for i in range(1, pages + 1)]
    grid_width = 3 * gatherer.CARD_W + 2 * gatherer.CARD_GAP
    grid_height = 3 * gatherer.CARD_H + 2 * gatherer.CARD_GAP
    x0 = (gatherer.A4[0] - grid_width) / 2
    y0 = (gatherer.A4[1] - grid_height) / 2

    def pixel(page_number: int, column: int, row: int) -> tuple[int, ...]:
        page = doc[page_number].render(scale=1).to_pil().convert("RGB")
        x = round(
            x0 + column * (gatherer.CARD_W + gatherer.CARD_GAP) + gatherer.CARD_W / 2
        )
        y = round(
            y0 + row * (gatherer.CARD_H + gatherer.CARD_GAP) + gatherer.CARD_H / 2
        )
        return cast(tuple[int, ...], page.getpixel((x, y)))

    assert pixel(0, 0, 0) == (255, 0, 0)
    assert pixel(1, 2, 0) == (0, 128, 0)
    # Le repère blanc en haut à gauche prouve que l'image n'est pas inversée.
    reverse = doc[1].render(scale=1).to_pil().convert("RGB")
    x = round(x0 + 2 * (gatherer.CARD_W + gatherer.CARD_GAP) + 10)
    y = round(y0 + 10)
    assert reverse.getpixel((x, y)) == (255, 255, 255)
    if count > 1:
        assert pixel(0, 1, 0) == (0, 128, 0)
        assert pixel(1, 1, 0) == (0, 0, 255)
    if count == 1:
        assert pixel(1, 0, 0) == (255, 255, 255)
    if count == 10:
        assert pixel(2, 0, 0) == (255, 0, 0)
        assert pixel(3, 2, 0) == (0, 0, 255)
        assert pixel(3, 0, 0) == (255, 255, 255)
    doc.close()


def test_missing_back_does_not_replace_existing_pdf(tmp_path: Path) -> None:
    output = tmp_path / "existing.pdf"
    output.write_bytes(b"existing")
    rows = [{"input_name": "Carte", "quantity": 1, "image_files": ["front.png"]}]
    path, message = build_pdf(rows, tmp_path, output, duplex=True)
    assert path is None
    assert "dos Magic" in message
    assert output.read_bytes() == b"existing"


def test_local_custom_image_exports_without_network(tmp_path: Path) -> None:
    source = tmp_path / "image.png"
    Image.new("RGB", (750, 1050), "red").save(source)
    card = {"image_uris": {"png": source.as_uri()}}
    session = requests.Session()
    download = cast(
        Callable[..., tuple[list[str], str]], gatherer.__dict__["download_card"]
    )
    files, error = download(card, tmp_path / "images", session)
    assert not error and len(files) == 1
    assert (tmp_path / "images" / files[0]).read_bytes() == source.read_bytes()
    source.unlink()
    files, error = download(card, tmp_path / "images", session)
    assert not files and "indisponible" in error


@pytest.mark.parametrize("duplex", [False, True])
def test_custom_images_print_at_official_card_dimensions(
    tmp_path: Path, duplex: bool
) -> None:
    # Deliberately non-card-shaped source images still occupy the official bounds.
    Image.new("RGB", (1085, 268), "red").save(tmp_path / "front.png")
    Image.new("RGB", (500, 700), "blue").save(tmp_path / "back.png")
    rows = [
        {"input_name": "Personnalisée", "quantity": 1, "image_files": ["front.png"]}
    ]
    output, _ = build_pdf(
        rows,
        tmp_path,
        tmp_path / "deck.pdf",
        duplex=duplex,
        card_back=tmp_path / "back.png",
    )
    assert output is not None
    fingerprint = pdf_fingerprint(output)
    pages = cast(list[Json], fingerprint["pages"])
    assert len(pages) == (2 if duplex else 1)
    for page in pages:
        for image in cast(list[Json], page["images"]):
            left, bottom, right, top = cast(list[float], image["bounds"])
            assert (right - left) * 25.4 / 72 == pytest.approx(63.5, abs=0.001)
            assert (top - bottom) * 25.4 / 72 == pytest.approx(88.9, abs=0.001)
