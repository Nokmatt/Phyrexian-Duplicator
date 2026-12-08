"""Règles de disposition de la liste d’éditions, sans fenêtre."""

from __future__ import annotations

import pytest

from src.app.core.edition_gallery import (
    DIALOG_DEFAULT_SIZE,
    DIALOG_MIN_SIZE,
    CapsuleStyle,
    art_crop_box,
    candidate_capsule_style,
    clamp_sash,
    copy_list_target,
    dialog_size,
    dpi_capsule_style,
    gallery_columns,
    keyboard_target,
    stack_faces,
    thumbnail_order,
    visible_cells,
)


@pytest.mark.parametrize(
    ("width", "columns"),
    [(0, 1), (149, 1), (300, 2), (449, 2), (450, 3), (2000, 3)],
)
def test_columns_follow_the_width_between_one_and_three(
    width: int, columns: int
) -> None:
    assert gallery_columns(width) == columns


def test_visible_cells_cover_the_viewport_plus_one_row_of_margin() -> None:
    # Lignes de 100 px, 3 colonnes, fenêtre de 250 px défilée de 420 px.
    assert visible_cells(420, 250, 100, 500, 3) == range(9, 24)
    assert visible_cells(420, 250, 100, 500, 3, margin_rows=0) == range(12, 21)
    assert visible_cells(0, 250, 100, 4, 3) == range(0, 4)
    assert visible_cells(0, 250, 100, 0, 3) == range(0)
    assert visible_cells(0, 250, 0, 10, 3) == range(0)


def test_visible_cells_stay_bounded_for_hundreds_of_printings() -> None:
    for top in (0, 5_000, 49_900):
        # Au plus 4 lignes à l’écran et une ligne de marge de chaque côté.
        assert len(visible_cells(top, 600, 250, 500, 2)) <= (4 + 2) * 2


def test_thumbnails_load_the_selection_then_the_screen_then_the_margin() -> None:
    wanted = range(3, 12)
    visible = range(6, 9)
    assert thumbnail_order(wanted, visible, 10) == [10, 6, 7, 8, 3, 4, 5, 9, 11]
    assert thumbnail_order(wanted, visible, None) == [6, 7, 8, 3, 4, 5, 9, 10, 11]
    # Une sélection hors de la zone dessinée n’est pas chargée.
    assert thumbnail_order(wanted, visible, 40) == [6, 7, 8, 3, 4, 5, 9, 10, 11]


@pytest.mark.parametrize(
    ("current", "key", "target"),
    [
        (4, "Left", 3),
        (4, "Right", 5),
        (4, "Up", 1),
        (4, "Down", 7),
        (1, "Up", 0),
        (9, "Down", 9),
        (4, "Prior", 0),
        (4, "Next", 9),
        (4, "Home", 0),
        (4, "End", 9),
        (-1, "Down", 0),
        (-1, "End", 9),
    ],
)
def test_keyboard_moves_in_a_three_column_grid(
    current: int, key: str, target: int
) -> None:
    assert keyboard_target(current, key, 10, 3, page_rows=2) == target


def test_other_keys_and_empty_lists_do_not_move_the_selection() -> None:
    assert keyboard_target(2, "Return", 10, 3, 2) is None
    assert keyboard_target(0, "Down", 0, 3, 2) is None


def test_dialog_size_grows_with_the_main_window_within_bounds() -> None:
    assert dialog_size((1000, 700), (2500, 1400)) == DIALOG_DEFAULT_SIZE
    assert dialog_size((2000, 1200), (2500, 1400)) == (1600, 960)
    # Jamais plus grand que la zone de travail, jamais plus petit que le minimum.
    assert dialog_size((2000, 1200), (1200, 800)) == (1200, 800)
    assert dialog_size((800, 600), (2500, 1400), remembered=(500, 300)) == (
        DIALOG_MIN_SIZE
    )
    assert dialog_size((800, 600), (2500, 1400), remembered=(900, 650)) == (900, 650)


def test_the_sash_keeps_both_panes_usable() -> None:
    assert clamp_sash(600, 1000) == 600
    assert clamp_sash(100, 1000) == 350
    assert clamp_sash(990, 1000) == 750


def test_faces_stack_only_when_that_shows_them_larger() -> None:
    assert not stack_faces((600, 600), 1)
    assert not stack_faces((900, 600), 2)
    assert stack_faces((300, 900), 2)


def test_dpi_capsule_has_the_four_tile_states() -> None:
    assert dpi_capsule_style(None, True, False, 200) == CapsuleStyle(
        "DPI ?", "surface_alt", "muted"
    )
    assert dpi_capsule_style(None, False, True, 200) == CapsuleStyle(
        "… DPI", "surface_alt", "muted"
    )
    assert dpi_capsule_style(150, False, False, 200) == CapsuleStyle(
        "150 DPI !", "surface_alt", "warning"
    )
    assert dpi_capsule_style(300, False, False, 200) == CapsuleStyle(
        "300 DPI", "accent_soft", "accent_pressed"
    )


def test_candidate_capsule_reads_the_measurements_of_that_printing() -> None:
    dpis = {0: 320.0, 2: 120.0}
    errors = frozenset({3})
    texts = [candidate_capsule_style(i, dpis, errors, 200).text for i in range(4)]
    assert texts == ["320 DPI", "… DPI", "120 DPI !", "DPI ?"]


def test_the_copy_list_moves_up_and_down_only() -> None:
    assert copy_list_target(3, "Down", 10, page_rows=4) == 4
    assert copy_list_target(3, "Up", 10, page_rows=4) == 2
    assert copy_list_target(3, "Next", 10, page_rows=4) == 7
    assert copy_list_target(3, "Prior", 10, page_rows=4) == 0
    assert copy_list_target(3, "End", 10, page_rows=4) == 9
    assert copy_list_target(3, "Left", 10, page_rows=4) is None
    assert copy_list_target(3, "Right", 10, page_rows=4) is None


def test_the_art_crop_keeps_the_illustration_at_the_thumbnail_shape() -> None:
    left, top, right, bottom = art_crop_box((488, 680), (56, 41))
    # Inside the illustration frame: below the title, above the type line.
    assert 488 * 0.08 <= left < right <= 488 * 0.92
    assert 680 * 0.11 <= top < bottom <= 680 * 0.56
    assert abs((right - left) / (bottom - top) - 56 / 41) < 0.02
    # A taller box trims the sides instead.
    left, top, right, bottom = art_crop_box((488, 680), (40, 40))
    assert abs((right - left) - (bottom - top)) <= 1
