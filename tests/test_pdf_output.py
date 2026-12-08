from __future__ import annotations

import json
import runpy
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NotRequired, TypedDict, cast
from unittest.mock import patch

import pytest
from PIL import Image

import gatherer
import gui


class PdfRow(TypedDict):
    input_name: str
    image_files: list[str]
    quantity: int
    copy_image_files: NotRequired[list[list[str]]]


def _fixture_pdf_inputs(tmp_path: Path) -> tuple[Path, list[PdfRow]]:
    """Créer une image valide temporaire sans aucun téléchargement externe."""
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    Image.new("RGB", (300, 420), "white").save(image_dir / "card.png")
    rows: list[PdfRow] = [
        {"input_name": "Test Card", "image_files": ["card.png"], "quantity": 1}
    ]
    return image_dir, rows


PdfProgress = Callable[[int, int], None]
Card = dict[str, object]
PdfBuilder = Callable[
    [list[PdfRow], Path, Path, PdfProgress | None], tuple[Path | None, str]
]
pdf_builder = cast(PdfBuilder, gatherer.__dict__["build_pdf"])


def _build_pdf(
    image_dir: Path,
    rows: list[PdfRow],
    output: Path,
    progress_callback: PdfProgress | None = None,
) -> tuple[Path | None, str]:
    return pdf_builder(rows, image_dir, output, progress_callback)


def test_build_pdf_uses_requested_name_when_available(tmp_path: Path) -> None:
    """Une destination accessible conserve son nom standard et produit un PDF."""
    image_dir, rows = _fixture_pdf_inputs(tmp_path)
    output = tmp_path / "deck-a4.pdf"

    pdf_path, message = _build_pdf(image_dir, rows, output)

    assert pdf_path == output
    assert output.is_file()
    assert "deck-a4.pdf" in message
    assert not list(tmp_path.glob("*.tmp"))


def test_build_pdf_increments_only_filename_when_destination_is_locked(
    tmp_path: Path,
) -> None:
    """Une destination verrouillée prend le prochain suffixe sans écraser les autres."""
    image_dir, rows = _fixture_pdf_inputs(tmp_path)
    output = tmp_path / "deck-a4.pdf"
    occupied = tmp_path / "deck-a4-1.pdf"
    occupied.write_text("keep", encoding="utf-8")
    original_replace = Path.replace

    def replace_with_locked_default(source: Path, target: str | Path) -> Path:
        target_path = Path(target)
        if target_path == output:
            raise PermissionError("simulated locked PDF")
        return original_replace(source, target)

    with patch.object(Path, "replace", replace_with_locked_default):
        pdf_path, message = _build_pdf(image_dir, rows, output)

    expected = tmp_path / "deck-a4-2.pdf"
    assert pdf_path == expected
    assert expected.is_file()
    assert "deck-a4-2.pdf" in message
    assert occupied.read_text(encoding="utf-8") == "keep"
    assert not output.exists()
    assert not list(tmp_path.glob(".deck-a4-*.tmp"))


def test_gui_reads_actual_pdf_path_from_generator_log(tmp_path: Path) -> None:
    """Le bouton d’ouverture peut suivre le nom final signalé par le générateur."""
    actual_path = tmp_path / "deck-a4-3.pdf"

    assert gui.pdf_path_from_log(f"[PDF_PATH] {actual_path}") == actual_path
    assert gui.pdf_path_from_log("[PDF_PATH] ") is None
    assert gui.pdf_path_from_log("ordinary generator output") is None


def test_pdf_layout_uses_three_by_three_cards_and_reports_each_page(  # noqa: C901
    tmp_path: Path,
) -> None:
    """Dix faces produisent deux pages A4 avec neuf cartes par page."""
    image_dir, _ = _fixture_pdf_inputs(tmp_path)
    output = tmp_path / "ten-cards.pdf"
    canvases: list[object] = []
    progress: list[tuple[int, int]] = []

    class RecordingCanvas:
        """Enregistrer les commandes de mise en page sans dépendre d’un lecteur PDF."""

        def __init__(
            self, filename: str, pagesize: tuple[float, float], pageCompression: int,
            pdfVersion: tuple[int, int],
        ) -> None:
            self.filename = Path(filename)
            self.pagesize = pagesize
            self.draw_calls: list[tuple[float, float, float, float]] = []
            self.cut_marks: list[list[tuple[float, float, float, float]]] = [[]]
            self.page_count = 0
            self.viewer_preferences: dict[str, str] = {}
            canvases.append(self)

        def setTitle(self, _title: str) -> None:
            pass

        def setViewerPreference(self, key: str, value: str) -> None:
            self.viewer_preferences[key] = value

        def drawImage(
            self,
            _image: object,
            x: float,
            y: float,
            width: float,
            height: float,
            **_kwargs: object,
        ) -> None:
            self.draw_calls.append((x, y, width, height))

        def setStrokeGray(self, _gray: float) -> None:
            pass

        def setLineWidth(self, _width: float) -> None:
            pass

        def line(self, x1: float, y1: float, x2: float, y2: float) -> None:
            self.cut_marks[-1].append((x1, y1, x2, y2))

        def showPage(self) -> None:
            self.page_count += 1
            self.cut_marks.append([])

        def save(self) -> None:
            self.filename.write_bytes(b"%PDF-1.4 /MediaBox [0 0 595.2756 841.8898]")

    with patch.object(gatherer.canvas, "Canvas", RecordingCanvas):
        pdf_path, message = _build_pdf(
            image_dir,
            [
                {
                    "input_name": "Test Card",
                    "image_files": ["card.png"],
                    "quantity": 10,
                }
            ],
            output,
            progress_callback=lambda page, total: progress.append((page, total)),
        )

    recorder = cast(RecordingCanvas, canvases[0])
    assert pdf_path == output
    assert recorder.pagesize == (595.2755905511812, 841.8897637795277)
    assert len(recorder.draw_calls) == 10
    assert recorder.draw_calls[0][2:] == (gatherer.CARD_W, gatherer.CARD_H)
    assert (
        abs(
            recorder.draw_calls[1][0]
            - recorder.draw_calls[0][0]
            - gatherer.CARD_W
            - gatherer.CARD_GAP
        )
        < 0.001
    )
    # Chaque colonne dispose de repères verticaux aux deux bouts de sa grille.
    for marks, cards in zip(
        recorder.cut_marks[:2], [recorder.draw_calls[:9], recorder.draw_calls[9:]],
        strict=True,
    ):
        bottom = min(y for _, y, _, _ in cards)
        top = max(y + height for _, y, _, height in cards)
        columns = len({x for x, _, _, _ in cards})
        assert sum(x1 == x2 and y2 < bottom for x1, _, x2, y2 in marks) == 2 * columns
        assert sum(x1 == x2 and y1 > top for x1, y1, x2, _ in marks) == 2 * columns
    assert recorder.viewer_preferences == {"PrintScaling": "None"}
    assert recorder.page_count == 2
    assert progress == [(1, 2), (2, 2)]
    assert b"/MediaBox [0 0 595.2756 841.8898]" in output.read_bytes()
    assert "10 faces" in message


def test_pdf_is_not_created_when_a_requested_image_is_missing(tmp_path: Path) -> None:
    """Une image absente bloque le PDF entier afin d’éviter une carte oubliée."""
    output = tmp_path / "missing.pdf"
    pdf_path, message = _build_pdf(
        tmp_path,
        [{"input_name": "Missing Card", "image_files": [], "quantity": 1}],
        output,
    )

    assert pdf_path is None
    assert not output.exists()
    assert "Missing Card" in message


# Keep the fixture and assertion in one end-to-end PDF scenario.
def test_pdf_uses_the_selected_image_for_each_physical_copy(tmp_path: Path) -> None:  # noqa: C901
    """Les impressions par copie sont rendues dans le même ordre que le GUI."""
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    for filename, color in (("edition-a.png", "red"), ("edition-b.png", "blue")):
        Image.new("RGB", (300, 420), color).save(image_dir / filename)
    output = tmp_path / "copies.pdf"
    drawn_sources: list[str] = []

    class RecordingCanvas:
        def __init__(
            self,
            filename: str,
            pagesize: tuple[float, float],
            pageCompression: int,
            pdfVersion: tuple[int, int],
        ) -> None:
            self.filename = Path(filename)

        def setTitle(self, _title: str) -> None:
            pass

        def setViewerPreference(self, _key: str, _value: str) -> None:
            pass

        def drawImage(self, image: object, *_args: object, **_kwargs: object) -> None:
            drawn_sources.append(Path(str(image)).name)

        def setStrokeGray(self, _gray: float) -> None:
            pass

        def setLineWidth(self, _width: float) -> None:
            pass

        def line(self, *_args: float) -> None:
            pass

        def showPage(self) -> None:
            pass

        def save(self) -> None:
            self.filename.write_bytes(b"%PDF-1.4")

    row: PdfRow = {
        "input_name": "Test Card",
        "image_files": ["edition-a.png"],
        "quantity": 3,
        "copy_image_files": [["edition-a.png"], ["edition-b.png"], ["edition-a.png"]],
    }
    with patch.object(gatherer.canvas, "Canvas", RecordingCanvas):
        pdf_path, _message = _build_pdf(image_dir, [row], output)

    assert pdf_path == output
    assert drawn_sources == ["edition-a.png", "edition-b.png", "edition-a.png"]


def test_pdf_rejects_a_missing_per_copy_image_without_dropping_that_copy(
    tmp_path: Path,
) -> None:
    """Une copie sans image bloque le PDF au lieu de la supprimer."""
    image_dir, _ = _fixture_pdf_inputs(tmp_path)
    output = tmp_path / "copies-missing.pdf"
    row: PdfRow = {
        "input_name": "Token",
        "image_files": ["card.png"],
        "quantity": 2,
        "copy_image_files": [["card.png"], []],
    }

    pdf_path, message = _build_pdf(image_dir, [row], output)

    assert pdf_path is None
    assert not output.exists()
    assert "Token" in message


@pytest.mark.parametrize("from_gui", [False, True])
def test_generator_resolves_per_copy_printings_and_token_quantity_offline(
    tmp_path: Path, from_gui: bool,
) -> None:
    """Le PDF utilise le même token que la préparation et conserve l’ancien format."""
    prepared = tmp_path / "prepared.json"
    rows: list[Card] = [{"input_name": "Test Card", "quantity": 3, "line": 1}]
    token_ref: Card = {
        "name": "Treasure", "oracle_id": "token-oracle",
        "id": "token-fr", "scryfall_id": "token-en",
    }
    prepared.write_text(
        json.dumps({"rows": rows, "tokens": [token_ref]} if from_gui else rows),
        encoding="utf-8",
    )
    selections = tmp_path / "selections.json"
    selections.write_text(
        json.dumps({
            "cards": {"0": "main-fr"},
            "card_copies": {"0": ["main-fr", "main-en", "main-fr"]},
            "tokens": {"token-oracle": "token-fr"},
            "token_copies": {"token-oracle": ["token-fr", "token-en"]},
            "token_quantities": {"token-oracle": 2},
        }),
        encoding="utf-8",
    )
    main_printings: list[Card] = [
        {
            "id": "main-fr", "oracle_id": "main-oracle",
            "name": "Test Card", "lang": "fr",
        },
        {
            "id": "main-en", "oracle_id": "main-oracle",
            "name": "Test Card", "lang": "en",
        },
    ]
    token_gatherer: Card = {
        "id": "token-fr", "oracle_id": "token-oracle", "name": "Treasure", "lang": "fr",
        "image_uris": {"png": "https://images.example/token-fr.png"},
    }
    token_scryfall: Card = {
        "id": "token-en", "oracle_id": "token-oracle", "name": "Treasure", "lang": "en",
        "image_uris": {"png": "https://images.example/token-en.png"},
    }

    class FakeSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

    class FakeCatalog:
        def __init__(self, cache: Path, _logger: object) -> None:
            self.cache = cache

        def prefetch_printings(
            self, _names: list[str], _progress: object
        ) -> tuple[dict[str, list[Card]], dict[str, str]]:
            return {"test card": main_printings}, {}

        def printings_for_oracle(self, oracle_id: str) -> list[Card]:
            return [token_gatherer] if oracle_id == "token-oracle" else []

    def fake_download(
        card: Card, image_dir: Path, *_args: object, **_kwargs: object
    ) -> tuple[list[str], str]:
        filename = f"{card['id']}.png"
        Image.new("RGB", (300, 420), "white").save(image_dir / filename)
        return [filename], ""

    def fake_scryfall_lookup(card_id: str, *_args: object) -> Card | None:
        return token_scryfall if card_id == "token-en" else None

    argv = [
        "gatherer.py", "--out", str(tmp_path / "out"),
        "--cache-dir", str(tmp_path / "cache"),
        "--prepared-deck", str(prepared), "--selections", str(selections),
        "--include-tokens", "--no-pdf",
    ]
    with (
        patch.object(sys, "argv", argv),
        patch.object(gatherer.requests, "Session", FakeSession),
        patch.object(gatherer, "GathererCatalog", FakeCatalog),
        patch.object(
            gatherer, "related_token_refs", return_value={"token": token_ref}
        ) as relations,
        patch.object(gatherer, "scryfall_card_by_id", side_effect=fake_scryfall_lookup),
        patch.object(gatherer, "download_card", side_effect=fake_download),
    ):
        assert gatherer.main() == 0

    assert relations.call_count == (0 if from_gui else 1)
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    card_row, token_row = report
    assert card_row["copy_image_files"] == [
        ["main-fr.png"], ["main-en.png"], ["main-fr.png"]
    ]
    assert token_row["quantity"] == 2
    assert token_row["copy_image_files"] == [["token-fr.png"], ["token-en.png"]]
    summary = json.loads(
        (tmp_path / "out" / "summary.json").read_text(encoding="utf-8")
    )
    assert summary["total_copies"] == 5
    assert summary["tokens_included"] == 2



def test_cli_failed_pdf_keeps_existing_file_and_returns_failure(tmp_path: Path) -> None:
    """Le lanceur transmet le code d’échec même si un ancien PDF existe."""
    out = tmp_path / "out"
    out.mkdir()
    old_pdf = out / "deck-a4.pdf"
    old_pdf.write_bytes(b"%PDF-1.4 previous successful export")
    deck = tmp_path / "deck.txt"
    deck.write_text("1 Absent Card", encoding="utf-8")
    argv = [
        "prototype.py", str(deck), "--out", str(out),
        "--cache-dir", str(tmp_path / "cache"),
    ]

    with (
        patch.object(sys, "argv", argv),
        patch.object(gatherer, "GathererCatalog") as catalog,
        patch.object(gatherer, "scryfall_printings_for_name", return_value=[]),
        pytest.raises(SystemExit) as result,
    ):
        catalog.return_value.prefetch_printings.return_value = ({}, {})
        catalog.return_value.printings_for_name.return_value = []
        catalog.return_value.cache = tmp_path / "cache"
        runpy.run_path(str(Path(__file__).resolve().parents[1] / "prototype.py"),
                       run_name="__main__")

    assert result.value.code == 1
    assert old_pdf.read_bytes() == b"%PDF-1.4 previous successful export"
    assert (out / "report.json").is_file()



@pytest.mark.parametrize("calibration", [False, True])
def test_pdf_defaults_to_actual_size_with_optional_calibration(
    tmp_path: Path, calibration: bool,
) -> None:
    image_dir, rows = _fixture_pdf_inputs(tmp_path)
    output = tmp_path / "print.pdf"
    build = cast(Callable[..., tuple[Path | None, str]], pdf_builder)
    canvas_class = gatherer.canvas.Canvas
    args_seen: list[tuple[float, float, float, float]] = []

    class CalibrationCanvas(canvas_class):
        def line(self, x1: float, y1: float, x2: float, y2: float) -> None:
            args_seen.append((x1, y1, x2, y2))
            super().line(x1, y1, x2, y2)

    with patch.object(gatherer.canvas, "Canvas", CalibrationCanvas):
        result, _message = build(rows, image_dir, output, calibration=calibration)

    assert result == output
    assert b"/PrintScaling /None" in output.read_bytes()
    found = any(y1 == y2 and abs((x2 - x1) * 25.4 / 72 - 50) < 0.001
                for x1, y1, x2, y2 in args_seen)
    assert found is calibration


def test_unreadable_image_fails_without_leftover_file_or_worker(tmp_path: Path) -> None:
    """Une image illisible arrête l’export sans laisser de fichier ni de thread."""
    import threading

    image_dir, rows = _fixture_pdf_inputs(tmp_path)
    (image_dir / "broken.png").write_bytes(b"not an image")
    rows.append({"input_name": "Broken", "image_files": ["broken.png"], "quantity": 1})
    output = tmp_path / "out" / "deck.pdf"
    output.parent.mkdir()

    with pytest.raises(OSError):
        _build_pdf(image_dir, rows, output)

    assert list(output.parent.iterdir()) == []
    assert not [t for t in threading.enumerate() if t.name.startswith("pdf-image")]
