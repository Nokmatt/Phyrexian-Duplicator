"""Print quality guards: the PDF of a fixed synthetic deck must never change.

The generator runs offline on Pillow-made cards (see ``synthetic_cards``) with
the settings of the export process. Each PDF is compared with recorded
fingerprints (structure, image streams byte for byte, page renders pixel for
pixel) and with its own sources (lossless embedding, card geometry).

ReportLab's ``invariant`` setting fixes the creation date and the document
ID, so two exports of the same input are byte-identical. It is documented as
an ``rl_config`` variable (``reportlab/rl_settings.py``: « produces
repeatable, identical PDFs with same timestamp info (for regression
testing) »), which the user guide says can be overridden through ``rl_config``
or ``RL_*`` variables: https://docs.reportlab.com/reportlab/userguide/ch1_intro/
and, for its meaning, https://docs.reportlab.com/rml/userguide/Chapter_2_Pages_and_page_structures/
(both read on 2026-12-07).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import pytest
from PIL import Image
from reportlab import rl_config

import gatherer
from tests.quality_guards import (
    Json,
    check_fingerprint,
    pdf_fingerprint,
    placed_images,
)
from tests.synthetic_cards import PdfRow, deck_rows, mixed_rows

PdfBuilder = Callable[..., tuple[Path | None, str]]
build_pdf = cast(PdfBuilder, gatherer.__dict__["build_pdf"])
FIXTURE = "pdf_fingerprints.json"
A4_POINTS = [595.276, 841.89]


@pytest.fixture(autouse=True)
def export_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The export process's ReportLab settings, plus a reproducible file."""
    monkeypatch.setattr(rl_config, "useA85", 0)  # as gatherer.run_cli
    monkeypatch.setattr(rl_config, "invariant", 1)
    yield


def build(
    tmp_path: Path,
    rows_for: Callable[[Path], list[PdfRow]],
    *,
    calibration: bool = False,
) -> tuple[Path, list[PdfRow], Path]:
    images = tmp_path / "images"
    images.mkdir(exist_ok=True)
    rows = rows_for(images)
    output = tmp_path / "deck-a4.pdf"
    pdf, message = build_pdf(rows, images, output, calibration=calibration)
    assert pdf == output, message
    return output, rows, images


def drawn_files(rows: list[PdfRow]) -> list[str]:
    """Faces in the order the generator draws them."""
    return [
        name
        for row in rows
        for copy in row.get("copy_image_files", [row["image_files"]] * row["quantity"])
        for name in copy
    ]


SCENARIOS: dict[str, tuple[Callable[[Path], list[PdfRow]], bool]] = {
    "mixed_sources": (mixed_rows, False),
    "mixed_sources_calibration": (mixed_rows, True),
    "deck_100_cards": (deck_rows, False),
}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_pdf_matches_recorded_fingerprint(tmp_path: Path, scenario: str) -> None:
    """Same pages, image streams and rendered pixels as the recorded export."""
    rows_for, calibration = SCENARIOS[scenario]
    pdf, _rows, _images = build(tmp_path, rows_for, calibration=calibration)

    check_fingerprint(FIXTURE, scenario, pdf_fingerprint(pdf))


@pytest.mark.parametrize("scenario", ["mixed_sources", "deck_100_cards"])
def test_pdf_structure_places_nine_full_cards_per_a4_page(
    tmp_path: Path, scenario: str
) -> None:
    rows_for, _ = SCENARIOS[scenario]
    pdf, rows, _images = build(tmp_path, rows_for)
    faces = drawn_files(rows)
    fingerprint = pdf_fingerprint(pdf)
    pages = cast(list[Json], fingerprint["pages"])

    assert fingerprint["page_count"] == (len(faces) + 8) // 9
    for number, page in enumerate(pages):
        assert page["size"] == A4_POINTS
        images = cast(list[Json], page["images"])
        assert len(images) == min(9, len(faces) - 9 * number)
        for image in images:
            left, bottom, right, top = cast(list[float], image["bounds"])
            assert (round(right - left, 2), round(top - bottom, 2)) == (
                gatherer.CARD_W,
                gatherer.CARD_H,
            )


def test_pdf_embeds_every_source_pixel_losslessly(tmp_path: Path) -> None:
    """Flate streams hold the source pixels; JPEG files are copied unchanged."""
    pdf, rows, images = build(tmp_path, mixed_rows)
    faces = drawn_files(rows)
    placed = [image for page in placed_images(pdf) for image in page]
    streams = {
        cast(str, entry["sha256"]): entry
        for entry in cast(list[Json], pdf_fingerprint(pdf)["image_streams"])
    }

    assert len(placed) == len(faces)
    for name, image in zip(faces, placed, strict=True):
        with Image.open(images / name) as source:
            source.load()
            if source.format == "JPEG":
                digest = hashlib.sha256((images / name).read_bytes()).hexdigest()
                assert streams[digest]["Filter"] == "DCTDecode", name
                continue
            if "transparency" in source.info or source.mode in {"RGBA", "LA", "P"}:
                expected = source.convert("RGBA").convert("RGB")
            else:
                expected = source.convert(source.mode if source.mode == "L" else "RGB")
        actual = image.convert(expected.mode)
        assert actual.size == expected.size, name
        assert actual.tobytes() == expected.tobytes(), name


def test_same_input_gives_a_byte_identical_pdf(tmp_path: Path) -> None:
    """With ``invariant`` the date and ID are fixed: the export is reproducible."""
    first, rows, images = build(tmp_path, mixed_rows)
    reference = first.read_bytes()
    again, message = build_pdf(rows, images, first)

    assert again == first, message
    assert first.read_bytes() == reference


def test_parallel_image_preparation_matches_serial_drawimage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Images prepared by worker threads give the bytes of ReportLab alone."""
    parallel, rows, images = build(tmp_path, mixed_rows)
    expected = parallel.read_bytes()

    def leave_to_drawimage(_pdf: object, _image: object) -> None:
        """Skip the registration: ``drawImage`` loads each file itself."""

    monkeypatch.setattr(gatherer, "_register_pdf_image", leave_to_drawimage)
    serial = tmp_path / "serial.pdf"
    result, message = build_pdf(rows, images, serial)

    assert result == serial, message
    assert serial.read_bytes() == expected
