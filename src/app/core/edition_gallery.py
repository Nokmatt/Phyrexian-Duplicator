"""Layout rules of the edition gallery in the « Choisir l’édition » window.

Pure functions: the Tk view asks them how many columns fit, which cells to
draw, which thumbnails to load first and where a key press moves the
selection, so these rules are tested without a window.
"""

from collections.abc import Mapping
from dataclasses import dataclass

MIN_COLUMNS = 1
MAX_COLUMNS = 3
CELL_MIN_WIDTH = 150
MARGIN_ROWS = 1

# Window bounds: large enough for a readable card and a usable list.
DIALOG_MIN_SIZE = (760, 520)
DIALOG_SHARE = 0.8
DIALOG_DEFAULT_SIZE = (1100, 780)
LEFT_PANE_SHARE = 0.6


def gallery_columns(width: int, cell_min_width: int = CELL_MIN_WIDTH) -> int:
    """Number of thumbnail columns that fit ``width`` pixels, from 1 to 3."""
    fitting = max(1, width) // max(1, cell_min_width)
    return max(MIN_COLUMNS, min(MAX_COLUMNS, fitting))


def visible_cells(
    top: float,
    height: int,
    row_height: int,
    count: int,
    columns: int,
    margin_rows: int = MARGIN_ROWS,
) -> range:
    """Indices of the cells to instantiate: the visible rows plus a margin."""
    if count <= 0 or row_height <= 0 or columns <= 0:
        return range(0)
    first_row = max(0, int(top // row_height) - margin_rows)
    last_row = int((top + max(0, height)) // row_height) + margin_rows
    start = first_row * columns
    stop = min(count, (last_row + 1) * columns)
    return range(min(start, count), stop)


def thumbnail_order(wanted: range, visible: range, selected: int | None) -> list[int]:
    """Load the selection first, then the visible cells, then the margin."""
    order: list[int] = []
    if selected is not None and selected in wanted:
        order.append(selected)
    order.extend(index for index in visible if index in wanted and index != selected)
    order.extend(
        index for index in wanted if index not in visible and index != selected
    )
    return order


KEY_MOVES = {"Left", "Right", "Up", "Down", "Prior", "Next", "Home", "End"}


def keyboard_target(
    current: int, key: str, count: int, columns: int, page_rows: int
) -> int | None:
    """Cell selected after ``key``, or None when the key does not move it."""
    if count <= 0 or key not in KEY_MOVES:
        return None
    if current < 0:
        return 0 if key not in {"End"} else count - 1
    columns = max(1, columns)
    page = max(1, page_rows) * columns
    moves = {
        "Left": current - 1,
        "Right": current + 1,
        "Up": current - columns,
        "Down": current + columns,
        "Prior": current - page,
        "Next": current + page,
        "Home": 0,
        "End": count - 1,
    }
    return max(0, min(count - 1, moves[key]))


LIST_KEYS = frozenset({"Up", "Down", "Prior", "Next", "Home", "End"})


# Illustration of a standard card frame, as fractions of the card's width and height.
ART_BOX = (0.085, 0.115, 0.915, 0.555)


def art_crop_box(
    size: tuple[int, int], bounds: tuple[int, int]
) -> tuple[int, int, int, int]:
    """Part of a ``size`` card image showing its illustration, shaped like ``bounds``.

    The illustration area is trimmed on its long side, around its centre, so the
    crop fills ``bounds`` without stretching.
    """
    width, height = size
    left, right = ART_BOX[0] * width, ART_BOX[2] * width
    top, bottom = ART_BOX[1] * height, ART_BOX[3] * height
    target = bounds[0] / max(1, bounds[1])
    if (right - left) / (bottom - top) > target:
        trim = ((right - left) - (bottom - top) * target) / 2
        left, right = left + trim, right - trim
    else:
        trim = ((bottom - top) - (right - left) / target) / 2
        top, bottom = top + trim, bottom - trim
    return round(left), round(top), round(right), round(bottom)


def copy_list_target(current: int, key: str, count: int, page_rows: int) -> int | None:
    """Copy selected after ``key`` in the vertical list of copies.

    Left and Right do not move in a single column: they stay with the window.
    """
    if key not in LIST_KEYS:
        return None
    return keyboard_target(current, key, count, 1, page_rows)


def dialog_size(
    owner: tuple[int, int],
    work_area: tuple[int, int],
    remembered: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """Opening size: the remembered one, or about 80 % of the main window.

    Always at least the minimum size and never larger than the work area.
    """
    if remembered is not None:
        width, height = remembered
    else:
        width = max(DIALOG_DEFAULT_SIZE[0], round(owner[0] * DIALOG_SHARE))
        height = max(DIALOG_DEFAULT_SIZE[1], round(owner[1] * DIALOG_SHARE))
    width = max(DIALOG_MIN_SIZE[0], width)
    height = max(DIALOG_MIN_SIZE[1], height)
    return min(width, max(1, work_area[0])), min(height, max(1, work_area[1]))


SASH_LIMITS = (0.35, 0.75)
CARD_RATIO = 88.9 / 63.5
FACE_GAP_RATIO = 0.03


def clamp_sash(position: int, width: int) -> int:
    """Keep both panes usable: the card pane stays between 35 % and 75 %."""
    low, high = SASH_LIMITS
    return max(round(width * low), min(round(width * high), position))


def stack_faces(bounds: tuple[int, int], face_count: int) -> bool:
    """Stack the faces when that shows them larger than side by side."""
    if face_count < 2:
        return False
    width, height = bounds
    gaps = height * FACE_GAP_RATIO * (face_count - 1)
    # Compare the height each face gets in either arrangement.
    side_by_side = min(height, (width - gaps) / face_count * CARD_RATIO)
    stacked = min((height - gaps) / face_count, width * CARD_RATIO)
    return stacked > side_by_side


@dataclass(frozen=True, slots=True)
class CapsuleStyle:
    """Text and palette keys of a DPI capsule."""

    text: str
    fill: str
    foreground: str


def dpi_capsule_style(
    dpi: float | None, unavailable: bool, pending: bool, low_dpi: float
) -> CapsuleStyle:
    """Same four states as the tiles: pending, unavailable, low and measured."""
    if unavailable:
        return CapsuleStyle("DPI ?", "surface_alt", "muted")
    if pending or dpi is None:
        return CapsuleStyle("… DPI", "surface_alt", "muted")
    if dpi < low_dpi:
        return CapsuleStyle(f"{dpi:.0f} DPI !", "surface_alt", "warning")
    return CapsuleStyle(f"{dpi:.0f} DPI", "accent_soft", "accent_pressed")


def candidate_capsule_style(
    index: int,
    dpis: Mapping[int, float],
    errors: set[int] | frozenset[int],
    low_dpi: float,
) -> CapsuleStyle:
    """Capsule of one printing in the list, from its measured resolution."""
    return dpi_capsule_style(
        dpis.get(index), index in errors, index not in dpis, low_dpi
    )
