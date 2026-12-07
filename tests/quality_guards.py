"""Quality fingerprints shared by the PDF and on-screen image guards.

Reference values live in ``tests/fixtures/*.json`` and come from the code as
it was when they were recorded. A test compares the current output with
them and fails on any difference, however small.

Regenerate them only for an explicitly approved change of output::

    $env:PD_UPDATE_FINGERPRINTS = "1"
    uv run python tools/headless.py uv run pytest -q tests/test_pdf_quality.py `
        tests/test_image_fingerprints.py tests/test_end_to_end.py
    Remove-Item Env:PD_UPDATE_FINGERPRINTS

then review and commit the JSON diff with the change that explains it. In that
mode the tests rewrite their entries instead of comparing them. The recorded
library versions explain an unexpected failure after a dependency upgrade.
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib
import io
import json
import os
import re
from collections.abc import Iterator, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Protocol, cast

from PIL import Image

FIXTURES = Path(__file__).resolve().parent / "fixtures"
UPDATE_VARIABLE = "PD_UPDATE_FINGERPRINTS"
# Fixed resolution of the page renders: 150 DPI shows every card pixel at the
# 300 DPI of a printed source within two rendered pixels.
RENDER_DPI = 150

Json = dict[str, "JsonValue"]
JsonValue = str | int | float | bool | None | list["JsonValue"] | Json


def updating() -> bool:
    """True when the reference values must be rewritten, not compared."""
    return os.environ.get(UPDATE_VARIABLE) == "1"


def _environment() -> Json:
    return {
        package: version(package) for package in ("pillow", "reportlab", "pypdfium2")
    }


def check_fingerprint(fixture: str, key: str, actual: JsonValue) -> None:
    """Compare ``actual`` with the recorded value, or record it in update mode."""
    path = FIXTURES / fixture
    stored: Json = (
        cast(Json, json.loads(path.read_text(encoding="utf-8")))
        if path.is_file()
        else {}
    )
    entries = cast(Json, stored.setdefault("entries", {}))
    if updating():
        entries[key] = actual
        stored["regenerate"] = (
            f"{UPDATE_VARIABLE}=1 + pytest; see tests/quality_guards.py"
        )
        stored["environment"] = _environment()
        stored["entries"] = dict(sorted(entries.items()))
        FIXTURES.mkdir(exist_ok=True)
        text = json.dumps(stored, indent=1)
        # One line per list of numbers or names keeps the fixture readable.
        text = _SCALAR_LIST.sub(_one_line, text)
        path.write_text(text + "\n", encoding="utf-8")
        return
    assert key in entries, (
        f"Aucune empreinte « {key} » dans {fixture} : "
        f"régénère-la avec {UPDATE_VARIABLE}=1 (voir tests/quality_guards.py)."
    )
    expected = entries[key]
    differences = list(_differences(expected, actual, key))
    assert not differences, (
        "La sortie a changé (enregistré avec "
        f"{stored.get('environment')}, exécuté avec {_environment()}) :\n"
        + "\n".join(differences[:20])
    )


_SCALAR_LIST = re.compile(r"\[\s*([^\[\]{}]*?)\s*\]")


def _one_line(match: re.Match[str]) -> str:
    return "[" + ", ".join(part.strip() for part in match[1].split(",")) + "]"


def _differences(expected: JsonValue, actual: JsonValue, where: str) -> Iterator[str]:
    if isinstance(expected, dict) and isinstance(actual, dict):
        for name in sorted(expected.keys() | actual.keys()):
            yield from _differences(
                expected.get(name), actual.get(name), f"{where}.{name}"
            )
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            yield f"{where}: {len(expected)} éléments attendus, {len(actual)} obtenus"
        for index, (old, new) in enumerate(zip(expected, actual, strict=False)):
            yield from _differences(old, new, f"{where}[{index}]")
    elif expected != actual:
        yield f"{where}: {expected!r} attendu, {actual!r} obtenu"


def image_fingerprint(image: Image.Image) -> Json:
    """Size, mode and SHA-256 of the raw pixels: equal only if every pixel is."""
    return {
        "size": list(image.size),
        "mode": image.mode,
        "sha256": hashlib.sha256(image.tobytes()).hexdigest(),
    }


def png_fingerprint(data: bytes) -> Json:
    """Fingerprint the pixels of an encoded PNG, plus the encoded bytes."""
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        result = image_fingerprint(image)
    result["encoded_sha256"] = hashlib.sha256(data).hexdigest()
    return result


# --- PDF -----------------------------------------------------------------


class _Bitmap(Protocol):
    def to_pil(self) -> Image.Image: ...


class _ImageMetadata(Protocol):
    width: int
    height: int


class _PageImage(Protocol):
    def get_metadata(self) -> _ImageMetadata: ...
    def get_data(self, decode_simple: bool = False) -> ctypes.Array[ctypes.c_ubyte]: ...
    def get_filters(self, skip_simple: bool = False) -> list[str]: ...
    def get_bounds(self) -> tuple[float, float, float, float]: ...
    def get_bitmap(self, render: bool = False) -> _Bitmap: ...


class _Page(Protocol):
    def get_size(self) -> tuple[float, float]: ...
    def get_objects(
        self, filter: Sequence[int] | None = None, max_depth: int = 15
    ) -> Iterator[_PageImage]: ...
    def render(self, scale: float = 1, **options: object) -> _Bitmap: ...
    def close(self) -> None: ...


class _Document(Protocol):
    def __len__(self) -> int: ...
    def __getitem__(self, index: int) -> _Page: ...
    def close(self) -> None: ...


class _Pdfium(Protocol):
    def PdfDocument(self, input: str | bytes) -> _Document: ...  # noqa: N802


class _PdfiumRaw(Protocol):
    FPDF_PAGEOBJ_IMAGE: int


# pypdfium2 ships no type information: these protocols type the few calls used.
pdfium = cast(_Pdfium, importlib.import_module("pypdfium2"))
_raw = cast(_PdfiumRaw, importlib.import_module("pypdfium2.raw"))

_OBJECT = re.compile(rb"(\d+) 0 obj\s*<<(.*?)>>\s*stream\r?\n", re.S)
_NAME = rb"/%s\s*(?:\[\s*)?/(\w+)"


def _image_xobjects(data: bytes) -> dict[int, Json]:
    """Image streams of a ReportLab file by object number (no object streams)."""
    images: dict[int, Json] = {}
    for match in _OBJECT.finditer(data):
        header = match.group(2)
        if b"/Subtype /Image" not in header:
            continue
        length = re.search(rb"/Length (\d+)", header)
        assert length is not None
        start = match.end()
        stream = data[start : start + int(length.group(1))]
        entry: Json = {"sha256": hashlib.sha256(stream).hexdigest()}
        for key in ("Filter", "ColorSpace"):
            found = re.search(_NAME % key.encode(), header)
            entry[key] = found.group(1).decode() if found else None
        bits = re.search(rb"/BitsPerComponent (\d+)", header)
        entry["BitsPerComponent"] = int(bits.group(1)) if bits else None
        decode = re.search(rb"/Decode \[([^\]]*)\]", header)
        values: list[JsonValue] = (
            list(decode.group(1).decode().split()) if decode else []
        )
        entry["Decode"] = values if decode else None
        smask = re.search(rb"/SMask (\d+) 0 R", header)
        entry["smask_object"] = int(smask.group(1)) if smask else None
        images[int(match.group(1))] = entry
    for entry in images.values():
        reference = entry.pop("smask_object")
        entry["SMask"] = (
            None if reference is None else images[cast(int, reference)]["sha256"]
        )
    return images


def _rounded(values: Sequence[float]) -> list[JsonValue]:
    return [round(value, 3) for value in values]


def pdf_fingerprint(path: Path, dpi: int = RENDER_DPI) -> Json:
    """Structure, image streams and page renders of a PDF, without its paths.

    Whole-file hashes are not usable: ReportLab names each image after its
    source path, which is a temporary folder here.
    """
    data = path.read_bytes()
    streams = {
        cast(str, entry["sha256"]): entry for entry in _image_xobjects(data).values()
    }
    document = pdfium.PdfDocument(str(path))
    pages: list[JsonValue] = []
    try:
        for index in range(len(document)):
            page = document[index]
            try:
                images: list[JsonValue] = []
                for image in page.get_objects(filter=(_raw.FPDF_PAGEOBJ_IMAGE,)):
                    raw = bytes(image.get_data(decode_simple=False))
                    metadata = image.get_metadata()
                    images.append(
                        {
                            "stream_sha256": hashlib.sha256(raw).hexdigest(),
                            "pixels": [metadata.width, metadata.height],
                            "filters": list(image.get_filters()),
                            "bounds": _rounded(image.get_bounds()),
                        }
                    )
                render = page.render(scale=dpi / 72).to_pil()
                pages.append(
                    {
                        "size": _rounded(page.get_size()),
                        "images": images,
                        "render": image_fingerprint(render),
                    }
                )
            finally:
                page.close()
    finally:
        document.close()
    used = sorted(
        {
            cast(str, cast(Json, image)["stream_sha256"])
            for page in pages
            for image in cast(list[JsonValue], cast(Json, page)["images"])
        }
    )
    return {
        "render_dpi": dpi,
        "page_count": len(pages),
        "pages": pages,
        "image_streams": [streams[digest] for digest in used],
    }


def placed_images(path: Path) -> list[list[Image.Image]]:
    """Decoded pixels of every image drawn on each page, in drawing order."""
    document = pdfium.PdfDocument(str(path))
    try:
        result: list[list[Image.Image]] = []
        for index in range(len(document)):
            page = document[index]
            try:
                result.append(
                    [
                        image.get_bitmap(render=False).to_pil()
                        for image in page.get_objects(filter=(_raw.FPDF_PAGEOBJ_IMAGE,))
                    ]
                )
            finally:
                page.close()
        return result
    finally:
        document.close()
