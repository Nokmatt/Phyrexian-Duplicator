"""Deterministic synthetic card images for quality guards, built with Pillow only.

Every image depends only on its seed, size and mode, so two runs (and two
machines with the same locked Pillow) produce the same source bytes. The
gradients catch colour or resampling drift; the checkerboard and thin lines
catch any loss of sharpness; the alpha corners exercise the PDF soft masks.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

from PIL import Image, ImageDraw

SourceKind = Literal["png", "png_alpha", "png_palette", "png_gray", "jpeg", "webp"]

# A Scryfall « png » print is 745 × 1040; the deck uses a lighter source.
FULL_SIZE = (745, 1040)
DECK_SIZE = (248, 346)


def resized(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Bilinear resize (Pillow's stub leaves one ``size`` alternative untyped)."""
    resize = cast(
        Callable[[tuple[int, int], Image.Resampling], Image.Image],
        getattr(image, "resize"),  # noqa: B009 - typed through the cast above
    )
    return resize(size, Image.Resampling.BILINEAR)


def card_image(seed: int, size: tuple[int, int] = FULL_SIZE) -> Image.Image:
    """Opaque RGB card: diagonal gradients, a checkerboard, lines and a label."""
    width, height = size
    ramp = Image.linear_gradient("L")
    red = resized(ramp.rotate(seed * 37 % 360), size)
    green = resized(ramp.transpose(Image.Transpose.ROTATE_90), size)
    blue = resized(Image.radial_gradient("L"), size)
    image = Image.merge("RGB", (red, green, blue))
    draw = ImageDraw.Draw(image)
    tint = ((seed * 53) % 256, (seed * 97) % 256, (seed * 151) % 256)
    border = max(4, width // 30)
    draw.rectangle((0, 0, width - 1, height - 1), outline=tint, width=border)
    cell = max(2, width // 60)
    top = height // 2
    for row in range(8):
        for column in range(width // (2 * cell) - 2):
            if (row + column + seed) % 2 == 0:
                x = border + column * cell
                y = top + row * cell
                draw.rectangle((x, y, x + cell - 1, y + cell - 1), fill=(0, 0, 0))
    for index in range(6):
        x = border + (index + 1) * width // 8
        draw.line((x, border, x + width // 10, height // 3), fill=tint, width=1)
    radius = width // 6
    centre = (width // 2, height * 3 // 4 + (seed % 5) * 4)
    draw.ellipse(
        (
            centre[0] - radius,
            centre[1] - radius,
            centre[0] + radius,
            centre[1] + radius,
        ),
        outline=(255, 255, 255),
        width=3,
    )
    draw.text((border * 2, border * 2), f"CARD {seed:03d}", fill=(255, 255, 255))
    return image


def save_card(
    folder: Path,
    name: str,
    seed: int,
    kind: SourceKind = "png",
    size: tuple[int, int] = FULL_SIZE,
) -> str:
    """Write one source image as the app stores it and return its file name.

    Downloads keep a ``.png`` name whatever their real format; ``.jpg`` keeps
    ReportLab's JPEG pass-through path covered as well.
    """
    image = card_image(seed, size)
    path = folder / name
    if kind == "png":
        image.save(path, "PNG")
    elif kind == "png_alpha":
        alpha = Image.new("L", size, 255)
        corner = max(8, size[0] // 18)
        ImageDraw.Draw(alpha).rounded_rectangle(
            (0, 0, size[0] - 1, size[1] - 1), radius=corner, fill=255, outline=0
        )
        cut = Image.new("L", size, 0)
        ImageDraw.Draw(cut).rounded_rectangle(
            (0, 0, size[0] - 1, size[1] - 1), radius=corner, fill=255
        )
        image.putalpha(cut)
        image.save(path, "PNG")
    elif kind == "png_palette":
        palette = image.quantize(colors=64, method=Image.Quantize.MEDIANCUT)
        palette.save(path, "PNG", transparency=0)
    elif kind == "png_gray":
        image.convert("L").save(path, "PNG")
    elif kind == "jpeg":
        image.save(path, "JPEG", quality=88, subsampling=0)
    else:
        image.save(path, "WEBP", lossless=True)
    return name


class PdfRow(TypedDict):
    """One row of the generator report, as ``build_pdf`` reads it."""

    input_name: str
    image_files: list[str]
    quantity: int
    copy_image_files: NotRequired[list[list[str]]]


def mixed_rows(folder: Path) -> list[PdfRow]:
    """Every source format, a double-faced card, tokens and per-copy printings."""
    png = save_card(folder, "plain.png", 1)
    alpha = save_card(folder, "alpha.png", 2, "png_alpha")
    palette = save_card(folder, "palette.png", 3, "png_palette")
    gray = save_card(folder, "gray.png", 4, "png_gray")
    jpeg_named_png = save_card(folder, "jpeg-content.png", 5, "jpeg")
    jpeg = save_card(folder, "true-jpeg.jpg", 6, "jpeg")
    webp = save_card(folder, "lossless.webp", 7, "webp")
    front = save_card(folder, "dfc-front.png", 8)
    back = save_card(folder, "dfc-back.png", 9, "jpeg")
    token = save_card(folder, "token.png", 10, "png_alpha", (488, 680))
    other_token = save_card(folder, "token-alt.png", 11)
    return [
        {"input_name": "Plain", "image_files": [png], "quantity": 2},
        {"input_name": "Alpha", "image_files": [alpha], "quantity": 1},
        {"input_name": "Palette", "image_files": [palette], "quantity": 1},
        {"input_name": "Gray", "image_files": [gray], "quantity": 1},
        {"input_name": "Jpeg as png", "image_files": [jpeg_named_png], "quantity": 1},
        {"input_name": "Jpeg", "image_files": [jpeg], "quantity": 1},
        {"input_name": "Webp", "image_files": [webp], "quantity": 1},
        {"input_name": "Double", "image_files": [front, back], "quantity": 2},
        {
            "input_name": "Copies",
            "image_files": [png],
            "quantity": 3,
            "copy_image_files": [[png], [jpeg], [png]],
        },
        {
            "input_name": "Token",
            "image_files": [token],
            "quantity": 2,
            "copy_image_files": [[token], [other_token]],
        },
    ]


def deck_rows(folder: Path) -> list[PdfRow]:
    """A 100-card deck: 60 singles, 8 playsets, 2 double-faced cards, 2 × 3 tokens."""
    rows: list[PdfRow] = []
    kinds: tuple[SourceKind, ...] = ("png", "jpeg", "png", "png_alpha")
    for index in range(60):
        name = save_card(
            folder, f"single-{index:02d}.png", 100 + index, kinds[index % 4], DECK_SIZE
        )
        rows.append(
            {"input_name": f"Single {index}", "image_files": [name], "quantity": 1}
        )
    for index in range(8):
        name = save_card(folder, f"set-{index}.png", 200 + index, size=DECK_SIZE)
        rows.append(
            {"input_name": f"Playset {index}", "image_files": [name], "quantity": 4}
        )
    for index in range(2):
        faces = [
            save_card(
                folder,
                f"dfc-{index}-{face}.png",
                300 + 2 * index + face,
                size=DECK_SIZE,
            )
            for face in (0, 1)
        ]
        rows.append(
            {"input_name": f"Double {index}", "image_files": faces, "quantity": 1}
        )
    for index in range(2):
        name = save_card(
            folder, f"tok-{index}.png", 400 + index, "png_alpha", DECK_SIZE
        )
        rows.append(
            {"input_name": f"Token {index}", "image_files": [name], "quantity": 3}
        )
    return rows
