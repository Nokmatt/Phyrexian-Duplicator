#!/usr/bin/env python3
"""Two-step desktop interface for preparing and printing an MTG deck."""
from __future__ import annotations

# A double-click may use the system Python instead of the synced environment.
# Relaunch before importing any application dependency (including Pydantic).
if __name__ == "__main__":
    from pathlib import Path as _StartupPath

    from src.app.infra.source_startup import relaunch_in_project_environment

    relaunch_in_project_environment(_StartupPath(__file__).resolve().parent)

# Python 3.15+ loads these on first use (PEP 810), off the startup path;
# older versions ignore the list.
__lazy_modules__ = ["concurrent.futures", "glob", "requests", "webbrowser"]

from bisect import bisect_left, bisect_right
import glob
import hashlib
from heapq import heappop, heappush
import io
from itertools import batched, count, product
import json
import math
from collections import OrderedDict, defaultdict
from collections.abc import Callable
from functools import cache, lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import queue
import random
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import unicodedata
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk
from typing import NamedTuple
from urllib.parse import urlencode
from weakref import WeakKeyDictionary

import requests
from PIL import Image, ImageDraw, ImageTk
from platformdirs import user_data_path, user_downloads_path

import generator
from deck_analysis_tab import DeckAnalysisTab
from edition_gallery import (
    COPY_THUMB_BOUNDS,
    CopyList,
    CopyRow,
    EditionGallery,
    GalleryEntry,
)
from edition_picker import (
    EditionPicker, EditionRow, attach_extension_typeahead,
    hover_preview_position, monitor_work_area,
)
from src.app import deck_session, windows_shell
from src.app.core.edition_gallery import (
    DIALOG_MIN_SIZE,
    LEFT_PANE_SHARE,
    art_crop_box,
    candidate_capsule_style,
    clamp_sash,
    dialog_size,
    dpi_capsule_style,
    stack_faces,
)
from src.app.core.mana_cost import mana_symbols
from src.app.infra import cache_cleanup, perf_trace, saved_decks, storage
from src.app.infra.card_images import ScryfallCardImages
from src.app.infra.commander_spellbook import CommanderSpellbook
from src.app.infra.edhrec_stats import EdhrecStats
from src.app.infra.json_http import CachedJsonClient
from src.app.infra.scryfall_oracle import ScryfallOracle
from src.app.viewmodels.deck_analysis_vm import DeckAnalysisViewModel, Services, deck_lines

BASE_DIR = Path(__file__).resolve().parent
APP_NAME = "Phyrexian Duplicator"
# A standalone build unpacks into a temporary folder: keep its work files in the
# user's local data folder instead, so the cache survives between launches.
FROZEN = bool(getattr(sys, "frozen", False))
GENERATE_FLAG = "--generate-pdf"
# PHYREXIAN_DATA_DIR replaces every user folder (work files, saved decks,
# session, default PDF folder), e.g. with an empty one for the benchmarks.
DATA_DIR_ENV = "PHYREXIAN_DATA_DIR"
# Resolved at once: the PDF generator runs from another working folder.
DATA_DIR_OVERRIDE = (
    Path(os.environ[DATA_DIR_ENV]).expanduser().resolve()
    if os.environ.get(DATA_DIR_ENV) else None
)
DATA_HOME = DATA_DIR_OVERRIDE or user_data_path(APP_NAME, appauthor=False)
SETTINGS_FILE = DATA_HOME / "folders.json"
DEFAULT_FOLDERS = {
    "session": DATA_HOME,
    "decks": (DATA_DIR_OVERRIDE or (Path(sys.executable).resolve().parent if FROZEN else BASE_DIR)) / "decks",
    "work": (DATA_HOME if FROZEN or DATA_DIR_OVERRIDE else BASE_DIR) / "output",
    "downloads": DATA_HOME / "downloads" if DATA_DIR_OVERRIDE else user_downloads_path(),
}
SETTINGS_ERROR = None
try:
    FOLDER_CHOICES = storage.load(SETTINGS_FILE)
    if FOLDER_CHOICES:
        storage.check_layout(storage.locations(DEFAULT_FOLDERS, FOLDER_CHOICES))
except (ValueError, OSError) as exc:
    FOLDER_CHOICES = {}
    SETTINGS_ERROR = str(exc)
FOLDERS = storage.locations(DEFAULT_FOLDERS, FOLDER_CHOICES)
WORK_DIR = FOLDERS["work"]
CACHE_DIR = FOLDERS["cache"]
PREVIEW_DIR = FOLDERS["previews"]
IMAGES_DIR = FOLDERS["images"]
CACHE_OVERRIDES = {key: FOLDERS[key] for key in ("gatherer", "scryfall", "previews")
                   if key in FOLDER_CHOICES}
if CACHE_OVERRIDES:
    generator.configure_cache(CACHE_DIR, CACHE_OVERRIDES)
UI_EVENT_BUDGET_MS = 8.0
SETTINGS_TITLE = "Paramètres de la prochaine préparation"
PREVIEW_TILE_BIND_BUDGET_MS = 6.0
PREVIEW_PHOTO_CACHE_SIZE = 96
PREVIEW_WHEEL_FRAME_MS = 12
PREVIEW_WORKERS = 4
PREPARATION_WORKERS = 6
SCRYFALL_GROUP_SIZE = 8
BASIC_LAND_NAMES = frozenset({"plains", "island", "swamp", "mountain", "forest", "wastes"})
DECKLIST_EXAMPLE = "Commander: Atraxa, Praetors' Voice\n1 Sol Ring\n4 Island"
PREVIEW_IMAGE_LOCKS = 64
PREVIEW_TILE_OVERSCAN_ROWS = 2
PREVIEW_ROW_ESTIMATE = 420
# Timed by name when PHYREXIAN_PERF=1 (see src/app/infra/perf_trace.py).
PERF_TRACED_METHODS = (
    "_install_preparation", "_install_added_cards", "_append_prepared_item",
    "_refresh_prepared_sections", "_relayout_preview_grid", "_sync_virtual_tiles",
    "_add_preview_tile", "_fit_rows_to_tiles", "_show_preview", "_paint_preview_face",
    "_show_copy_popup_preview", "_edition_hover_ready", "_gallery_thumbnail_ready",
    "_copy_list_thumbnail_ready",
    "_add_scryfall_printings", "_add_placeholder_editions", "_record_image_dpi",
    "_refresh_print_quality", "_offer_format_fallback", "_refresh_candidate_labels",
    "_set_progress", "_end_progress", "_append_log", "_update_export_progress",
    "_cache_cleared", "_clear_preview", "_apply_theme", "_open_copy_editions",
)
PREVIEW_LIST_ROW_ESTIMATE = 48
PREVIEW_LIST_MIN_WIDTH = 330
LIST_THUMBNAIL_DIVISOR = 8
LIST_HOVER_DELAY_MS = 150
PREVIEW_HOVER_ZOOM = 3
EDITION_HOVER_CACHE_SIZE = 48
# Thumbnails of the edition window's list (about 90 KB each).
GALLERY_THUMBNAIL_CACHE_SIZE = 96
# Edition window: redraw delays and hover previews kept.
COPY_IMAGE_RESIZE_DELAY_MS = 100
COPY_HOVER_DELAY_MS = 90
COPY_HOVER_CACHE_SIZE = 12
PREVIEW_CARD_MIN_WIDTH = 239
PREVIEW_DENSE_CARD_MIN_WIDTH = 233
def safe_pdf_name(value: str, default: str) -> str:
    stem = re.sub(r"(?i)\.pdf$", "", value.strip())
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", stem).strip(" .")[:180].rstrip(" .")
    if not stem:
        return default
    if re.fullmatch(r"(?i)CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", stem.split(".")[0]):
        stem = "_" + stem
    return stem + ".pdf"


def terminate_process_tree(process: subprocess.Popen[str]) -> None:
    """Stop the generator and the processes it started.

    The standalone executable is a launcher that runs the generator in a second
    process: terminating the launcher alone would leave the generator running.
    """
    if sys.platform == "win32":
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            pass  # Fall back to stopping the direct child.
        else:
            if result.returncode == 0 or process.poll() is not None:
                return
    try:
        process.terminate()
    except OSError:
        pass  # Already gone.


def remove_partial_pdfs(pdf_path: Path) -> None:
    """Delete the temporary file an interrupted PDF export leaves next to it."""
    # mkstemp adds 8 random characters; brackets in the name are not patterns.
    for temporary in pdf_path.parent.glob(f".{glob.escape(pdf_path.stem)}-{'?' * 8}.tmp"):
        try:
            temporary.unlink()
        except OSError:
            pass


def pdf_path_from_log(line: str) -> Path | None:
    prefix = "[PDF_PATH] "
    if not line.startswith(prefix):
        return None
    value = line[len(prefix):].strip()
    return Path(value) if value else None


def printing_is_scryfall(card: dict) -> bool:
    """Whether the printing's image comes from Scryfall rather than Gatherer."""
    image_urls = card.get("image_uris") or {}
    return bool(card.get("scryfall_uri")
                or any("scryfall.io" in str(uri) for uri in image_urls.values()))


def printing_provider(card: dict) -> str:
    if card.get("source") in {"Wizards", "Personnalisée"}:
        return card["source"]
    return "Scryfall" if printing_is_scryfall(card) else "Gatherer"


def candidate_label(card: dict) -> str:
    lang = {"fr": "FR", "en": "EN"}.get(card.get("lang"), card.get("lang", "").upper())
    quality = ("image personnalisée" if card.get("source") == "Personnalisée"
               else f"image {printing_provider(card)}")
    fallback = {
        "large": " · JPEG large de secours", "normal": " · JPEG normal de secours",
        "mixed": " · JPEG large et normal de secours",
    }
    return f"{card.get('set_name', card.get('set', '?'))} ({card.get('set', '?').upper()}) #{card.get('collector_number', '?')} · {lang} · {quality}{fallback.get(card.get("image_format"), "")}"


def candidate_labels(cards: list[dict], dpis: dict[int, float],
                     errors: set[int] | None = None) -> list[str]:
    errors = errors or set()
    return [f"{candidate_label(card)}  ·  {dpi_label(index, dpis, errors, pending='DPI en attente')}"
            for index, card in enumerate(cards)]


def dpi_label(index: int, dpis: dict[int, float], errors: set[int],
              pending: str = "Mesure en cours…") -> str:
    if index in errors:
        return "DPI indisponibles"
    if index in dpis:
        return f"{dpis[index]:.0f} dpi"
    return pending


def edition_indices(
    item: dict, full_art: bool, foil: bool, high_dpi: bool
) -> list[int]:
    cards = item.get("candidates", [])

    # Gatherer and Scryfall can describe the same printing in different languages.
    def key(card: dict) -> tuple[str, str]:
        return str(card.get("set", "")).casefold(), str(
            card.get("collector_number", "")
        )

    metadata = {key(c): c for c in cards if c.get("finishes") and all(key(c))}
    if not (full_art or foil or high_dpi):
        return list(range(len(cards)))
    indices = []
    dpis = item.get("candidate_dpis", {})
    for index, card in enumerate(cards):
        info = metadata.get(key(card), card)
        if (
            (full_art and (info.get("full_art") or card.get("isFullArt")))
            or (foil and (info.get("foil") or card.get("isFoil")
                          or {"foil", "etched"}.intersection(info.get("finishes") or ())))
            or (high_dpi and (dpis.get(index) or 0) >= 200)
        ):
            indices.append(index)
    return indices


def edition_rows(item: dict) -> list[EditionRow]:
    cards = item.get("candidates", [])
    dpis = item.get("candidate_dpis", {})
    errors = item.get("candidate_dpi_errors", set())
    best = {}
    for i, card in enumerate(cards):
        if i in dpis and i not in errors:
            lang = card.get("lang")
            best[lang] = max(dpis[i], best.get(lang, 0))
    return [
        EditionRow(str(card["id"]), candidate_label(card), dpi_label(i, dpis, errors),
                   i in dpis and i not in errors
                   and best[card.get("lang")] - dpis[i] < 0.1)
        for i, card in enumerate(cards)
    ]


def gui_candidates(cards: list[dict], allowed_languages: set[str] | None = None) -> list[dict]:
    """Offer only requested languages, with French first and newest prints first."""
    allowed_languages = allowed_languages or {"fr", "en"}
    candidates = [card for card in cards if card.get("lang") in allowed_languages]
    candidates.sort(key=lambda card: card.get("released_at", ""), reverse=True)
    candidates.sort(key=lambda card: 0 if card.get("lang") == "fr" else 1)
    return candidates


def copy_printing_ids(
    current_ids: list[str], selected_id: str | None, quantity: int
) -> list[str]:
    """Resize per-copy choices, retaining existing choices and filling new ones."""
    retained = [str(value) for value in current_ids[:quantity] if value]
    fallback = selected_id or (retained[0] if retained else "")
    return (retained + [fallback] * max(0, quantity - len(retained)))[:quantity]


def printable_card_entries(
    rows: list[dict[str, object]], items: list[dict[str, object]]
) -> list[tuple[dict[str, object], dict[str, object]]]:
    """Keep the input row and its edition choices together when omitting cards."""
    return [
        ({**row, "quantity": quantity}, item)
        for row, item in zip(rows, items, strict=True)
        if (quantity := int(str(item.get("quantity", 1)))) > 0
    ]


PREVIEW_TYPE_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("land", ("Land", "Terrain")),
    ("creature", ("Creature", "Créature")),
    ("artifact", ("Artifact", "Artefact")),
    ("enchantment", ("Enchantment", "Enchantement")),
    ("planeswalker", ("Planeswalker",)),
    ("battle", ("Battle", "Bataille")),
    ("instant", ("Instant", "Éphémère", "Ephemere")),
    ("sorcery", ("Sorcery", "Rituel")),
    ("kindred", ("Kindred", "Tribal", "Parenté", "Parente")),
    ("plane", ("Plane", "Plan")),
    ("phenomenon", ("Phenomenon", "Phénomène", "Phenomene")),
    ("scheme", ("Scheme", "Machination", "Stratagème", "Stratageme")),
    ("conspiracy", ("Conspiracy", "Conspiration")),
    ("dungeon", ("Dungeon", "Donjon")),
    ("vanguard", ("Vanguard", "Avant-garde")),
)

PREVIEW_SECTION_LABELS = {
    "commander": "Commandant",
    "creature": "Créatures",
    "planeswalker": "Planeswalkers",
    "battle": "Batailles",
    "instant": "Éphémères",
    "sorcery": "Rituels",
    "artifact": "Artefacts",
    "enchantment": "Enchantements",
    "land": "Terrains",
    "kindred": "Parenté",
    "plane": "Plans",
    "phenomenon": "Phénomènes",
    "scheme": "Machinations",
    "conspiracy": "Conspirations",
    "dungeon": "Donjons",
    "vanguard": "Avant-garde",
    "other": "Autres cartes",
    "tokens": "Tokens",
}

PREVIEW_SECTION_ORDER = (
    "commander", "creature", "planeswalker", "battle", "instant", "sorcery",
    "artifact", "enchantment", "land", "kindred", "plane", "phenomenon",
    "scheme", "conspiracy", "dungeon", "vanguard", "other", "tokens",
)


# Strokes on a 16 px grid for the small icons in the type filter.
PREVIEW_TYPE_ICONS = {
    PREVIEW_SECTION_LABELS[key]: strokes
    for key, strokes in {
        "commander": (((1, 4), (5, 8), (8, 2), (11, 8), (15, 4), (13, 13), (3, 13), (1, 4)),),
        "creature": (((4, 12), (7, 8), (9, 8), (12, 12), (11, 14), (5, 14), (4, 12)),
                     ((3, 7), (2, 5)), ((6, 5), (5, 2)), ((10, 5), (11, 2)), ((13, 7), (14, 5))),
        "planeswalker": (((8, 1), (11, 5), (15, 8), (11, 11), (8, 15), (5, 11), (1, 8), (5, 5), (8, 1)),
                         ((8, 6), (8, 10)), ((6, 8), (10, 8))),
        "battle": (((2, 2), (6, 4), (13, 11)), ((10, 12), (14, 8)), ((12, 10), (15, 13)),
                   ((14, 2), (10, 4), (3, 11)), ((6, 12), (2, 8)), ((4, 10), (1, 13))),
        "instant": (((9, 1), (2, 9), (7, 9), (7, 15), (14, 6), (9, 6), (9, 1)),),
        "sorcery": (((8, 2), (9, 7), (14, 8), (9, 9), (8, 14), (7, 9), (2, 8), (7, 7), (8, 2)),
                    ((3, 3), (3, 5)), ((2, 4), (4, 4)), ((12, 12), (14, 14))),
        "artifact": (((2, 5), (8, 2), (14, 5), (14, 11), (8, 14), (2, 11), (2, 5)),
                     ((2, 5), (8, 8), (14, 5)), ((8, 8), (8, 14))),
        "enchantment": (((7, 2), (10, 2), (13, 5), (14, 8), (12, 12), (9, 14),
                         (5, 14), (2, 11), (2, 7), (4, 4), (7, 2)),
                        ((8, 5), (8, 11)), ((5, 8), (11, 8))),
        "land": (((1, 13), (6, 4), (9, 9), (11, 6), (15, 13), (1, 13)), ((4, 8), (8, 8))),
        "kindred": (((2, 8), (5, 5), (8, 8), (11, 5), (14, 8)), ((3, 11), (8, 14), (13, 11))),
        "plane": (((5, 3), (11, 3), (13, 5), (13, 10), (10, 13), (5, 13), (3, 10), (3, 6), (5, 3)),
                  ((1, 10), (2, 12), (7, 11), (13, 7), (15, 4), (14, 3))),
        "phenomenon": (((8, 1), (8, 4)), ((8, 12), (8, 15)), ((1, 8), (4, 8)), ((12, 8), (15, 8)),
                       ((8, 5), (11, 8), (8, 11), (5, 8), (8, 5))),
        "scheme": (((3, 2), (13, 2), (13, 14), (3, 14), (3, 2)),
                   ((6, 5), (10, 5)), ((6, 8), (10, 8)), ((6, 11), (8, 11))),
        "conspiracy": (((1, 6), (5, 5), (8, 7), (11, 5), (15, 6), (13, 11), (10, 11),
                        (8, 9), (6, 11), (3, 11), (1, 6)), ((3, 8), (5, 8)), ((11, 8), (13, 8))),
        "dungeon": (((3, 14), (3, 6), (5, 3), (8, 2), (11, 3), (13, 6), (13, 14), (3, 14)),
                    ((8, 3), (8, 14)), ((10, 9), (11, 9))),
        "vanguard": (((2, 4), (8, 2), (14, 4), (13, 10), (10, 13), (8, 14), (6, 13), (3, 10), (2, 4)),
                     ((5, 8), (7, 10), (11, 6))),
        "other": (((4, 2), (12, 2), (12, 14), (4, 14), (4, 2)), ((6, 5), (10, 5)), ((6, 8), (10, 8))),
        "tokens": (((6, 2), (14, 2), (14, 10)), ((2, 6), (10, 6), (10, 14), (2, 14), (2, 6))),
    }.items()
}
# First button of the type filter, shown while a type narrows the grid: a funnel
# struck by a cross, with the label as its hover hint only.
ALL_TYPES_LABEL = "Retirer les filtres de type"
PREVIEW_TYPE_ICONS[ALL_TYPES_LABEL] = (
    ((1, 2), (13, 2), (8, 8), (8, 14), (6, 12), (6, 8), (1, 2)),
    ((10, 9), (15, 14)), ((15, 9), (10, 14)),
)


# Screen-only palettes, keyed by (palette, dark mode). PDF rendering never reads them.
CLASSIC_LIGHT_COLORS = {
    "background": "#F2F5F9",
    "surface": "#FFFFFF",
    "surface_alt": "#F8FAFC",
    "text": "#243247",
    "muted": "#63738A",
    "border": "#D9E1EB",
    "accent": "#2D8879",
    "accent_hover": "#267568",
    "accent_pressed": "#205F55",
    "accent_soft": "#E4F3EF",
    "disabled": "#E8EDF3",
    "warning": "#96520B",
    "warning_soft": "#FCE8C9",
    "error": "#A63F48",
    "error_soft": "#FBE7E9",
    "on_accent": "#FFFFFF",
    "control_hover": "#F4F7FA",
    "tab_hover": "#E9EEF4",
    "disabled_text": "#91A0B1",
    "error_border": "#EAC6CB",
    "error_pressed": "#F2C5CA",
    "error_hover": "#F7D6DA",
    "warning_border": "#E9CA96",
    "warning_pressed": "#F2CE98",
    "warning_hover": "#F8DDB4",
    "warning_disabled": "#FBF1E2",
    "progress_track": "#E2E9F0",
    "scroll_thumb": "#A5B4C6",
    "best_dpi": "#FFF2CC",
}
CLASSIC_DARK_COLORS = {
    "background": "#151D25",
    "surface": "#202B35",
    "surface_alt": "#1A242E",
    "text": "#E6EEF4",
    "muted": "#ACBAC8",
    "border": "#3A4A59",
    "accent": "#70C7B5",
    "accent_hover": "#8FD5C6",
    "accent_pressed": "#9DE1D2",
    "accent_soft": "#24473F",
    "disabled": "#293541",
    "warning": "#F3C48A",
    "warning_soft": "#403127",
    "error": "#F3A5AE",
    "error_soft": "#42303B",
    "on_accent": "#142C27",
    "control_hover": "#2C3B48",
    "tab_hover": "#273542",
    "disabled_text": "#7D8D9D",
    "error_border": "#714957",
    "error_pressed": "#65404E",
    "error_hover": "#553742",
    "warning_border": "#74593B",
    "warning_pressed": "#624A31",
    "warning_hover": "#503C2C",
    "warning_disabled": "#342C28",
    "progress_track": "#2B3A48",
    "scroll_thumb": "#687E91",
    "best_dpi": "#483B27",
}
# Bone whites, blood reds and violet-black shadows drawn from Phyrexian artwork.
PHYREXIAN_LIGHT_COLORS = {
    "background": "#EEEBF0",
    "surface": "#FBFAFC",
    "surface_alt": "#F5F3F7",
    "text": "#1D1519",
    "muted": "#665D6B",
    "border": "#DAD5DE",
    "accent": "#8A2F3A",
    "accent_hover": "#74272F",
    "accent_pressed": "#5A1F27",
    "accent_soft": "#F3E2E5",
    "disabled": "#E6E2E9",
    "warning": "#8F5414",
    "warning_soft": "#F8E8CF",
    "error": "#B8322A",
    "error_soft": "#FBE6E3",
    "on_accent": "#FFFFFF",
    "control_hover": "#F3F0F5",
    "tab_hover": "#E6E1EA",
    "disabled_text": "#9A919F",
    "error_border": "#EEC2BC",
    "error_pressed": "#F4C9C2",
    "error_hover": "#F8D8D3",
    "warning_border": "#E6C79A",
    "warning_pressed": "#F0D1A3",
    "warning_hover": "#F5DEBB",
    "warning_disabled": "#FAF2E6",
    "progress_track": "#E2DFE6",
    "scroll_thumb": "#A9A1AE",
    "best_dpi": "#F6E9D2",
}
PHYREXIAN_DARK_COLORS = {
    "background": "#1D1519",
    "surface": "#2A2026",
    "surface_alt": "#231A1F",
    "text": "#E2DFE6",
    "muted": "#ADA5B2",
    "border": "#46383F",
    "accent": "#DB7880",
    "accent_hover": "#E48F96",
    "accent_pressed": "#ECA9AE",
    "accent_soft": "#4A2229",
    "disabled": "#342930",
    "warning": "#E9B57C",
    "warning_soft": "#3E2D22",
    "error": "#F2A08A",
    "error_soft": "#46271F",
    "on_accent": "#1D1519",
    "control_hover": "#352930",
    "tab_hover": "#30252B",
    "disabled_text": "#857A86",
    "error_border": "#7A4436",
    "error_pressed": "#663A2F",
    "error_hover": "#573127",
    "warning_border": "#755638",
    "warning_pressed": "#63482F",
    "warning_hover": "#503A28",
    "warning_disabled": "#352A25",
    "progress_track": "#3A2D34",
    "scroll_thumb": "#7B6F80",
    "best_dpi": "#4A3826",
}
# Text width, in characters, shared by the palette and light/dark switches.
THEME_SWITCH_WIDTH = 15
THEME_PALETTES = {
    ("classic", False): CLASSIC_LIGHT_COLORS,
    ("classic", True): CLASSIC_DARK_COLORS,
    ("phyrexian", False): PHYREXIAN_LIGHT_COLORS,
    ("phyrexian", True): PHYREXIAN_DARK_COLORS,
}


def _circle_stroke(cx: float, cy: float, radius: float, steps: int = 20) -> tuple[tuple[float, float], ...]:
    return tuple(
        (cx + radius * math.cos(2 * math.pi * i / steps), cy + radius * math.sin(2 * math.pi * i / steps))
        for i in range(steps + 1)
    )


def _arc_stroke(
    cx: float, cy: float, radius: float, start: float, end: float, steps: int = 14,
) -> tuple[tuple[float, float], ...]:
    """Points of a circular arc between two angles expressed in degrees."""
    return tuple(
        (cx + radius * math.cos(math.radians(start + (end - start) * i / steps)),
         cy + radius * math.sin(math.radians(start + (end - start) * i / steps)))
        for i in range(steps + 1)
    )


def _star_stroke(cx: float, cy: float, radius: float) -> tuple[tuple[float, float], ...]:
    """Closed outline of a five-pointed star, its first point at the top."""
    points = []
    for corner in range(11):
        angle = math.radians(-90 + 36 * corner)
        reach = radius if corner % 2 == 0 else radius * 0.45
        points.append((cx + reach * math.cos(angle), cy + reach * math.sin(angle)))
    return tuple(points)


# Small action glyphs use the same 16 px stroke grid as the type filters.
ACTION_ICON_STROKES = {
    # Custom card: a large star overlapped by a smaller one.
    "stars": (_star_stroke(6.5, 9.5, 6), _star_stroke(12, 4.5, 3.6)),
    "up": (((3, 10), (8, 5), (13, 10)),),
    "down": (((3, 6), (8, 11), (13, 6)),),
    "import": (((2, 10), (2, 14), (14, 14), (14, 10)), ((8, 1), (8, 10)), ((5, 7), (8, 10), (11, 7))),
    "prepare": (((9, 3), (2, 3), (2, 14), (14, 14), (14, 7)),
                ((2, 12), (6, 8), (9, 11), (11, 9), (14, 12)),
                ((13, 1), (13, 5)), ((11, 3), (15, 3))),
    "close": (((4, 4), (12, 12)), ((12, 4), (4, 12))),
    "back": (((14, 8), (2, 8)), ((7, 3), (2, 8), (7, 13))),
    "next": (((2, 8), (14, 8)), ((9, 3), (14, 8), (9, 13))),
    "folder": (((1, 13), (1, 4), (6, 4), (8, 6), (15, 6), (15, 13), (1, 13)),),
    "folder-open": (((2, 13), (1, 4), (6, 4), (8, 6), (14, 6)),
                    ((2, 13), (4, 8), (15, 8), (13, 13), (2, 13))),
    "warning": (((8, 2), (15, 14), (1, 14), (8, 2)), ((8, 6), (8, 9)), ((8, 11), (8, 12))),
    "pdf": (((3, 1), (10, 1), (13, 4), (13, 15), (3, 15), (3, 1)),
            ((8, 6), (8, 12)), ((6, 10), (8, 12), (10, 10))),
    "file-open": (((8, 2), (3, 2), (3, 14), (13, 14), (13, 9)),
                  ((8, 8), (14, 2)), ((10, 2), (14, 2), (14, 6))),
    "swap": (((2, 5), (14, 5)), ((11, 2), (14, 5), (11, 8)),
             ((14, 11), (2, 11)), ((5, 8), (2, 11), (5, 14))),
    "minus": (((3, 8), (13, 8)),),
    "plus": (((3, 8), (13, 8)), ((8, 3), (8, 13))),
    "remove": (((2, 4), (14, 4)), ((6, 4), (6, 2), (10, 2), (10, 4)),
               ((4, 4), (5, 14), (11, 14), (12, 4)), ((7, 7), (7, 11)), ((9, 7), (9, 11))),
    "search": (((5, 2), (9, 2), (11, 4), (11, 8), (9, 10), (5, 10), (3, 8), (3, 4), (5, 2)),
               ((10, 9), (14, 13))),
    "check": (((2, 8), (6, 12), (14, 4)),),
    "card": (((4, 1), (12, 1), (12, 15), (4, 15), (4, 1)), ((6, 6), (10, 6)), ((6, 10), (10, 10))),
    # Phyrexian mana symbol: a circle crossed by a vertical bar.
    "phyrexian": (_circle_stroke(8, 8, 5), ((8, 1), (8, 15))),
    "save": (((2, 2), (12, 2), (14, 4), (14, 14), (2, 14), (2, 2)),
             ((5, 2), (5, 6), (11, 6), (11, 2)), ((5, 14), (5, 9), (11, 9), (11, 14))),
    # Light/dark switch: the sun offers the light mode, the crescent the dark one.
    "sun": (_circle_stroke(8, 8, 3, steps=12), ((8, 1), (8, 3)), ((8, 13), (8, 15)),
            ((1, 8), (3, 8)), ((13, 8), (15, 8)), ((3, 3), (4, 4)), ((12, 12), (13, 13)),
            ((3, 13), (4, 12)), ((12, 4), (13, 3))),
    "moon": (_arc_stroke(8, 8, 6, 60, 300) + _arc_stroke(11, 8, 5, 235, 125, steps=10),),
    "grid": (((1, 2), (7, 2), (7, 7), (1, 7), (1, 2)), ((9, 2), (15, 2), (15, 7), (9, 7), (9, 2)),
             ((1, 9), (7, 9), (7, 14), (1, 14), (1, 9)), ((9, 9), (15, 9), (15, 14), (9, 14), (9, 9))),
}


ACTION_ICON_SIZE = 20
SEARCH_CLEAR_ICON_SIZE = 12
COPY_REMOVE_ICON_SIZE = 22
# « Retirer de l’impression », on the tiles and in the edition window: a card crossed out.
REMOVE_CARD_VIEWBOX = (166, 217)


def draw_remove_card_icon(color: str, cross: str, height: int) -> Image.Image:
    """The card outline in ``color`` and a ``cross`` over its top-right corner."""
    scale = 2
    width_box, height_box = REMOVE_CARD_VIEWBOX
    image = Image.new("RGBA", (width_box * scale, height_box * scale))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (4 * scale, 34.5 * scale, 129 * scale, 212.5 * scale),
        radius=12 * scale, outline=color, width=8 * scale,
    )
    stroke = 21 * scale
    for start, end in (((155, 130.5), (35, 10.5)), ((155, 10.5), (35, 130.5))):
        points = [(x * scale, y * scale) for x, y in (start, end)]
        draw.line(points, fill=cross, width=stroke)
        for x, y in points:  # Round caps, as stroke-linecap="round".
            radius = stroke / 2
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=cross)
    width = max(1, round(height * width_box / height_box))
    return image.resize((width, height), Image.Resampling.LANCZOS)


@cache
def missing_card_image() -> Image.Image:
    """Decode the placeholder once with Pillow; Tk 9's PNG reader fails intermittently."""
    with Image.open(BASE_DIR / "assets" / "card-not-found.png") as image:
        return image.convert("RGB")


def preview_card_type(card: dict[str, object] | None) -> str:
    """Prioritize Planeswalker, then Creature, then the first recognized type."""
    if not card:
        return "other"
    type_line = ""
    for field in ("type_line", "instanceTypeLine", "oracleTypeLine", "typeLine"):
        value = card.get(field)
        if isinstance(value, str) and value.strip():
            type_line = value.strip()
            break
    if not type_line:
        faces = card.get("card_faces")
        if isinstance(faces, list) and faces and isinstance(faces[0], dict):
            value = faces[0].get("type_line") or faces[0].get("instanceTypeLine")
            if isinstance(value, str):
                type_line = value.strip()
    if not type_line:
        return "other"

    # A two-faced type_line may contain both faces; classify by its front face.
    type_line = re.split(r"\s+//\s+", type_line, maxsplit=1)[0]
    type_line = re.split(r"\s+[—–]\s+", type_line, maxsplit=1)[0]

    # A Planeswalker remains in that section even when it also has another
    # recognized card type, such as an Artifact Planeswalker.
    planeswalker_aliases = dict(PREVIEW_TYPE_ALIASES)["planeswalker"]
    if any(
        re.search(rf"\b{re.escape(alias)}\b", type_line, re.IGNORECASE)
        for alias in planeswalker_aliases
    ):
        return "planeswalker"

    # Creature takes precedence in any other multi-type combination,
    # independent of how the type words are ordered.
    creature_aliases = dict(PREVIEW_TYPE_ALIASES)["creature"]
    if any(
        re.search(rf"\b{re.escape(alias)}\b", type_line, re.IGNORECASE)
        for alias in creature_aliases
    ):
        return "creature"

    matches: list[tuple[int, str]] = []
    for section, aliases in PREVIEW_TYPE_ALIASES:
        for alias in aliases:
            match = re.search(rf"\b{re.escape(alias)}\b", type_line, re.IGNORECASE)
            if match:
                matches.append((match.start(), section))
    primary = [match for match in matches if match[1] != "kindred"]
    return min(primary or matches)[1] if matches else "other"


def has_token_type(printing: dict[str, object]) -> bool:
    """Read type metadata, including both faces of double-faced prints."""
    faces = printing.get("card_faces")
    for face in (printing, *(faces if isinstance(faces, list) else ()),
                 printing.get("compositeCard")):
        if not isinstance(face, dict):
            continue
        for field in ("type_line", "printed_type_line", "instanceTypeLine",
                      "oracleTypeLine", "typeLine"):
            line = face.get(field)
            if isinstance(line, str) and re.search(r"\bToken\b", line, re.IGNORECASE):
                return True
    return False


def classify_resolved_token(item: dict) -> bool:
    selected = item.get("selected") or {}
    if not has_token_type(selected):
        return False
    item.update(kind="token", board="token",
                search_name=selected.get("oracleName") or selected.get("name") or item["name"],
                oracle_id=selected.get("oracle_id") or generator.norm(item["name"]))
    return True


def matching_prepared_token(tokens: list[dict], item: dict) -> dict | None:
    key = generator.token_selection_key(item)
    return next((token for token in tokens if generator.token_selection_key(token) == key), None)


def preview_quantity_visible(item: dict[str, object]) -> bool:
    return int(str(item.get("quantity", 1))) > 0 or bool(item.get("show_zero_quantity"))


def preview_can_choose_edition(item: dict[str, object]) -> bool:
    return int(str(item.get("quantity", 1))) > 0 and bool(item.get("candidates"))


def group_preview_sections(
    cards: list[dict[str, object]], tokens: list[dict[str, object]]
) -> list[tuple[str, int, list[tuple[str, dict[str, object]]]]]:
    """Group preview tiles into present card-type sections, with tokens last."""
    groups: dict[str, list[tuple[str, dict[str, object]]]] = {
        key: [] for key in PREVIEW_SECTION_ORDER
    }
    for kind, items in (("card", cards), ("token", tokens)):
        for item in items:
            board = generator.norm(str(item.get("board", "")))
            if kind == "token" or board in {"token", "tokens"}:
                section = "tokens"
            elif board in {"commander", "commanders"}:
                section = "commander"
            else:
                selected = item.get("selected")
                section = preview_card_type(selected if isinstance(selected, dict) else None)
                if section == "other":
                    candidates = item.get("candidates")
                    if isinstance(candidates, list):
                        section = next(
                            (candidate_type for candidate in candidates
                             if isinstance(candidate, dict)
                             and (candidate_type := preview_card_type(candidate)) != "other"),
                            "other",
                        )
            groups[section].append((kind, item))

    sections = []
    for section in PREVIEW_SECTION_ORDER:
        entries = [
            (kind, item)
            for kind, item in groups[section]
            if preview_quantity_visible(item)
        ]
        if entries:
            count = sum(int(item.get("quantity", 1)) for _, item in entries)
            sections.append((PREVIEW_SECTION_LABELS[section], count, entries))
    return sections


def preview_sticky_title(headings: list[tuple[int, str]], scroll_top: int) -> str | None:
    """Find the last preview section header that has reached the viewport top."""
    active: str | None = None
    for header_y, title in headings:
        if header_y <= scroll_top:
            active = title
        else:
            break
    return active


def preview_section_heading(title: str, count: int) -> str:
    """Format section title and exemplar count as one consistently styled label."""
    if title == "Commandant":
        title = "Commandant" if count == 1 else "Commandants"
    return f"{title} ({count})"


def preview_uri(card: dict, face_index: int = 0) -> str | None:
    return generator.printing_image_uri(card, face_index)


def preview_rgb(image: Image.Image) -> Image.Image:
    """Composite transparent card PNGs onto white without Pillow palette warnings."""
    if "transparency" in image.info or image.mode in {"RGBA", "LA"}:
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, "white")
        result = Image.alpha_composite(background, rgba).convert("RGB")
        rgba.close()
        background.close()
        return result
    return image.convert("RGB")


@lru_cache(maxsize=128)
def saved_deck_thumbnail(path: Path, _mtime_ns: int, _size: int) -> bytes:
    # The stamp is part of the cache key so replacing the original refreshes the cover.
    with Image.open(path) as source, preview_rgb(source) as image:
        image.thumbnail((190, 266), Image.Resampling.LANCZOS)
        with io.BytesIO() as buffer:
            image.save(buffer, "PNG")
            return buffer.getvalue()


def render_preview_thumbnails(
    path: Path, has_two_faces: bool
) -> tuple[float, bytes, bytes | None]:
    """Downsize screen previews in a worker while preserving their source files."""
    with Image.open(path) as source:
        width, height = source.size
        dpi = min(width / (63.5 / 25.4), height / (88.9 / 25.4))
        rgb = preview_rgb(source)
    try:
        standard = rgb.copy()
        standard.thumbnail((220, 308), Image.Resampling.LANCZOS)
        standard_buffer = io.BytesIO()
        standard.save(standard_buffer, format="PNG", compress_level=1)
        standard.close()
        paired_bytes = None
        if has_two_faces:
            paired = rgb.copy()
            paired.thumbnail((198, 278), Image.Resampling.LANCZOS)
            paired_buffer = io.BytesIO()
            paired.save(paired_buffer, format="PNG", compress_level=1)
            paired_bytes = paired_buffer.getvalue()
            paired.close()
        return dpi, standard_buffer.getvalue(), paired_bytes
    finally:
        rgb.close()


# Space between the faces of a double-faced card, as a share of the card height.
FACE_GAP_RATIO = 0.03


def printing_edition(printing: dict) -> str:
    extension = printing.get("set_name") or printing.get("set")
    if not extension:
        return ""
    number = printing.get("collector_number")
    language = (printing.get("lang") or "").upper()
    edition = f"{extension} #{number}" if number else extension
    if language:
        edition += f" · {language}"
    return edition


@cache
def list_mana_icons() -> dict[str, Image.Image]:
    # The bundled Scryfall atlas keeps the virtual row independent of the network.
    path = BASE_DIR / "assets" / "mana-symbols.png"
    with Image.open(path) as atlas:
        symbols = json.loads(atlas.info["symbols"])
        size = atlas.width // 8
        return {
            symbol: atlas.crop((x, y, x + size, y + size)).resize(
                (16, 16), Image.Resampling.LANCZOS
            )
            for index, symbol in enumerate(symbols)
            for x, y in ((index % 8 * size, index // 8 * size),)
        }


def compact_preview_thumbnail(thumbnail: bytes) -> Image.Image:
    """Prepare a reduced preview before transferring it to Tk."""
    with Image.open(io.BytesIO(thumbnail)) as source:
        return source.reduce(LIST_THUMBNAIL_DIVISOR)


def card_face_uris(card: dict) -> tuple[str, ...]:
    """Preview URI of every printed face, so a double-faced card is shown whole."""
    face_count = max(1, len(list(generator.image_candidates(card))))
    return tuple(uri for face in range(face_count) if (uri := preview_uri(card, face)))


def mixed_face_printing(front: dict, back: dict) -> dict:
    """Combine two printings of the same double-faced card without altering either image."""
    if (generator.shares_printed_side(front) or generator.shares_printed_side(back)
            or len(card_face_uris(front)) != 2 or len(card_face_uris(back)) != 2):
        raise ValueError("Les deux éditions doivent avoir deux faces imprimables.")
    first = list(generator.image_candidates(front))[0]
    second = list(generator.image_candidates(back))[1]
    result = dict(front)
    result.pop("image_uris", None)
    result.pop("image_format", None)
    result.pop("image_formats_by_face", None)
    result["card_faces"] = [
        {"image_uris": dict(first)}, {"image_uris": dict(second)},
    ]
    result["image_formats_by_face"] = {
        "0": (front.get("image_formats_by_face") or {}).get("0", front.get("image_format")),
        "1": (back.get("image_formats_by_face") or {}).get("1", back.get("image_format")),
    }
    source_ids = (str(front.get("id", "")), str(back.get("id", "")))
    result["mixed_face_source_ids"] = list(source_ids)
    result["id"] = "mixed-" + hashlib.sha256("\0".join(source_ids).encode()).hexdigest()
    result["set_name"] = f"{front.get('set_name', 'Face 1')} / {back.get('set_name', 'Face 2')}"
    return result


def faces_bounds(bounds: tuple[int, int], face_count: int) -> tuple[int, int]:
    """Widen a one-card box so ``face_count`` faces fit side by side at the same height."""
    width, height = bounds
    gap = round(height * FACE_GAP_RATIO)
    return width * face_count + gap * (face_count - 1), height


def list_hover_bounds(
    work: tuple[int, int, int, int], face_count: int,
) -> tuple[int, int]:
    """Leave a cursor gap on either side while keeping both faces in the work area."""
    left, top, right, bottom = work
    width, height = faces_bounds((104 * PREVIEW_HOVER_ZOOM, 146 * PREVIEW_HOVER_ZOOM), face_count)
    return max(1, min(width, (right - left) // 2 - 16)), max(1, min(height, bottom - top))


def render_popup_image(
    paths: Path | tuple[Path, ...], bounds: tuple[int, int],
    *, stacked: bool = False, upscale: bool = True,
) -> Image.Image:
    """Fit the face images, side by side or stacked, into the on-screen bounds.

    Without ``upscale`` the image is never enlarged beyond its source resolution.
    """
    faces: list[Image.Image] = []
    for path in (paths,) if isinstance(paths, Path) else paths:
        with Image.open(path) as source:
            faces.append(preview_rgb(source).convert("RGBA"))
    if stacked:
        width = min(face.width for face in faces)
        faces = [
            face if face.width == width else face.resize(
                (width, max(1, round(face.height * width / face.width))),
                Image.Resampling.LANCZOS,
            )
            for face in faces
        ]
        gap = round(width * FACE_GAP_RATIO) if len(faces) > 1 else 0
        image = Image.new(
            "RGBA", (width, sum(face.height for face in faces) + gap * (len(faces) - 1))
        )
        offset = 0
        for face in faces:
            image.paste(face, (0, offset))
            offset += face.height + gap
    else:
        height = min(face.height for face in faces)
        faces = [
            face if face.height == height else face.resize(
                (max(1, round(face.width * height / face.height)), height),
                Image.Resampling.LANCZOS,
            )
            for face in faces
        ]
        gap = round(height * FACE_GAP_RATIO) if len(faces) > 1 else 0
        # A transparent gap blends with the light or dark theme behind the preview.
        image = Image.new(
            "RGBA", (sum(face.width for face in faces) + gap * (len(faces) - 1), height)
        )
        offset = 0
        for face in faces:
            image.paste(face, (offset, 0))
            offset += face.width + gap
    scale = min(bounds[0] / image.width, bounds[1] / image.height)
    if not upscale:
        scale = min(scale, 1.0)
    size = tuple(max(1, round(dimension * scale)) for dimension in image.size)
    image = image.resize(size, Image.Resampling.LANCZOS)
    if len(faces) == 1:
        image = image.convert("RGB")
    return image


def render_copy_popup_thumbnail(
    paths: Path | tuple[Path, ...], bounds: tuple[int, int], stacked: bool = False,
) -> bytes:
    """PNG of the edition window's large image, never enlarged past the source."""
    buffer = io.BytesIO()
    with render_popup_image(paths, bounds, stacked=stacked, upscale=False) as image:
        image.save(buffer, format="PNG", optimize=False, compress_level=1)
    return buffer.getvalue()


def image_sizes(paths: tuple[Path, ...]) -> tuple[tuple[int, int], ...]:
    """Pixel size of each image file; reads only the headers."""
    sizes = []
    for path in paths:
        with Image.open(path) as image:
            sizes.append(image.size)
    return tuple(sizes)


@lru_cache(maxsize=32)
def _cached_copy_thumbnail(
    files: tuple[tuple[Path, int, int], ...], bounds: tuple[int, int], stacked: bool = False,
) -> bytes:
    """Reuse the same preview for copies with identical sources, sizes and file stamps."""
    return render_copy_popup_thumbnail(tuple(path for path, _, _ in files), bounds, stacked)


def render_art_crop(path: Path, bounds: tuple[int, int]) -> Image.Image:
    """The illustration of a card image, filling ``bounds``."""
    with Image.open(path) as source:
        image = preview_rgb(source).convert("RGB")
    with image:
        art = image.crop(art_crop_box(image.size, bounds))
    with art:
        return art.resize(bounds, Image.Resampling.LANCZOS)


def thumbnail_faces(card: dict, width: int) -> tuple[tuple[str, str], ...]:
    """Per face: the preview already used elsewhere, and a reduced Scryfall image.

    A worker reuses the preview when it is on disk; otherwise it downloads the
    official reduced size (``small``, 146 px wide, or ``normal``) rather than
    the full print image.
    """
    reduced = "small" if width <= 146 else "normal"
    faces = []
    for face, uris in enumerate(generator.image_candidates(card)):
        if not (uri := preview_uri(card, face)):
            continue
        smaller = str(uris.get(reduced) or uris.get("normal") or "")
        faces.append((uri, smaller if "scryfall.io" in smaller else uri))
    return tuple(faces)


class CopyChoice:
    """Printing chosen for one copy in the edition window, by candidate index."""

    def __init__(self, indices: Callable[[], list[int]], index: int) -> None:
        self._indices = indices
        self._index = index

    def current(self, index: int | None = None) -> int:
        if index is not None:
            self._index = index
        return self._index

    def neighbor(self, delta: int) -> int | None:
        """Previous or next printing the filters offer, or None at either end."""
        indices = self._indices()
        if delta < 0:
            return next((i for i in reversed(indices) if i < self._index), None)
        return next((i for i in indices if i > self._index), None)


class PreviewJob(NamedTuple):
    priority: int
    sequence: int
    arguments: tuple[object, ...]
    retries: int = 0


class PreviewJobs:
    """Service visible jobs first, without reserving work during export."""
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._jobs: list[PreviewJob] = []
        self._delayed: list[tuple[float, int, PreviewJob]] = []
        self._sequence = count()
        self._paused = False
        self._closed = False

    def put(self, job: tuple[object, ...], *, priority: int = 0) -> None:
        with self._condition:
            if not self._closed:
                heappush(self._jobs, PreviewJob(priority, next(self._sequence), job))
                self._condition.notify()

    def defer(self, job: PreviewJob, retry_at: float, retries: int) -> None:
        with self._condition:
            if not self._closed:
                heappush(self._delayed, (retry_at, job.sequence, job._replace(retries=retries)))
                self._condition.notify()

    def take(self) -> PreviewJob | None:
        with self._condition:
            while not self._closed:
                if self._paused:
                    self._condition.wait()
                    continue
                now = time.monotonic()
                while self._delayed and self._delayed[0][0] <= now:
                    heappush(self._jobs, heappop(self._delayed)[2])
                if self._jobs:
                    return heappop(self._jobs)
                # Wake periodically without overflowing a platform wait on a distant deadline.
                timeout = min(self._delayed[0][0] - now, 60.0) if self._delayed else None
                self._condition.wait(timeout)
            return None

    def wait_for_work(self) -> None:
        """Block until a job is queued (or the queue is closed), without taking it."""
        with self._condition:
            while not (self._closed or self._jobs or self._delayed):
                self._condition.wait()

    def qsize(self) -> int:
        with self._condition:
            return len(self._jobs) + len(self._delayed)

    def discard_pending(self) -> None:
        with self._condition:
            self._jobs.clear()
            self._delayed.clear()

    def pause(self) -> None:
        with self._condition:
            self._paused = True

    def resume(self) -> None:
        with self._condition:
            self._paused = False
            self._condition.notify_all()

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._jobs.clear()
            self._delayed.clear()
            self._condition.notify_all()


def print_face_indexes(card: dict, face_mode: str) -> tuple[int, ...]:
    count = len(list(generator.image_candidates(card)))
    if face_mode in {"face1", "face2"} and not generator.shares_printed_side(card):
        return (0 if face_mode == "face1" else 1,) if count == 2 else ()
    return tuple(range(count))


def print_face_uris(card: dict, face_mode: str) -> tuple[str | None, ...]:
    return tuple(preview_uri(card, face) for face in print_face_indexes(card, face_mode)) or (None,)


def selected_printings(item: dict) -> list[dict]:
    selected = item.get("selected")
    quantity = int(item.get("quantity", 1))
    if not selected or quantity < 1:
        return []
    ids = dict.fromkeys(copy_printing_ids(item.get("copy_printing_ids", []), selected.get("id"), quantity))
    candidates = {str(card["id"]): card for card in item.get("candidates", []) if card.get("id")}
    return [candidates.get(printing_id, selected) for printing_id in ids]


def measured_print_dpi(card: dict, face_mode: str, measurements: dict[str, float | None]) -> float | None:
    uris = print_face_uris(card, face_mode)
    scores = [measurements.get(uri) for uri in uris if uri is not None]
    if len(scores) != len(uris) or any(score is None for score in scores):
        return None
    return min(score for score in scores if score is not None)


def recommend_printing(item: dict, minimum: float, measurements: dict[str, float | None]) -> tuple[dict, float] | None:
    """Use measured gains, prioritizing French before English."""
    mode = item.get("face_mode", "both")
    best: dict[str, tuple[dict, float]] = {}
    french_pending = False
    for card in item.get("candidates", []):
        lang = card.get("lang")
        if lang not in {"fr", "en"}:
            continue
        if lang == "fr":
            french_pending |= any(uri is not None and uri not in measurements
                                  for uri in print_face_uris(card, mode))
        dpi = measured_print_dpi(card, mode, measurements)
        current = best.get(lang)
        if dpi is not None and dpi > minimum and (current is None or dpi > current[1]):
            best[lang] = card, dpi
    french_pending |= item.get("placeholder_search_state") == "running"
    return best.get("fr") or (None if french_pending else best.get("en"))


class DeckPrintApp:
    def __init__(self, root: tk.Tk, *, session_path: Path | None = None):
        # Both calls return at once unless PHYREXIAN_PERF=1.
        perf_trace.install()
        perf_trace.instrument_methods(self, PERF_TRACED_METHODS)
        self.root = root
        self.root.title("Phyrexian Duplicator")
        icon = BASE_DIR / "assets" / "phyrexian-duplicator-red"
        if sys.platform == "win32":
            self.root.iconbitmap(default=str(icon.with_suffix(".ico")))
            relaunch = () if FROZEN else (str(BASE_DIR / "gui.py"),)
            # A one-file executable unpacks its assets to a temporary folder that
            # disappears on exit: pinned shortcuts use the icon embedded in it.
            relaunch_icon = f"{sys.executable},0" if FROZEN else None
            windows_shell.configure_window(
                self.root, icon.with_suffix(".ico"), relaunch, relaunch_icon
            )
        else:
            self.root.iconphoto(True, tk.PhotoImage(master=root, file=icon.with_suffix(".png")))
        self.root.geometry("1100x820")
        self.root.minsize(800, 620)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.dark_mode = True
        self.palette = "phyrexian"
        self.ui_colors: dict[str, str] = {}
        self.theme_images: dict[str, list[ImageTk.PhotoImage]] = {}
        self._setup_styles()
        self.list_mana_icons = list_mana_icons()
        missing_card = missing_card_image()
        self.missing_card_preview = ImageTk.PhotoImage(missing_card, master=root)
        self.missing_card_list_preview = ImageTk.PhotoImage(
            missing_card.reduce(LIST_THUMBNAIL_DIVISOR), master=root
        )

        self.mode = tk.StringVar(value="decklist")
        self.moxfield_url = tk.StringVar()
        self.pdf_name = tk.StringVar(value="deck-a4.pdf")
        self.auto_pdf_name = "deck-a4.pdf"
        self.preparation_cancel = None
        self.export_cancel = None
        self.resume_dialog_buttons: dict[str, ttk.Button] = {}
        self.closed = False
        self.export_pdf_path: Path | None = None
        self.clearing_cache = False
        self.cache_size_running = False
        self.cache_size_again = False
        self.session_path = session_path
        self.pending_preparation = None
        self.resume_items = None
        self.copy_popup_sizes = {}
        self.copy_popup_ratios: dict[bool, float] = {}
        self.folder_choices = FOLDER_CHOICES.copy()
        self.output_dir = tk.StringVar(value=str(FOLDERS["downloads"]))
        self.include_tokens = tk.BooleanVar(value=True)
        self.language_fr = tk.BooleanVar(value=True)
        self.language_en = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Étape 1 : colle la decklist ou une URL du deck (Moxfield, Archidekt ou EDHREC).")
        self.progress_clock = tk.StringVar()
        self.progress_started: float | None = None
        self.progress_phase: str | None = None
        self.progress_durations: dict[str, str] = {}
        self.progress_second = -1
        self.checking_preparation = False
        self.waiting_export_checks = False
        self.events: queue.Queue = queue.Queue()
        self.preview_jobs = PreviewJobs()
        self.image_requests = generator.ImageRequestPacer()
        self.preview_image_locks = tuple(threading.Lock() for _ in range(PREVIEW_IMAGE_LOCKS))
        self.preview_measured_dpis: dict[str, float] = {}
        self.preview_image_stamps: dict[str, tuple[int, int]] = {}
        self.quality_enabled = False
        self.edition_jobs: queue.Queue = queue.Queue()
        self.fallback_catalog = None
        self.fallback_catalog_lock = threading.Lock()
        self.candidate_label_jobs: dict[int, str] = {}
        self.quality_job: str | None = None
        self.quality_dialog: tk.Toplevel | None = None
        self.quality_table: ttk.Treeview | None = None
        self.quality_all_button: ttk.Button | None = None
        self.quality_dialog_items: dict[str, dict] = {}
        self.quality_dialog_rows: dict[str, tuple[str, str, str]] = {}
        self.image_dpis: dict[str, float | None] = {}
        self.quality_pending: set[str] = set()
        self.format_searches: set[tuple[int, str, str]] = set()
        self.quality_status = tk.StringVar(value="Prépare un deck pour contrôler la résolution.")
        self.preview_generation = object()
        self.preparation_loading = False
        self.prepared_catalog = None
        self.preparation_layout_job: str | None = None
        self.preview_item_indexes: dict[int, int] = {}
        self.open_variant_choice: ttk.Combobox | None = None
        self.wheel_pixel_remainder = 0.0
        self.preview_wheel_pixels = 0
        self.preview_wheel_job: str | None = None
        self.copy_popup_state: dict | None = None
        self.hover_zoom_enabled = tk.BooleanVar(root, value=True)
        self.list_hover_tile: ttk.Frame | None = None
        self.list_hover_job: str | None = None
        self.list_hover_ticket: threading.Event | None = None
        self.list_hover_window: tk.Toplevel | None = None
        self.list_hover_point = (0, 0)
        # Pending hover preview of an edition list row, and recent thumbnails.
        self.edition_hover_request: tuple[threading.Event, EditionPicker, int] | None = None
        self.edition_hover_thumbnails: OrderedDict[
            tuple[tuple[str, ...], tuple[int, int]], Image.Image
        ] = OrderedDict()
        # Thumbnails of the edition window's list, kept apart so scrolling it
        # does not evict the hover previews of the edition menus.
        self.gallery_thumbnails: OrderedDict[
            tuple[tuple[tuple[str, str], ...], tuple[int, int]], Image.Image
        ] = OrderedDict()
        self.api_logger = generator.ApiLogger(
            CACHE_DIR / "api.log", callback=lambda message: self.events.put(("log", message)))
        self.process: subprocess.Popen | None = None
        self.worker: threading.Thread | None = None
        self.last_pdf: Path | None = None
        self.rows: list[dict] = []
        self.card_items: list[dict] = []
        self.token_items: list[dict] = []
        self.preview_widgets: dict[tuple[str, int], tuple[list[ttk.Label], ttk.Combobox]] = {}
        self.preview_section_headers: list[tuple[int, str]] = []
        self.preview_layout_sections: list[dict] = []
        self.preview_positioned: list[tuple[str, dict]] = []
        self.preview_tops: list[int] = []
        self.preview_bottoms: list[int] = []
        self.preview_viewport_width = 0
        self.preview_tile_pool: list[ttk.Frame] = []
        self.preview_tile_states: dict[ttk.Frame, dict] = {}
        self.preview_active_tiles: dict[tuple[str, int], dict] = {}
        self.preview_sync_job: str | None = None
        self.preview_fit_job: str | None = None
        self.preview_search_job: str | None = None
        self.preview_content_width = 1
        self.photo_refs: dict[tuple[str, int, int], ImageTk.PhotoImage] = {}
        # Only decoded, screen-sized images are retained here. The PDF uses its own files.
        self.preview_photos: OrderedDict[
            tuple[str, int, int, str], tuple[bytes | Image.Image, ImageTk.PhotoImage]
        ] = OrderedDict()
        self.mana_photos: OrderedDict[tuple[tuple[str, ...], str], ImageTk.PhotoImage] = OrderedDict()
        self.prepared = False
        self.adding_cards = False
        self.prepared_include_tokens: bool = False
        self.prepared_languages: frozenset[str] = frozenset({"fr", "en"})
        self.preview_columns = tk.IntVar(value=6)
        self.grid_caption_fonts = {
            size: tkfont.Font(self.root, family="Segoe UI", size=size)
            for size in (9, 8, 7)
        }
        self.grid_caption_fit = lru_cache(maxsize=512)(self._measure_grid_caption)
        self.preview_layout = tk.StringVar(value="grid")
        self.preview_list_min_width = PREVIEW_LIST_MIN_WIDTH
        self.preview_type_buttons: dict[str, ttk.Button] = {}
        self.preview_type_images: dict[str, tuple[ImageTk.PhotoImage, ...]] = {}
        self.active_preview_types: set[str] = set()
        self.preview_review_items: set[int] | None = None
        self.preview_review_all = False
        self.preview_review_filters: tuple[str, set[str]] | None = None
        self.preview_search_text = tk.StringVar(value="")
        self.preview_search_text.trace_add("write", self._on_preview_search_changed)

        self.action_icons: dict[
            tuple[str, str, int], tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]
        ] = {}
        self.action_button_icons: WeakKeyDictionary[
            ttk.Button, tuple[str, str, int]
        ] = WeakKeyDictionary()
        self.action_hint_button: ttk.Button | None = None
        self.action_hint_job: str | None = None
        self.action_hint: tk.Toplevel | None = None
        for event in ("<Enter>", "<FocusIn>"):
            self.root.bind_class("DeckAction", event, self._schedule_action_hint)
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Unmap>", "<Destroy>"):
            self.root.bind_class("DeckAction", event, self._hide_action_hint)

        # Folded until opened; the choice is kept for the rest of the session.
        self.preview_toolbar_wrapped = False
        self.toolbar_layout_job: str | None = None
        self._build()
        for _ in range(PREVIEW_WORKERS):
            threading.Thread(target=self._preview_worker, daemon=True).start()
        for _ in range(2):
            threading.Thread(target=self._edition_worker, daemon=True).start()
        self.root.bind_all("<MouseWheel>", self._on_preview_mousewheel)
        self.root.bind_all("<Button-4>", self._on_preview_mousewheel)
        self.root.bind_all("<Button-5>", self._on_preview_mousewheel)
        for event in ("<Enter>", "<Motion>"):
            self.root.bind_class("DeckPreviewZoom", event, self._on_list_hover_motion)
        self.root.bind_class("DeckPreviewZoom", "<Leave>", self._hide_list_zoom)
        self.root.bind_class("DeckPreviewRow", "<ButtonPress>", self._hide_list_zoom)
        for event in ("<Down>", "<F4>", "<space>", "<Return>"):
            self.root.bind_class("DeckPreviewRow", event, self._hide_list_zoom)
        self.notebook.bind("<<NotebookTabChanged>>", self._hide_list_zoom, add="+")
        self.poll_job = self.root.after(100, self._poll_events)
        if session_path is not None and session_path.is_file():
            # Let the main window appear first, so the prompt opens above it.
            self.root.after(150, self._offer_session_resume, session_path)

    def _setup_styles(self):
        """Apply a restrained screen-only palette without touching PDF rendering."""
        self.ui_colors.update(THEME_PALETTES[self.palette, self.dark_mode])
        colors = self.ui_colors
        self.root.configure(background=colors["background"])
        for option, value in (
            ("*Toplevel.background", colors["background"]),
            ("*Canvas.background", colors["surface_alt"]),
            ("*TCombobox*Listbox.background", colors["surface"]),
            ("*TCombobox*Listbox.foreground", colors["text"]),
            ("*TCombobox*Listbox.selectBackground", colors["accent_soft"]),
            ("*TCombobox*Listbox.selectForeground", colors["text"]),
            ("*TCombobox*Listbox.font", ("Segoe UI", 9)),
        ):
            self.root.option_add(option, value)

        style = ttk.Style(self.root)
        theme = f"phyrexian-duplicator-{self.palette}-{'dark' if self.dark_mode else 'light'}"
        if theme not in style.theme_names():
            style.theme_create(theme, parent="clam")
        if style.theme_use() != theme:
            style.theme_use(theme)
        if theme in self.theme_images:
            return
        self.theme_images[theme] = []
        style.configure(
            ".", font=("Segoe UI", 10), background=colors["background"],
            foreground=colors["text"], fieldbackground=colors["surface"],
            selectbackground=colors["accent_soft"], selectforeground=colors["text"],
            insertcolor=colors["text"], arrowcolor=colors["text"],
            lightcolor=colors["border"], darkcolor=colors["border"], bordercolor=colors["border"],
        )
        style.configure(
            "Treeview", background=colors["surface"], fieldbackground=colors["surface"],
            foreground=colors["text"],
        )
        style.map(
            "Treeview", background=[("selected", colors["accent_soft"])],
            foreground=[("selected", colors["text"])],
        )
        style.configure("TFrame", background=colors["background"])
        style.configure("App.TFrame", background=colors["background"])
        style.configure("Surface.TFrame", background=colors["surface"])
        style.configure("Preview.TFrame", background=colors["surface"])
        style.configure(
            "Card.TFrame", background=colors["surface"], relief="solid",
            borderwidth=1, bordercolor=colors["border"],
        )
        style.configure(
            "Section.TFrame", background=colors["surface"], relief="solid",
            borderwidth=1, bordercolor=colors["border"],
        )
        style.configure("ListRow.TFrame", background=colors["surface"], relief="flat", borderwidth=0)
        style.configure(
            "TileAction.TButton", background=colors["surface"], borderwidth=0,
            relief="flat", padding=(3, 2),
        )
        style.map(
            "TileAction.TButton",
            background=[("active", colors["control_hover"]), ("disabled", colors["surface"])],
        )
        style.configure(
            "ListTitle.TButton", background=colors["surface"], borderwidth=0,
            relief="flat", padding=(3, 2), anchor="w", font=("Segoe UI", 10),
        )
        style.map(
            "ListTitle.TButton",
            background=[("active", colors["control_hover"]), ("disabled", colors["surface"])],
            foreground=[("disabled", colors["muted"]), ("active", colors["accent"])],
        )
        style.configure(
            "TileRemove.TButton", background=colors["surface"], borderwidth=0,
            relief="flat", padding=(3, 2),
        )
        style.map("TileRemove.TButton", background=[("active", colors["error_soft"])])
        # The edition window's removal: as tall as the footer buttons around it.
        style.configure(
            "CopyRemove.TButton", background=colors["surface"], bordercolor=colors["border"],
            borderwidth=1, relief="solid", padding=(10, 4),
        )
        style.map(
            "CopyRemove.TButton",
            background=[("pressed", colors["error_pressed"]), ("active", colors["error_soft"])],
            bordercolor=[("focus", colors["error"]), ("active", colors["error_border"])],
        )
        style.configure("Options.TFrame", background=colors["background"])
        style.configure("Status.TFrame", background=colors["background"])
        style.configure("TLabel", background=colors["background"], foreground=colors["text"])
        style.configure(
            "Heading.TLabel", background=colors["background"], foreground=colors["text"],
            font=("Segoe UI", 19, "bold"),
        )
        style.configure(
            "Surface.TLabel", background=colors["surface"], foreground=colors["text"]
        )
        style.configure(
            "SurfaceMuted.TLabel", background=colors["surface"], foreground=colors["muted"]
        )
        edition_color = "#" + "".join(
            f"{round(channel * 0.95):02x}" for channel in bytes.fromhex(colors["text"][1:])
        )
        style.configure(
            "GridEdition.TLabel", background=colors["surface"], foreground=edition_color,
            font=("Segoe UI", 9),
        )
        style.configure(
            "CardMuted.TLabel", background=colors["surface"], foreground=colors["muted"]
        )
        style.configure(
            "Muted.TLabel", background=colors["background"], foreground=colors["muted"]
        )
        style.configure(
            "Summary.TLabel", background=colors["background"], foreground=colors["muted"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "Status.TLabel", background=colors["background"], foreground=colors["muted"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "Card.TLabel", background=colors["surface"], foreground=colors["text"]
        )
        style.configure(
            "ListThumbnail.TLabel", background=colors["surface"], foreground=colors["text"],
            bordercolor=colors["border"], borderwidth=1, relief="solid", padding=0,
        )
        style.configure(
            "CardName.TLabel", background=colors["surface"], foreground=colors["text"],
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "SectionTitle.TLabel", background=colors["surface"],
            foreground=colors["text"], font=("Segoe UI", 10, "bold"),
        )
        # The same title straight on the page, as above the settings.
        style.configure(
            "PageTitle.TLabel", background=colors["background"],
            foreground=colors["text"], font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "TNotebook", background=colors["background"], borderwidth=0, tabmargins=(0, 0, 0, 0),
            bordercolor=colors["background"], lightcolor=colors["background"],
            darkcolor=colors["background"],
        )
        style.configure(
            "TNotebook.Tab", background=colors["background"], foreground=colors["muted"],
            padding=(14, 7), borderwidth=0, font=("Segoe UI", 10, "bold"),
            bordercolor=colors["background"], lightcolor=colors["background"],
            darkcolor=colors["background"],
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", colors["surface"]), ("active", colors["tab_hover"])],
            foreground=[("selected", colors["accent"]), ("active", colors["text"])],
        )
        style.configure(
            "TLabelframe", background=colors["surface"], foreground=colors["text"],
            bordercolor=colors["surface"], lightcolor=colors["surface"],
            darkcolor=colors["surface"], borderwidth=0, relief="flat", padding=10,
        )
        style.configure(
            "TLabelframe.Label", background=colors["surface"],
            foreground=colors["accent"], font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "PreviewTitle.TLabel", background=colors["surface"],
            foreground=colors["accent"], font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "TButton", background=colors["surface"], foreground=colors["text"],
            bordercolor=colors["border"], borderwidth=1, relief="solid",
            padding=(11, 7), font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "TButton",
            background=[("disabled", colors["disabled"]), ("pressed", colors["disabled"]),
                        ("active", colors["control_hover"])],
            foreground=[("disabled", colors["disabled_text"]), ("!disabled", colors["text"])],
        )
        style.configure(
            "Accent.TButton", background=colors["accent"], foreground=colors["on_accent"],
            bordercolor=colors["accent"], borderwidth=0, relief="flat",
            padding=(13, 8), font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("disabled", colors["disabled"]), ("pressed", colors["accent_pressed"]),
                        ("active", colors["accent_hover"])],
            foreground=[("disabled", colors["disabled_text"]), ("!disabled", colors["on_accent"])],
        )
        style.configure("Compact.Accent.TButton", font=("Segoe UI", 8, "bold"))
        style.configure("Settings.Quiet.TButton", padding=(7, 2))
        style.configure(
            "Quiet.TButton", background=colors["surface"], foreground=colors["accent"],
            bordercolor=colors["border"], borderwidth=1, relief="solid",
            padding=(8, 5), font=("Segoe UI", 8, "bold"),
        )
        style.map(
            "Quiet.TButton",
            background=[("disabled", colors["disabled"]), ("pressed", colors["accent_soft"]),
                        ("active", colors["accent_soft"])],
            foreground=[("disabled", colors["disabled_text"]), ("!disabled", colors["accent"])],
        )
        style.configure(
            "Remove.TButton", background=colors["error_soft"], foreground=colors["error"],
            bordercolor=colors["error_border"], padding=(8, 5),
        )
        style.map(
            "Remove.TButton",
            background=[("disabled", colors["disabled"]), ("pressed", colors["error_pressed"]),
                        ("active", colors["error_hover"])],
            foreground=[("disabled", colors["muted"]), ("!disabled", colors["error"])],
            bordercolor=[("focus", colors["error"])],
        )
        style.configure(
            "Quality.TButton", background=colors["warning_soft"], foreground=colors["warning"],
            bordercolor=colors["warning_border"], padding=(9, 6), font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Quality.TButton",
            background=[("disabled", colors["warning_disabled"]), ("pressed", colors["warning_pressed"]), ("active", colors["warning_hover"])],
            foreground=[("disabled", colors["muted"]), ("!disabled", colors["warning"])],
            bordercolor=[("focus", colors["warning"])],
        )
        # The PDF screen's main actions: larger than the other buttons.
        for large in ("Large.TButton", "Large.Accent.TButton", "Large.Quality.TButton"):
            style.configure(large, padding=(20, 12), font=("Segoe UI", 11, "bold"))
        style.configure("Columns.TFrame", background=colors["surface_alt"], padding=2)
        style.layout("Columns.TRadiobutton", style.layout("TButton"))
        style.configure(
            "Columns.TRadiobutton", background=colors["surface_alt"], foreground=colors["muted"],
            bordercolor=colors["surface_alt"], borderwidth=1, relief="flat",
            padding=(10, 4), font=("Segoe UI", 9, "bold"), anchor="center",
        )
        style.map(
            "Columns.TRadiobutton",
            background=[("pressed", colors["border"]), ("selected", colors["accent_soft"]),
                        ("active", colors["disabled"])],
            foreground=[("selected", colors["accent_pressed"]), ("!selected", colors["muted"])],
            bordercolor=[("focus", colors["accent"]), ("selected", colors["accent_soft"])],
        )
        style.configure(
            "PreviewType.TButton", background=colors["surface"],
            foreground=colors["muted"], borderwidth=0, relief="flat",
            padding=(7, 3), font=("Segoe UI", 8),
        )
        style.map(
            "PreviewType.TButton",
            background=[("!disabled", colors["surface"])],
            foreground=[("selected", colors["accent_pressed"]), ("!selected", colors["muted"])],
            focuscolor=[("focus", colors["accent"])],
        )
        style.configure(
            "PreviewFilter.TLabel", background=colors["surface"], foreground=colors["muted"],
            font=("Segoe UI", 9),
        )
        self._setup_selection_indicators(style)
        self._setup_switches(style)
        # Under the large card of the edition window: its edition, DPI and size.
        style.configure(
            "EditionInfo.TLabel", background=colors["background"], foreground=colors["text"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "TCheckbutton", background=colors["background"], foreground=colors["text"],
            padding=(2, 3),
        )
        style.map(
            "TCheckbutton", background=[("active", colors["background"])],
            foreground=[("disabled", colors["disabled_text"]), ("active", colors["accent"])],
        )
        style.configure(
            "Surface.TCheckbutton", background=colors["surface"], foreground=colors["text"],
            padding=(2, 3),
        )
        style.map("Surface.TCheckbutton", background=[("active", colors["surface"])])
        style.configure(
            "TRadiobutton", background=colors["surface"], foreground=colors["text"],
            padding=(2, 3),
        )
        style.map(
            "TRadiobutton", background=[("active", colors["surface"])],
            foreground=[("selected", colors["accent"]), ("active", colors["accent"])],
        )
        style.configure(
            "TEntry", fieldbackground=colors["surface"], foreground=colors["text"],
            insertcolor=colors["text"], bordercolor=colors["border"], padding=(9, 7),
        )
        style.map(
            "TEntry", bordercolor=[("focus", colors["accent"])],
            fieldbackground=[("disabled", colors["surface_alt"])],
        )
        # Room on the left for the cross that clears the search.
        style.configure("Searching.TEntry", padding=(9 + SEARCH_CLEAR_ICON_SIZE + 6, 7, 9, 7))
        style.configure(
            "SearchClear.TButton", background=colors["surface"], borderwidth=0,
            relief="flat", padding=1,
        )
        style.map(
            "SearchClear.TButton",
            background=[("active", colors["accent_soft"]), ("!active", colors["surface"])],
        )
        style.configure(
            "CardName.TEntry", fieldbackground=colors["surface"], foreground=colors["text"],
            bordercolor=colors["surface"], lightcolor=colors["surface"], darkcolor=colors["surface"],
            padding=(4, 5),
        )
        style.map(
            "CardName.TEntry",
            fieldbackground=[("readonly", colors["surface"]), ("disabled", colors["surface"])],
            foreground=[("readonly", colors["text"]), ("disabled", colors["muted"])],
            bordercolor=[("focus", colors["accent"]), ("readonly", colors["surface"])],
        )
        style.configure(
            "Quantity.TEntry", fieldbackground=colors["surface_alt"],
            padding=(4, 3), font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "TCombobox", fieldbackground=colors["surface"], foreground=colors["text"],
            background=colors["surface"], bordercolor=colors["border"], padding=(8, 7),
            arrowsize=14,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", colors["surface"]), ("disabled", colors["surface_alt"])],
            foreground=[("readonly", colors["text"]), ("disabled", colors["muted"])],
            bordercolor=[("focus", colors["accent"])],
        )
        style.configure(
            "Edition.TCombobox", fieldbackground=colors["surface_alt"], background=colors["surface_alt"],
            bordercolor=colors["border"], lightcolor=colors["surface_alt"], darkcolor=colors["surface_alt"],
            arrowcolor=colors["accent_pressed"], arrowsize=13, padding=(9, 6), font=("Segoe UI", 9),
        )
        style.map(
            "Edition.TCombobox",
            fieldbackground=[("disabled", colors["disabled"]), ("readonly", colors["surface_alt"])],
            background=[("active", colors["accent_soft"])],
            bordercolor=[("focus", colors["accent"]), ("active", colors["muted"])],
        )
        style.configure(
            "TSeparator", background=colors["border"],
        )
        style.configure(
            "Accent.Horizontal.TProgressbar", background=colors["accent"],
            troughcolor=colors["progress_track"], bordercolor=colors["progress_track"], lightcolor=colors["accent"],
            darkcolor=colors["accent"], thickness=8,
        )
        self._setup_scrollbars(style)

    def _setup_switches(self, style: ttk.Style) -> None:
        """« Switch.TCheckbutton »: a sliding switch instead of a tick box."""
        colors = self.ui_colors
        images = []
        for state in ("off", "off-active", "on", "on-active", "disabled-off", "disabled-on"):
            on = state.endswith("on") or state == "on-active"
            if state.startswith("disabled"):
                track, knob = colors["disabled"], colors["muted"]
            elif on:
                track = colors["accent_hover"] if state.endswith("active") else colors["accent"]
                knob = colors["on_accent"]
            else:
                track = colors["control_hover"] if state.endswith("active") else colors["surface_alt"]
                knob = colors["muted"]
            image = Image.new("RGBA", (114, 60))
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle(
                (3, 6, 105, 54), radius=24, fill=track,
                outline=track if on else colors["border"], width=4,
            )
            left = 63 if on else 15
            draw.ellipse((left, 15, left + 30, 45), fill=knob)
            images.append(ImageTk.PhotoImage(
                image.resize((38, 20), Image.Resampling.LANCZOS), master=self.root,
            ))
        self.theme_images[style.theme_use()].extend(images)
        off, off_active, on, on_active, disabled_off, disabled_on = images
        element = "Switch.Checkbutton.indicator"
        style.element_create(
            element, "image", off, ("disabled selected", disabled_on), ("disabled", disabled_off),
            ("selected active", on_active), ("selected", on), ("active", off_active),
        )
        style.layout("Switch.TCheckbutton", [("Checkbutton.padding", {
            "sticky": "nsew", "children": [
                (element, {"side": "left", "sticky": ""}),
                ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                    ("Checkbutton.label", {"sticky": "nsew"}),
                ]}),
            ],
        })])
        style.configure(
            "Switch.TCheckbutton", background=colors["background"], foreground=colors["text"],
            padding=(0, 2, 4, 2),
        )
        style.map(
            "Switch.TCheckbutton", background=[("active", colors["background"])],
            foreground=[("disabled", colors["disabled_text"]), ("active", colors["accent"])],
        )

    def _setup_selection_indicators(self, style: ttk.Style) -> None:
        """Draw themed indicators while retaining the native control bindings."""
        colors = self.ui_colors
        for control in ("Checkbutton", "Radiobutton"):
            images = []
            for state in ("idle", "active", "selected", "disabled", "disabled-selected"):
                disabled = state.startswith("disabled")
                selected = state.endswith("selected")
                if disabled:
                    fill, outline = colors["disabled"], colors["border"]
                elif selected:
                    fill = outline = colors["accent"]
                elif state == "active":
                    fill, outline = colors["accent_soft"], colors["accent"]
                else:
                    fill, outline = colors["surface"], colors["muted"]
                image = Image.new("RGBA", (66, 54))
                draw = ImageDraw.Draw(image)
                bounds = (3, 3, 48, 48)
                if control == "Checkbutton":
                    draw.rounded_rectangle(bounds, radius=11, fill=fill, outline=outline, width=4)
                    if selected:
                        ink = colors["muted"] if disabled else colors["on_accent"]
                        draw.line(((13, 26), (22, 35), (38, 17)), fill=ink, width=5, joint="curve")
                else:
                    draw.ellipse(bounds, fill=fill, outline=outline, width=4)
                    if selected:
                        draw.ellipse((17, 17, 34, 34), fill=colors["muted"] if disabled else colors["on_accent"])
                images.append(ImageTk.PhotoImage(
                    image.resize((22, 18), Image.Resampling.LANCZOS), master=self.root,
                ))
            self.theme_images[style.theme_use()].extend(images)
            idle, active, selected, disabled, disabled_selected = images
            element = f"Flat.{control}.indicator"
            style.element_create(
                element, "image", idle, ("disabled selected", disabled_selected),
                ("disabled", disabled), ("selected", selected), ("active", active), ("focus", active),
            )
            name = f"T{control}"
            style.layout(name, [(f"{control}.padding", {
                "sticky": "nsew", "children": [
                    (element, {"side": "left"}),
                    (f"{control}.focus", {"side": "left", "sticky": "w", "children": [
                        (f"{control}.label", {"sticky": "nsew"}),
                    ]}),
                ],
            })])

    def _setup_scrollbars(self, style: ttk.Style) -> None:
        """Keep native scrollbar bindings and style the thumb with fixed caps."""
        colors = self.ui_colors
        for orientation in ("Vertical", "Horizontal"):
            vertical = orientation == "Vertical"
            element = f"{orientation}.RoundedScrollbar.thumb"
            variants = []
            for color in (colors["scroll_thumb"], colors["muted"], colors["accent"]):
                image = Image.new("RGBA", (42, 72))
                ImageDraw.Draw(image).rounded_rectangle((9, 0, 32, 71), radius=12, fill=color)
                image = image.resize((14, 24), Image.Resampling.LANCZOS)
                if not vertical:
                    image = image.transpose(Image.Transpose.ROTATE_90)
                variants.append(ImageTk.PhotoImage(image, master=self.root))
            self.theme_images[style.theme_use()].extend(variants)
            normal, hover, pressed = variants
            style.element_create(
                element, "image", normal, ("pressed", pressed), ("active", hover),
                border=(0, 6, 0, 6) if vertical else (6, 0, 6, 0), sticky="nsew",
            )
            name = f"{orientation}.TScrollbar"
            style.configure(
                name, troughcolor=colors["surface_alt"], bordercolor=colors["surface_alt"],
                borderwidth=0, troughrelief="flat",
            )
            style.layout(name, [(f"{orientation}.Scrollbar.trough", {
                "sticky": "nsew", "children": [(element, {"sticky": "ns" if vertical else "ew"})],
            })])

    def _action_icon(
        self, icon: str, *, foreground: str | None = None, size: int = ACTION_ICON_SIZE,
    ) -> tuple[ImageTk.PhotoImage, str, ImageTk.PhotoImage]:
        foreground = foreground or self.ui_colors["accent_pressed"]
        key = icon, foreground, size
        images = self.action_icons.get(key)
        if images is None:
            images = (
                self._draw_action_icon(icon, foreground, size),
                self._draw_action_icon(icon, self.ui_colors["muted"], size, disabled=True),
            )
            self.action_icons[key] = images
        normal, disabled = images
        return normal, "disabled", disabled

    def _draw_action_icon(
        self, icon: str, color: str, size: int = ACTION_ICON_SIZE, *, disabled: bool = False,
    ) -> ImageTk.PhotoImage:
        if icon == "settings":
            # Eight broad teeth and an open hub, rendered at the display scale.
            image = Image.new("RGBA", (size * 4, size * 4))
            draw = ImageDraw.Draw(image)
            center = size * 2
            outline = []
            for tooth in range(8):
                for offset, radius in ((-15, .73), (-10, .96), (10, .96), (15, .73)):
                    angle = math.radians(tooth * 45 + offset)
                    outline.append((center * (1 + radius * math.cos(angle)),
                                    center * (1 + radius * math.sin(angle))))
            draw.polygon(outline, fill=color)
            draw.circle((center, center), center * .33, fill=(0, 0, 0, 0))
            return ImageTk.PhotoImage(
                image.resize((size, size), Image.Resampling.LANCZOS), master=self.root
            )
        if icon == "remove-card":
            # The cross takes the theme's error colour; greyed with the outline.
            cross = color if disabled else self.ui_colors["error"]
            image = draw_remove_card_icon(color, cross, size)
            return ImageTk.PhotoImage(image, master=self.root)
        image = Image.new("RGBA", (60, 60))
        draw = ImageDraw.Draw(image)
        for stroke in ACTION_ICON_STROKES[icon]:
            points = [((x + 2) * 3, (y + 2) * 3) for x, y in stroke]
            draw.line(points, fill=color, width=5, joint="curve")
        return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=self.root)

    def _icon_button(
        self, parent: tk.Misc, icon: str, *, text: str, command: Callable[[], object],
        style: str = "TButton", state: str = "normal", compound: str = "image",
        icon_size: int = ACTION_ICON_SIZE,
    ) -> ttk.Button:
        foreground_key = "on_accent" if style.endswith("Accent.TButton") else (
            "error" if style == "Remove.TButton"
            else "muted" if style == "TileRemove.TButton"
            else "text" if style == "CopyRemove.TButton" else "accent_pressed"
        )
        button = ttk.Button(
            parent, text=text, compound=compound, command=command, style=style, state=state,
        )
        self._set_action_icon(button, icon, foreground_key, icon_size)
        tags = button.bindtags()
        button.bindtags((tags[0], "DeckAction", *tags[1:]))
        return button

    def _set_action_icon(
        self, button: ttk.Button, icon: str, foreground: str = "accent_pressed",
        size: int = ACTION_ICON_SIZE,
    ) -> None:
        self.action_button_icons[button] = icon, foreground, size
        button.configure(
            image=self._action_icon(icon, foreground=self.ui_colors[foreground], size=size)
        )

    def _toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def _toggle_palette(self) -> None:
        self.palette = "classic" if self.palette == "phyrexian" else "phyrexian"
        self._apply_theme()

    def _apply_theme(self) -> None:
        self._hide_list_zoom()
        self._hide_action_hint()
        if isinstance(self.open_variant_choice, EditionPicker):
            self.open_variant_choice.dismiss()
        self._setup_styles()
        colors = self.ui_colors

        for widget, surface in ((self.deck_text, "surface"), (self.log, "surface_alt")):
            widget.configure(
                background=colors[surface], foreground=colors["text"],
                insertbackground=colors["accent"], selectbackground=colors["accent_soft"],
                selectforeground=colors["text"], highlightbackground=colors["border"],
                highlightcolor=colors["accent"],
            )
        self.preview_canvas.configure(
            background=colors["surface_alt"], highlightbackground=colors["border"],
            highlightcolor=colors["border"],
        )
        self.saved_decks_canvas.configure(background=colors["surface_alt"])
        self.preview_canvas.itemconfigure("section-heading", fill=colors["text"])
        self.preview_canvas.itemconfigure("section-divider", fill=colors["border"])

        self.action_icons.clear()
        for button, (icon, foreground, size) in list(self.action_button_icons.items()):
            if button.winfo_exists():
                self._set_action_icon(button, icon, foreground, size)
        self.preview_type_images.clear()
        for label, button in self.preview_type_buttons.items():
            button.configure(image=self._preview_type_image_spec(label))
        self.preview_all_types.configure(image=self._preview_type_image_spec(ALL_TYPES_LABEL))
        self.theme_button.configure(text=self._theme_button_text())
        self._set_action_icon(self.theme_button, self._theme_button_icon())
        self.palette_button.configure(text=self._palette_button_text())
        self.analysis_tab.apply_theme()
        for item in self.preview_active_tiles.values():
            self._refresh_dpi_capsule(item)

    def _theme_button_text(self) -> str:
        return "Mode clair" if self.dark_mode else "Mode sombre"

    def _theme_button_icon(self) -> str:
        return "sun" if self.dark_mode else "moon"

    def _palette_button_text(self) -> str:
        return "Mode classique" if self.palette == "phyrexian" else "Mode Phyrexian"

    def _schedule_action_hint(self, event: tk.Event) -> None:
        self._hide_action_hint()
        if isinstance(event.widget, ttk.Button) or hasattr(event.widget, "action_hint_text"):
            self.action_hint_button = event.widget
            self.action_hint_job = self.root.after(400, self._show_action_hint)

    def _hide_action_hint(self, event: tk.Event | None = None) -> None:
        if event is not None and event.widget is not self.action_hint_button:
            return
        if self.action_hint_job is not None:
            self.root.after_cancel(self.action_hint_job)
            self.action_hint_job = None
        if self.action_hint is not None:
            self.action_hint.destroy()
            self.action_hint = None
        self.action_hint_button = None

    def _show_action_hint(self) -> None:
        self.action_hint_job = None
        button = self.action_hint_button
        if button is None or not button.winfo_viewable():
            return
        parent = button.winfo_toplevel()
        hint = self.action_hint = tk.Toplevel(parent)
        hint.withdraw()
        hint.overrideredirect(True)
        frame = ttk.Frame(hint, padding=(7, 4), style="Section.TFrame")
        frame.pack()
        hint_text = getattr(button, "action_hint_text", None)
        if hint_text is None:
            hint_text = button.cget("text")
        if not hint_text:
            self._hide_action_hint()
            return
        left, top, right, bottom = monitor_work_area(parent)
        ttk.Label(frame, text=hint_text, style="Surface.TLabel",
                  wraplength=min(580, right - left - 20)).pack()
        hint.update_idletasks()
        x = max(left, min(button.winfo_rootx(), right - hint.winfo_reqwidth()))
        y = button.winfo_rooty() + button.winfo_height() + 5
        if y + hint.winfo_reqheight() > bottom:
            y = button.winfo_rooty() - hint.winfo_reqheight() - 5
        hint.geometry(f"+{x}+{max(top, y)}")
        hint.deiconify()
        hint.lift()

    @staticmethod
    def _notify_completion() -> None:
        """Play the Windows unlock sound independently of the desktop UI."""
        windows = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
        if not windows:
            return
        sound = Path(windows) / "Media" / "Windows Unlock.wav"
        try:
            import winsound

            winsound.PlaySound(str(sound), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        except (ImportError, RuntimeError):
            pass

    def _notify_completion_async(self) -> None:
        threading.Thread(target=self._notify_completion, daemon=True).start()

    def _start_progress(self, message: str, *, phase: str | None = None) -> None:
        if phase == "Préparation":
            self.progress_durations.clear()
        self.progress_phase = phase
        self.progress.stop()
        self.progress.configure(mode="indeterminate", maximum=100, value=0)
        self.progress.start(15)
        self.stop_preparation_button.grid()
        self.progress_started = time.monotonic()
        self.progress_second = -1
        self.status.set(message)
        self._refresh_progress_clock()

    def _set_progress(self, percent: float, message: str) -> None:
        if str(self.progress.cget("mode")) == "indeterminate":
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
        self.progress.configure(value=max(float(self.progress.cget("value")), percent))
        self.status.set(message)

    def _end_progress(self, message: str, *, success: bool) -> None:
        self._set_progress(100 if success else 0, message)
        if self.progress_phase is not None and self.progress_started is not None:
            seconds = int(time.monotonic() - self.progress_started)
            self.progress_durations[self.progress_phase] = self._format_duration(seconds)
        self.progress_started = None
        self.progress_phase = None
        self.stop_preparation_button.grid_remove()
        self.progress_clock.set(" · ".join(
            f"{phase} {duration}" for phase, duration in self.progress_durations.items()
        ))

    @staticmethod
    def _format_duration(seconds: int) -> str:
        minutes, remaining = divmod(seconds, 60)
        return f"{minutes} min {remaining:02d} s"

    def _refresh_progress_clock(self) -> None:
        if self.progress_started is None:
            return
        seconds = int(time.monotonic() - self.progress_started)
        if seconds != self.progress_second:
            self.progress_second = seconds
            self.progress_clock.set(f"Temps écoulé {self._format_duration(seconds)}")

    def _create_preview_face_widgets(
        self, container: ttk.Frame, face_count: int
    ) -> list[ttk.Label]:
        labels: list[ttk.Label] = []
        compact = self.preview_layout.get() == "list"
        for face_index in range(max(1, face_count)):
            label = ttk.Label(
                container, text="…" if compact else "Chargement de l’aperçu…",
                anchor="center", style="ListThumbnail.TLabel" if compact else "Card.TLabel",
            )
            if face_count > 1:
                container.columnconfigure(face_index, weight=1, uniform="card-faces")
                container.rowconfigure(0, weight=1)
                label.grid(row=0, column=face_index, padx=2)
            else:
                label.pack(fill="none" if compact else "x", expand=True)
            label.bind(
                "<Button-1>",
                lambda _event, tile=container.master: self._open_tile_copy_editions(tile),
            )
            if compact:
                self._tag_preview_row_widget(label)
                label.bindtags(("DeckPreviewZoom", *label.bindtags()))
            labels.append(label)
        return labels

    def _apply_face_mode_to_preview(self, item: dict) -> None:
        """Display only selected faces and size each image for the current mode."""
        labels = item.get("image_widgets", [])
        if len(labels) != 2:
            return
        mode = item.get("face_mode", "both")
        visible = [0, 1] if mode == "both" else [1 if mode == "face2" else 0]
        container = item["face_container"]
        for column, label in enumerate(labels):
            container.columnconfigure(column, weight=0, uniform="")
            if column not in visible:
                label.grid_remove()
        for target_column, face_index in enumerate(visible):
            labels[face_index].grid(row=0, column=target_column, padx=2)
            container.columnconfigure(target_column, weight=1, uniform="card-faces")
            self._paint_preview_face(item, face_index)

    def _update_face_mode_control(self, item: dict, face_count: int) -> None:
        """Show a two-face PDF choice only for double-faced printings."""
        choice = item.get("face_mode_widget")
        if face_count != 2:
            if choice is not None:
                choice.pack_forget()
            return
        compact = self.preview_layout.get() == "list"
        if compact:
            return  # The print-face selector lives in the edition dialog in list mode.
        labels = ("Les deux faces", "Face 1 uniquement", "Face 2 uniquement")
        modes = ("both", "face1", "face2")
        anchor = item["edition_bar"]
        if choice is None or not choice.winfo_exists():
            choice = ttk.Combobox(
                anchor.master, values=labels, state="readonly", width=30,
                style="Edition.TCombobox",
            )
            choice.bind(
                "<<ComboboxSelected>>",
                lambda _event, tile=item["tile"]: self._face_mode_for_tile(tile),
            )
            self._bind_preview_combobox_wheel(choice)
            item["face_mode_widget"] = choice
        mode = item.get("face_mode", "both")
        choice.current(modes.index(mode) if mode in modes else 0)
        if not choice.winfo_manager():
            choice.pack(fill="x", pady=(0, 5), before=anchor)

    def _face_mode_changed(self, kind: str, grid_index: int) -> None:
        item = self._item_for(kind, grid_index)
        choice = item.get("face_mode_widget")
        if choice is None:
            return
        selected = choice.current()
        item["face_mode"] = ("both", "face1", "face2")[selected] if selected >= 0 else "both"
        self._apply_face_mode_to_preview(item)
        self._queue_item_quality(item)

    def _build(self):
        # Light layout: a thin margin, so the tabs use almost the whole window.
        outer = ttk.Frame(self.root, padding=(8, 6, 8, 6), style="App.TFrame")
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=0, column=0, sticky="nsew")
        self.prep_tab = ttk.Frame(self.notebook, padding=(8, 8, 8, 6), style="App.TFrame")
        self.pdf_tab = ttk.Frame(self.notebook, padding=(8, 8, 8, 6), style="App.TFrame")
        self.decks_tab = ttk.Frame(self.notebook, padding=(8, 8, 8, 6), style="App.TFrame")
        self.log_tab = ttk.Frame(self.notebook, padding=(8, 8, 8, 6), style="App.TFrame")
        self.notebook.add(self.prep_tab, text="1. Préparation")
        self.notebook.add(self.pdf_tab, text="2. Génération du PDF")
        self.analysis_tab = DeckAnalysisTab(
            self.notebook, self.ui_colors, model=self._analysis_model(),
            deck_lines=lambda: deck_lines(self.card_items) if self.prepared else [],
            is_dark=lambda: self.dark_mode, on_apply=self._apply_analysis_changes,
        )
        self.notebook.add(self.analysis_tab, text="3. Analyser", padding=(8, 8, 8, 6))
        self.notebook.add(self.decks_tab, text="Gestion des decks")
        self.notebook.add(self.log_tab, text="Journal")
        self.folders_button = self._icon_button(
            outer, "settings", text="Dossiers de l’application",
            command=self._open_storage_settings, style="Settings.Quiet.TButton",
            icon_size=max(24, round(self.root.winfo_fpixels("18p"))),
        )
        self.folders_button.place(relx=1, x=-2, y=1, anchor="ne")
        self._build_preparation_tab()
        self._build_pdf_tab()
        self._build_saved_decks_tab()
        self._build_log_tab()
        self.notebook.bind("<<NotebookTabChanged>>", self._saved_decks_tab_changed, add="+")
        self.notebook.bind("<<NotebookTabChanged>>", self._analysis_tab_changed, add="+")
        self._refresh_cache_size()

        status = ttk.Frame(outer, style="Status.TFrame", padding=(2, 4, 2, 0))
        status.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        status.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(
            status, mode="determinate", maximum=100,
            style="Accent.Horizontal.TProgressbar",
        )
        self.progress.grid(row=1, column=0, columnspan=3, sticky="ew")
        self.stop_preparation_button = ttk.Button(
            status, text="Arrêter", command=self._stop_current_work, style="Quiet.TButton",
        )
        self.stop_preparation_button.grid(row=1, column=3, sticky="ew", padx=(8, 0))
        self.stop_preparation_button.grid_remove()
        # Both switches share an icon and a text width so they render at the same size.
        self.theme_button = self._icon_button(
            status, self._theme_button_icon(), text=self._theme_button_text(),
            command=self._toggle_theme, style="Quiet.TButton", compound="left",
        )
        self.theme_button.configure(width=THEME_SWITCH_WIDTH)
        self.theme_button.grid(row=0, column=3, sticky="e", padx=(8, 0), pady=(0, 4))
        self.palette_button = self._icon_button(
            status, "phyrexian", text=self._palette_button_text(), command=self._toggle_palette,
            style="Quiet.TButton", compound="left",
        )
        self.palette_button.configure(width=THEME_SWITCH_WIDTH)
        self.palette_button.grid(row=0, column=2, sticky="e", padx=(12, 0), pady=(0, 4))
        ttk.Label(status, textvariable=self.status, style="Status.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        ttk.Label(status, textvariable=self.progress_clock, style="Status.TLabel").grid(
            row=0, column=1, sticky="e", padx=(12, 0), pady=(0, 4)
        )

    def _build_preparation_tab(self):
        self.prep_tab.columnconfigure(0, weight=1)
        self.prep_tab.rowconfigure(1, weight=1)
        source_section = ttk.Frame(self.prep_tab, style="App.TFrame")
        source_section.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        source_section.columnconfigure(0, weight=1)
        source_heading = ttk.Frame(source_section, style="App.TFrame")
        source_heading.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        source_heading.columnconfigure(0, weight=1)
        # Expanded: section title. Folded: one-line summary of the next preparation.
        self.settings_title = ttk.Label(
            source_heading, text=SETTINGS_TITLE, style="PageTitle.TLabel"
        )
        self.settings_title.grid(row=0, column=0, sticky="w")
        settings_actions = ttk.Frame(source_heading, style="App.TFrame")
        settings_actions.grid(row=0, column=1, sticky="e")
        self.clear_cache_button = self._icon_button(
            settings_actions, "remove", text="Supprimer le cache", command=self._clear_cache,
            style="Quiet.TButton",
        )
        # Size of what the trash button deletes, measured off the UI thread.
        self.cache_size_label = ttk.Label(settings_actions, style="Muted.TLabel")
        self.cache_size_label.action_hint_text = "Taille du cache et des visuels des cartes"
        self.cache_size_label.bindtags(("DeckAction", *self.cache_size_label.bindtags()))
        self.save_deck_button = self._icon_button(
            settings_actions, "save", text="Enregistrer le deck", command=self._export_session,
            style="Quiet.TButton",
        )
        self.open_deck_button = self._icon_button(
            settings_actions, "folder-open", text="Ouvrir un deck", command=self._browse_session,
            style="Quiet.TButton",
        )
        self.settings_toggle_button = self._icon_button(
            settings_actions, "up",
            text="Masquer les paramètres",
            style="Quiet.TButton",
            command=lambda: self._set_settings_expanded(not self.settings_content.winfo_manager()),
        )
        for column, button in enumerate((
            self.clear_cache_button, self.cache_size_label, self.save_deck_button,
            self.open_deck_button, self.settings_toggle_button,
        )):
            button.grid(row=0, column=column, padx=(0 if column == 0 else 4, 0))
        self.cache_size_label.grid_configure(padx=(6, 10))
        self.settings_content = ttk.Frame(source_section, style="App.TFrame")
        self.settings_content.grid(row=1, column=0, sticky="ew")
        self.settings_content.columnconfigure(0, weight=1)
        source_fields = ttk.Frame(self.settings_content, padding=(10, 6), style="Surface.TFrame")
        source_fields.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        source_fields.columnconfigure(0, weight=1)
        choices = ttk.Frame(source_fields, style="Surface.TFrame")
        choices.grid(row=0, column=0, sticky="w", pady=(0, 4))
        ttk.Radiobutton(choices, text="Decklist à coller", value="decklist", variable=self.mode,
                        command=self._switch_source).pack(side="left", padx=(0, 18))
        ttk.Radiobutton(choices, text="URL du deck (Moxfield, Archidekt ou EDHREC)", value="moxfield", variable=self.mode,
                        command=self._switch_source).pack(side="left")
        self.deck_text = tk.Text(
            source_fields, height=5, wrap="none", undo=True, font=("Consolas", 10),
            background=self.ui_colors["surface"], foreground=self.ui_colors["text"],
            insertbackground=self.ui_colors["accent"],
            selectbackground=self.ui_colors["accent_soft"],
            selectforeground=self.ui_colors["text"], relief="flat", bd=0,
            highlightthickness=1, highlightbackground=self.ui_colors["border"],
            highlightcolor=self.ui_colors["accent"], padx=10, pady=8,
        )
        self.deck_text.grid(row=1, column=0, sticky="ew")
        self.decklist_example = ttk.Label(
            self.deck_text, text=DECKLIST_EXAMPLE, justify="left",
            style="SurfaceMuted.TLabel", font=("Consolas", 10),
        )
        self.decklist_example.bind("<Button-1>", self._focus_decklist)
        self.deck_text.bind("<<Modified>>", self._update_decklist_example)
        self._update_decklist_example()
        self.url_entry = ttk.Entry(source_fields, textvariable=self.moxfield_url)
        self.url_entry.grid(row=1, column=0, sticky="ew")
        self.url_entry.grid_remove()

        options = ttk.Frame(self.settings_content, style="Options.TFrame")
        options.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Checkbutton(
            options, text="Prévisualiser et inclure les tokens associés",
            variable=self.include_tokens,
        ).pack(side="left")
        ttk.Label(options, text="Langues :").pack(side="left", padx=(18, 5))
        ttk.Checkbutton(options, text="Français", variable=self.language_fr,
                        command=lambda: self._language_filter_changed(self.language_fr)).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(options, text="Anglais", variable=self.language_en,
                        command=lambda: self._language_filter_changed(self.language_en)).pack(side="left")
        self._icon_button(
            options, "import", text="Charger un fichier…", command=self._load_deck_file,
            style="TButton",
        ).pack(side="right", padx=(8, 0))
        self.prepare_button = self._icon_button(
            options, "prepare", text="Préparer les visuels", command=self.prepare,
            style="Compact.Accent.TButton", compound="left",
        )
        self.prepare_button.pack(side="right")
        for variable in (self.mode, self.include_tokens, self.language_fr, self.language_en):
            variable.trace_add("write", lambda *_args: self._refresh_settings_title())

        preview_frame = ttk.LabelFrame(self.prep_tab, padding=(6, 2, 6, 4), style="TLabelframe")
        preview_frame.grid(row=1, column=0, sticky="nsew")
        preview_frame.rowconfigure(2, weight=1)
        preview_frame.columnconfigure(0, weight=1)
        # The frame's title line also carries the deck statistics and the
        # background edition activity, instead of two rows of their own.
        preview_heading = ttk.Frame(preview_frame, style="Surface.TFrame")
        ttk.Label(
            preview_heading, text="Aperçu des cartes et des impressions",
            style="PreviewTitle.TLabel",
        ).pack(side="left")
        self.preview_summary = ttk.Label(
            preview_heading, text="Aucun deck préparé.", style="SurfaceMuted.TLabel"
        )
        self.preview_summary.pack(side="left", padx=(12, 0))
        # A narrow window clips the title line: the hint gives the full text.
        # None: the hint repeats whatever the summary currently says.
        self.preview_summary.action_hint_text = None
        self.preview_summary.bindtags(("DeckAction", *self.preview_summary.bindtags()))
        self.edition_activity = tk.StringVar(value="")
        ttk.Label(
            preview_heading, textvariable=self.edition_activity, style="SurfaceMuted.TLabel"
        ).pack(side="left", padx=(12, 0))
        preview_frame.configure(labelwidget=preview_heading)

        self.preview_toolbar = preview_toolbar = ttk.Frame(preview_frame, style="Surface.TFrame")
        preview_toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        preview_toolbar.columnconfigure(2, weight=1)
        add_actions = ttk.Frame(preview_toolbar, style="Surface.TFrame")
        add_actions.grid(row=0, column=0, sticky="w")
        self.add_cards_button = self._icon_button(
            add_actions, "plus", text="Ajouter des cartes", style="Quiet.TButton",
            command=self._open_add_cards, state="disabled", compound="left",
        )
        self.add_cards_button.pack(side="left")
        self.custom_card_button = self._icon_button(
            add_actions, "stars", text="Carte personnalisée", style="Quiet.TButton",
            command=lambda: self._add_custom_card(self.root), compound="left",
        )
        self.custom_card_button.pack(side="left", padx=(6, 0))
        self.preview_review_exit = self._icon_button(
            preview_toolbar, "back", text="Quitter la vue qualité",
            command=self._leave_preview_review, style="Quiet.TButton", compound="left",
        )
        self.preview_review_exit.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.preview_review_exit.grid_remove()
        search_bar = ttk.Frame(preview_toolbar, style="Surface.TFrame")
        search_bar.grid(row=0, column=2, sticky="ew", padx=(10, 0))
        search_bar.columnconfigure(1, weight=1)
        ttk.Label(search_bar, text="Rechercher :", style="SurfaceMuted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.preview_search_entry = ttk.Entry(
            search_bar, textvariable=self.preview_search_text, width=16
        )
        self.preview_search_entry.grid(row=0, column=1, sticky="ew")
        self.preview_search_result = tk.StringVar(value="Aucun visuel chargé")
        ttk.Label(
            search_bar, textvariable=self.preview_search_result, style="SurfaceMuted.TLabel"
        ).grid(row=0, column=2, sticky="e", padx=(8, 4))
        # A small cross inside the field, on its left, while a search is typed.
        self.preview_search_clear = self._icon_button(
            search_bar, "close", text="Effacer la recherche", style="SearchClear.TButton",
            command=self._clear_preview_search, icon_size=SEARCH_CLEAR_ICON_SIZE,
        )
        self._sync_preview_search_clear()
        self.preview_display_controls = display_controls = ttk.Frame(
            preview_toolbar, style="Surface.TFrame"
        )
        display_controls.grid(row=0, column=4, sticky="e", padx=(10, 0))
        ttk.Label(display_controls, text="Affichage :", style="SurfaceMuted.TLabel").pack(
            side="left", padx=(0, 7)
        )
        self.preview_layout_segments = ttk.Frame(display_controls, style="Columns.TFrame")
        self.preview_layout_segments.pack(side="left")
        for value, label in (("grid", "Grille"), ("list", "Liste")):
            ttk.Radiobutton(
                self.preview_layout_segments, text=label, value=value,
                variable=self.preview_layout, command=self._preview_layout_changed,
                style="Columns.TRadiobutton",
            ).pack(side="left")
        self.preview_columns_control = columns_control = ttk.Frame(
            display_controls, style="Surface.TFrame"
        )
        columns_control.pack(side="left", padx=(12, 0))
        ttk.Label(columns_control, text="Cartes par ligne :", style="SurfaceMuted.TLabel").pack(
            side="left", padx=(0, 7)
        )
        self.preview_column_segments = ttk.Frame(columns_control, style="Columns.TFrame")
        self.preview_column_segments.pack(side="left")
        for column_count in (3, 4, 5, 6, 7, 8):
            ttk.Radiobutton(
                self.preview_column_segments, text=str(column_count), value=column_count,
                variable=self.preview_columns, command=self._preview_columns_changed,
                style="Columns.TRadiobutton",
            ).pack(side="left")
        self.list_hover_toggle = ttk.Checkbutton(
            display_controls, text="Agrandir au survol", variable=self.hover_zoom_enabled,
            command=self._hide_list_zoom,
        )
        preview_toolbar.bind("<Configure>", self._layout_preview_toolbar)

        # The filters stay in view: they are part of reading the deck.
        self.preview_filter_panel = filter_panel = ttk.Frame(preview_frame, style="Surface.TFrame")
        filter_panel.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        filter_panel.columnconfigure(0, weight=1)
        self.preview_filters = ttk.Frame(filter_panel, style="Preview.TFrame", padding=(7, 2))
        self.preview_filters.grid(row=0, column=0, sticky="ew")
        self.preview_filters.columnconfigure(1, weight=1)
        ttk.Label(
            self.preview_filters, text="Types de carte", style="PreviewFilter.TLabel",
        ).grid(row=0, column=0, sticky="nw", padx=(0, 9), pady=(3, 0))
        self.preview_tag_bar = ttk.Frame(self.preview_filters, style="Preview.TFrame")
        self.preview_tag_bar.grid(row=0, column=1, sticky="ew")
        self.preview_tag_bar.bind("<Configure>", self._layout_preview_type_tags)
        self.preview_all_types = ttk.Button(
            self.preview_tag_bar, style="PreviewType.TButton",
            compound="image", image=self._preview_type_image_spec(ALL_TYPES_LABEL),
            command=self._toggle_all_preview_types,
        )
        self.preview_all_types.action_hint_text = ALL_TYPES_LABEL
        self.preview_all_types.bindtags(("DeckAction", *self.preview_all_types.bindtags()))
        self.preview_type_hint = ttk.Label(
            self.preview_tag_bar, text="Les filtres apparaissent après la préparation.",
            style="PreviewFilter.TLabel",
        )
        self.preview_type_hint.grid(row=0, column=0, sticky="w", pady=4)
        format_bar = ttk.Frame(filter_panel, style="Surface.TFrame")
        format_bar.grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.edition_filters = [tk.BooleanVar(value=False) for _ in range(3)]
        self.edition_languages = {
            lang: tk.BooleanVar(master=self.root, value=True) for lang in ("fr", "en")
        }
        self._add_edition_filters(format_bar, surface=True)
        self.extension_picker = self._extension_picker(
            format_bar, self._apply_deck_extension, surface=True
        )
        self.preview_canvas_host = ttk.Frame(preview_frame, style="App.TFrame")
        self.preview_canvas_host.grid(row=2, column=0, sticky="nsew")
        self.preview_canvas_host.rowconfigure(0, weight=1)
        self.preview_canvas_host.columnconfigure(0, weight=1)
        self.preview_canvas = tk.Canvas(
            self.preview_canvas_host, background=self.ui_colors["surface_alt"],
            highlightthickness=0, highlightbackground=self.ui_colors["border"],
            highlightcolor=self.ui_colors["border"], bd=0, yscrollincrement=1,
        )
        self.preview_scrollbar = ttk.Scrollbar(
            preview_frame, orient="vertical", command=self.preview_canvas.yview
        )
        self.preview_canvas.configure(yscrollcommand=self._on_preview_yview)
        self.preview_canvas.grid(row=0, column=0, sticky="nsew")
        self.preview_scrollbar.grid(row=2, column=1, sticky="ns")
        self.preview_horizontal_scrollbar = ttk.Scrollbar(
            preview_frame, orient="horizontal", command=self.preview_canvas.xview
        )
        self.preview_xscroll_view: tuple[str, str] | None = None
        self.preview_canvas.configure(xscrollcommand=self._on_preview_xview)
        self.preview_horizontal_scrollbar.grid(
            row=3, column=0, sticky="ew"
        )
        self.preview_horizontal_scrollbar.grid_remove()
        # Card windows stay virtualized inside the canvas. The sticky heading
        # is a sibling overlay, so embedded card widgets cannot cover it.
        self.preview_grid = self.preview_canvas
        self.preview_tile_windows: dict[ttk.Frame, int] = {}
        self.preview_sticky_frame = ttk.Frame(
            self.preview_canvas_host, padding=(8, 6), style="Section.TFrame"
        )
        self.preview_sticky_label = ttk.Label(
            self.preview_sticky_frame,
            font=("Segoe UI", 10, "bold"),
            style="SectionTitle.TLabel",
            anchor="w",
        )
        self.preview_sticky_label.pack(fill="x")
        self.preview_sticky_frame.place_forget()
        self.preview_canvas.bind("<Configure>", self._resize_preview_canvas)
        self.continue_button = self._icon_button(
            self.prep_tab, "next", text="Continuer vers la génération PDF",
            command=self._continue_to_pdf, state="disabled",
            style="Compact.Accent.TButton", compound="left",
        )
        self.continue_button.grid(row=2, column=0, sticky="e", pady=(8, 0))

    @staticmethod
    def _normalize_preview_search(value: object) -> str:
        decomposed = unicodedata.normalize("NFKD", str(value).casefold())
        without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
        return " ".join(re.findall(r"\w+", without_accents, flags=re.UNICODE))

    def _refresh_item_search_cache(self, item: dict) -> None:
        names = [item.get("name", ""), item.get("input_name", "")]
        for printing in item.get("candidates") or []:
            if not isinstance(printing, dict):
                continue
            names.extend(
                printing.get(field, "")
                for field in (
                    "name", "printed_name", "printedName", "oracleName",
                    "oracle_name", "instanceName",
                )
            )
            for face in printing.get("card_faces") or []:
                if isinstance(face, dict):
                    names.extend(
                        face.get(field, "")
                        for field in ("name", "printed_name", "printedName")
                    )
        item["normalized_search_names"] = tuple(
            self._normalize_preview_search(name) for name in names if name
        )

    def _preview_item_matches(self, item: dict, query: str) -> bool:
        if not query:
            return True
        normalized = item.get("normalized_search_names")
        if normalized is None:
            self._refresh_item_search_cache(item)
            normalized = item["normalized_search_names"]
        return any(query in name for name in normalized)

    def _sync_preview_search_clear(self) -> None:
        """Show the cross, and leave room for it in the field, only while searching."""
        entry, clear = self.preview_search_entry, self.preview_search_clear
        searching = bool(self.preview_search_text.get())
        if searching and not clear.winfo_manager():
            entry.configure(style="Searching.TEntry")
            clear.place(in_=entry, x=5, rely=0.5, anchor="w")
        elif not searching and clear.winfo_manager():
            clear.place_forget()
            entry.configure(style="TEntry")

    def _clear_preview_search(self) -> None:
        self.preview_search_text.set("")
        self.preview_search_entry.focus_set()

    def _on_preview_search_changed(self, *_args) -> None:
        if hasattr(self, "preview_search_clear"):
            self._sync_preview_search_clear()
        if not hasattr(self, "preview_canvas") or not self.preview_canvas.winfo_exists():
            return
        if self.preview_search_job is not None:
            self.root.after_cancel(self.preview_search_job)
        self.preview_search_job = self.root.after(100, self._apply_preview_search)

    def _apply_preview_search(self) -> None:
        if self.preview_search_job is not None:
            self.root.after_cancel(self.preview_search_job)
            self.preview_search_job = None
        if not self.preview_canvas.winfo_exists():
            return
        self.preview_canvas.yview_moveto(0)
        self._relayout_preview_grid()

    def _preview_type_badges(self, label: str) -> tuple[ImageTk.PhotoImage, ...]:
        if label in self.preview_type_images:
            return self.preview_type_images[label]
        colors = self.ui_colors
        scale = 3
        width, height = 48, 23
        icon_x, icon_y = (width - 16) / 2, (height - 16) / 2
        badges = []
        for background, ink in (
            (None, colors["muted"]),
            (colors["accent_soft"], colors["accent_pressed"]),
            (colors["disabled"], colors["text"]),
        ):
            image = Image.new("RGBA", (width * scale, height * scale))
            draw = ImageDraw.Draw(image)
            if background:
                draw.rounded_rectangle(
                    (0, 0, width * scale - 1, height * scale - 1),
                    radius=height * scale // 2, fill=background,
                )
            for stroke in PREVIEW_TYPE_ICONS[label]:
                points = [((x + icon_x) * scale, (y + icon_y) * scale) for x, y in stroke]
                draw.line(points, fill=ink, width=5, joint="curve")
            badges.append(ImageTk.PhotoImage(
                image.resize((width, height), Image.Resampling.LANCZOS), master=self.root
            ))
        self.preview_type_images[label] = tuple(badges)
        return self.preview_type_images[label]

    def _preview_type_image_spec(self, label: str) -> tuple[ImageTk.PhotoImage | str, ...]:
        inactive, active, hover = self._preview_type_badges(label)
        return inactive, "selected", active, "active", hover, "focus", hover

    def _sync_preview_type_tags(self, labels: list[str]) -> None:
        buttons = self.preview_type_buttons
        if list(buttons) != labels:
            for label in buttons.keys() - set(labels):
                buttons.pop(label).destroy()
            for label in labels:
                if label not in buttons:
                    buttons[label] = ttk.Button(
                        self.preview_tag_bar, text=label, style="PreviewType.TButton", compound="left",
                        image=self._preview_type_image_spec(label),
                        command=lambda label=label: self._toggle_preview_type(label),
                    )
            self.preview_type_buttons = {label: buttons[label] for label in labels}
            self._layout_preview_type_tags()

        for label, button in self.preview_type_buttons.items():
            button.state(("selected",) if label in self.active_preview_types else ("!selected",))
        # The clear-filters button only appears, first, while a type narrows the grid.
        if bool(self.active_preview_types) != bool(self.preview_all_types.winfo_manager()):
            self._layout_preview_type_tags()
        if self.preview_review_items is None:
            self.preview_review_exit.grid_remove()
        else:
            self.preview_review_exit.grid()

    def _layout_preview_type_tags(self, _event=None) -> None:
        if not self.preview_type_buttons:
            self.preview_all_types.place_forget()
            self.preview_type_hint.grid()
            self.preview_tag_bar.configure(height=0)
            return

        # Reserve a full row before the first Configure event so place-managed
        # buttons are visible even when the deck arrives before the window maps.
        self.preview_type_hint.grid_remove()
        width = self.preview_tag_bar.winfo_width()
        if width <= 1:
            width = max(240, self.preview_filters.winfo_width() - 120)
        x = y = height = 0
        buttons = list(self.preview_type_buttons.values())
        if self.active_preview_types:
            buttons.insert(0, self.preview_all_types)
        else:
            self.preview_all_types.place_forget()
        for button in buttons:
            requested = button.winfo_reqwidth()
            if x and x + requested > width:
                y += height + 4
                x = height = 0
            button.place(x=x, y=y)
            x += requested + 6
            height = max(height, button.winfo_reqheight())
        if self.preview_tag_bar.winfo_pixels(str(self.preview_tag_bar.cget("height"))) != y + height:
            self.preview_tag_bar.configure(height=y + height)

    def _toggle_all_preview_types(self) -> None:
        self.active_preview_types.clear()
        self._apply_preview_search()

    def _toggle_preview_type(self, label: str) -> None:
        """Add or remove one type: the grid shows the cards of every selected type."""
        self.active_preview_types ^= {label}
        self._apply_preview_search()

    def _show_preview_review(self, items: list[dict], *, update_findings: bool) -> None:
        if not items:
            return
        if self.preview_review_filters is None:
            self.preview_review_filters = self.preview_search_text.get(), self.active_preview_types.copy()
        self.preview_review_all = update_findings
        self.preview_review_items = {id(item) for item in items}
        self.active_preview_types.clear()
        self.preview_search_text.set("")
        self._close_quality_details()
        self.notebook.select(self.prep_tab)
        self._apply_preview_search()

    def _leave_preview_review(self) -> None:
        previous = self.preview_review_filters
        if previous is None:
            return
        query, self.active_preview_types = previous
        self.preview_review_filters = None
        self.preview_review_items = None
        self.preview_review_all = False
        self.preview_search_text.set(query)
        self._apply_preview_search()

    def _continue_to_pdf(self) -> None:
        self._leave_preview_review()
        self.notebook.select(self.pdf_tab)

    def _schedule_toolbar_layout(self) -> None:
        """Lay the toolbar out once Tk has measured the labels that just changed."""
        if self.toolbar_layout_job is None:
            self.toolbar_layout_job = self.root.after_idle(self._run_toolbar_layout)

    def _run_toolbar_layout(self) -> None:
        self.toolbar_layout_job = None
        self._layout_preview_toolbar()

    def _preview_toolbar_needed_width(self) -> int:
        """Width the tools and the display settings need on a single line."""
        display = self.preview_display_controls
        return display.winfo_reqwidth() + sum(
            child.winfo_reqwidth() + 10
            for child in self.preview_toolbar.grid_slaves(row=0)
            if child is not display
        ) + 10

    def _layout_preview_toolbar(self, _event: tk.Event | None = None) -> None:
        """Move the display settings under the tools when one line is too narrow."""
        toolbar = self.preview_toolbar
        width = toolbar.winfo_width()
        if width <= 1:
            return
        display = self.preview_display_controls
        wrap = width < self._preview_toolbar_needed_width()
        if wrap == self.preview_toolbar_wrapped:
            return
        self.preview_toolbar_wrapped = wrap
        if wrap:
            display.grid_configure(row=1, column=0, columnspan=5, sticky="w", padx=0, pady=0)
        else:
            display.grid_configure(row=0, column=4, columnspan=1, sticky="e", padx=(10, 0), pady=0)

    def _preview_layout_changed(self) -> None:
        self._cancel_preview_wheel()
        self._hide_list_zoom()
        anchor, offset = self._preview_scroll_anchor()
        if anchor is not None and offset > 0:
            offset /= anchor["virtual_rect"][3]
        else:
            offset = 0.0
        if isinstance(self.open_variant_choice, EditionPicker):
            self.open_variant_choice.dismiss()
        for key, item in list(self.preview_active_tiles.items()):
            self._release_preview_tile(key, item)
        for tile in self.preview_tile_pool:
            self.preview_canvas.delete(self.preview_tile_windows.pop(tile))
            self.preview_tile_states.pop(tile)
            tile.destroy()
        self.preview_tile_pool.clear()
        for section in self.preview_layout_sections:
            for _, item in section["entries"]:
                item.pop("virtual_height", None)
        if self.preview_layout.get() == "list":
            self.preview_columns_control.pack_forget()
            self.list_hover_toggle.pack(side="left", padx=(12, 0))
        else:
            self.list_hover_toggle.pack_forget()
            self.preview_columns_control.pack(side="left", padx=(12, 0))
        self._relayout_preview_grid()
        if anchor is not None:
            _, y, _, height = anchor["virtual_rect"]
            self.preview_canvas.yview_moveto((y + offset * height) / self.preview_content_height)

    def _preview_layout_metrics(self) -> tuple[int, int, int]:
        """Return the column count, minimum column width and row estimate."""
        if self.preview_layout.get() == "list":
            return 2, self.preview_list_min_width, PREVIEW_LIST_ROW_ESTIMATE
        columns = max(1, int(self.preview_columns.get()))
        minimum_width = (
            PREVIEW_DENSE_CARD_MIN_WIDTH if columns >= 7 else PREVIEW_CARD_MIN_WIDTH
        )
        return columns, minimum_width, PREVIEW_ROW_ESTIMATE

    def _preview_columns_changed(self) -> None:
        if self.preview_canvas.winfo_exists():
            self._relayout_preview_grid()

    def _estimated_tile_height(self, item: dict) -> int:
        if self.preview_layout.get() == "list":
            return max(PREVIEW_LIST_ROW_ESTIMATE, int(item.get("virtual_height", 0)))
        face_count = len(list(generator.image_candidates(item.get("selected") or {})))
        # The grid's face selector is the only extra row for double-faced cards.
        height = PREVIEW_ROW_ESTIMATE + (32 if face_count == 2 else 0)
        return max(int(item.get("virtual_height", 0)), height)

    def _relayout_preview_grid(self) -> None:
        """Lay out a lightweight virtual canvas, without visiting offscreen cards."""
        query = self._normalize_preview_search(self.preview_search_text.get())
        total_entries = 0
        visible_entries = 0
        present_types = []
        review_items = self.preview_review_items
        width = max(1, int(self.preview_canvas.winfo_width()))
        viewport_content_width = max(1, width - 12)
        column_count, minimum_width, row_estimate = self._preview_layout_metrics()
        column_width = max(minimum_width, viewport_content_width / column_count)
        content_width = max(1, int(round(column_width * column_count)))
        self.preview_content_width = content_width
        in_list = self.preview_layout.get() == "list"
        inset, gap = (2, 4) if not in_list and column_count >= 7 else (4, 10)
        row_gap = 2 if in_list else 10
        heading_height = 34 if in_list else 46
        y = 10
        self.preview_positioned.clear()
        self.preview_tops.clear()
        self.preview_bottoms.clear()

        for index, section in enumerate(self.preview_layout_sections):
            entries = [(kind, item) for kind, item in section["entries"]
                       if preview_quantity_visible(item)]
            total_entries += len(entries)
            count = sum(item["quantity"] for _, item in entries)
            label = section["label"]
            if entries:
                present_types.append(label)
            title = preview_section_heading(label, count)
            if title != section["title"]:
                section["title"] = title
                heading = section["heading"]
                self.preview_canvas.itemconfigure(heading, text=title)
                self.preview_section_headers[index] = (heading, title)
            matching = []
            if not self.active_preview_types or label in self.active_preview_types:
                matching = [
                    (kind, item) for kind, item in entries
                    if (review_items is None or id(item) in review_items)
                    and self._preview_item_matches(item, query)
                ]
            section["matching"] = matching
            section["visible"] = bool(matching)
            if not matching:
                self.preview_canvas.itemconfigure(section["heading"], state="hidden")
                self.preview_canvas.itemconfigure(section["separator"], state="hidden")
                section["y"] = None
                continue

            visible_entries += len(matching)
            section["y"] = y
            heading = section["heading"]
            self.preview_canvas.coords(heading, 12, y + 16)
            self.preview_canvas.itemconfigure(heading, state="normal")
            separator = section["separator"]
            self.preview_canvas.coords(
                separator, 5, y + heading_height - 8, content_width + 5, y + heading_height - 8
            )
            self.preview_canvas.itemconfigure(separator, state="normal")
            y += heading_height

            row_entries: list[tuple[str, dict, int, int]] = []
            row_height = 0
            column = 0

            def finish_row() -> None:
                nonlocal y, row_entries, row_height, column
                if not row_entries:
                    return
                height = max(row_estimate, row_height)
                for row_kind, row_item, row_column, span in row_entries:
                    row_item["virtual_rect"] = (
                        int(round(row_column * column_width + inset)),
                        y,
                        max(1, int(round(span * column_width - gap))),
                        height,
                    )
                    self.preview_positioned.append((row_kind, row_item))
                    self.preview_tops.append(y)
                    self.preview_bottoms.append(y + height)
                y += height + row_gap
                row_entries = []
                row_height = 0
                column = 0

            for kind, item in matching:
                span = 1
                if not in_list and column_count > 1:
                    face_count = len(list(generator.image_candidates(item.get("selected") or {})))
                    if face_count == 2:
                        span = 2
                if column + span > column_count:
                    finish_row()
                row_entries.append((kind, item, column, span))
                item["virtual_height"] = max(
                    int(item.get("virtual_height", 0)), self._estimated_tile_height(item)
                )
                row_height = max(row_height, int(item["virtual_height"]))
                item["tile_columnspan"] = span
                column += span
                if column == column_count:
                    finish_row()
            finish_row()
            y += 6

        self.preview_content_height = max(y, 1)
        self.preview_canvas.configure(
            scrollregion=(0, 0, content_width, self.preview_content_height)
        )
        if content_width > viewport_content_width:
            self.preview_horizontal_scrollbar.grid()
        else:
            self.preview_horizontal_scrollbar.grid_remove()
            self.preview_canvas.xview_moveto(0)
        self._sync_preview_type_tags(present_types)
        filtered = bool(query or self.active_preview_types or review_items is not None)
        if self.preview_review_all and not review_items:
            summary = "Aucun visuel à vérifier"
        elif filtered:
            summary = f"{visible_entries} / {total_entries} visuels" if visible_entries else "Aucun résultat"
            if review_items is not None and visible_entries:
                summary += " · Vue qualité"
        else:
            summary = f"{total_entries} visuels chargés"
        self.preview_search_result.set(summary)
        self._schedule_toolbar_layout()
        self._update_copy_navigation()
        self._schedule_virtual_tile_sync()
        self._update_sticky_preview_heading()

    def _refresh_preview_scrollregion(self, _event=None):
        self.preview_canvas.configure(
            scrollregion=(0, 0, max(1, getattr(
                              self, "preview_content_width",
                              self.preview_canvas.winfo_width())),
                          max(1, getattr(self, "preview_content_height", 1)))
        )
        self._schedule_virtual_tile_sync()

    def _resize_preview_canvas(self, event):
        if event.width != self.preview_viewport_width:
            self.preview_viewport_width = event.width
            self._relayout_preview_grid()
        else:
            self._schedule_virtual_tile_sync()

    def _on_preview_yview(self, first: str, last: str):
        self._hide_list_zoom()
        self.preview_scrollbar.set(first, last)
        self._update_sticky_preview_heading()
        self._schedule_virtual_tile_sync()

    def _on_preview_xview(self, first: str, last: str) -> None:
        # The canvas reports both views after every vertical scroll; redrawing
        # the horizontal scrollbar's stretched thumb image costs milliseconds.
        if (first, last) != self.preview_xscroll_view:
            self.preview_xscroll_view = first, last
            self.preview_horizontal_scrollbar.set(first, last)

    def _update_sticky_preview_heading(self):
        if not self.preview_section_headers or not self.preview_canvas.winfo_exists():
            self.preview_sticky_frame.place_forget()
            return
        scroll_top = int(round(float(self.preview_canvas.canvasy(0))))
        if scroll_top <= 0:
            self.preview_sticky_frame.place_forget()
            return
        headings = [
            (int(section["y"]), section["title"])
            for section in self.preview_layout_sections
            if section.get("visible") and section.get("y") is not None
        ]
        title = preview_sticky_title(headings, scroll_top)
        if title is None:
            self.preview_sticky_frame.place_forget()
            return
        if self.preview_sticky_label.cget("text") != title:
            self.preview_sticky_label.configure(text=title)
        if not self.preview_sticky_frame.winfo_manager():
            self.preview_sticky_frame.place(x=0, y=0, relwidth=1.0)
            self.preview_sticky_frame.lift()

    def _schedule_virtual_tile_sync(self, delay: int = 12) -> None:
        if self.preview_sync_job is None and self.preview_canvas.winfo_exists():
            self.preview_sync_job = self.root.after(delay, self._sync_virtual_tiles)

    def _relayout_preview_if_ready(self) -> None:
        canvas = getattr(self, "preview_canvas", None)
        if canvas is not None and canvas.winfo_exists():
            self._relayout_preview_grid()

    def _sync_virtual_tiles(self) -> None:
        self.preview_sync_job = None
        if not self.preview_canvas.winfo_exists():
            return
        top = float(self.preview_canvas.canvasy(0))
        bottom = top + max(1, self.preview_canvas.winfo_height())
        overscan = PREVIEW_TILE_OVERSCAN_ROWS * self._preview_layout_metrics()[2]
        first = bisect_left(self.preview_bottoms, top - overscan)
        last = bisect_right(self.preview_tops, bottom + overscan)
        wanted = {
            (kind, item["grid_index"]): (kind, item)
            for kind, item in self.preview_positioned[first:last]
        }

        if self.copy_popup_state:
            state = self.copy_popup_state
            wanted[(state["kind"], state["grid_index"])] = (state["kind"], state["item"])
        if self.open_variant_choice is not None:
            for key, item in self.preview_active_tiles.items():
                if item.get("choice_widget") is self.open_variant_choice:
                    wanted.setdefault(key, (str(item["kind"]), item))

        for key, item in list(self.preview_active_tiles.items()):
            if key not in wanted:
                self._release_preview_tile(key, item)

        missing_tiles = []
        for key, (kind, item) in wanted.items():
            rect = item.get("virtual_rect")
            if not rect:
                continue
            if self.preview_active_tiles.get(key) is not item:
                missing_tiles.append((key, kind, item, rect))
            elif item.get("rendered_rect") != rect:
                window_id = item["canvas_window"]
                self.preview_canvas.coords(window_id, rect[0], rect[1])
                self.preview_canvas.itemconfigure(window_id, width=rect[2], height=rect[3])
                item["rendered_rect"] = rect

        if not missing_tiles:
            return
        # Show actual viewport rows first after a scrollbar jump, then fill the buffer.
        def distance(entry):
            _, y, _, height = entry[3]
            return max(top - (y + height), y - bottom, 0)

        missing_tiles.sort(key=distance)
        deadline = time.perf_counter() + PREVIEW_TILE_BIND_BUDGET_MS / 1000
        for tile_index, (key, kind, item, _) in enumerate(missing_tiles):
            self._add_preview_tile(kind, item, key[1])
            if time.perf_counter() >= deadline:
                if tile_index + 1 < len(missing_tiles):
                    self._schedule_virtual_tile_sync(1)
                break
        self._schedule_preview_tile_fit()

    def _schedule_preview_tile_fit(self) -> None:
        if self.preview_fit_job is None and self.preview_active_tiles:
            self.preview_fit_job = self.root.after_idle(self._fit_rows_to_tiles)

    def _fit_rows_to_tiles(self) -> None:
        """Reserve the measured width and height needed by the row controls."""
        self.preview_fit_job = None
        if not self.preview_canvas.winfo_exists():
            return
        grown = False
        in_list = self.preview_layout.get() == "list"
        for item in list(self.preview_active_tiles.values()):
            tile = item.get("tile")
            rect = item.get("virtual_rect")
            if tile is None or rect is None or not tile.winfo_exists():
                continue
            if in_list:
                # The virtual layout subtracts 10 px for horizontal tile margins.
                required_width = tile.winfo_reqwidth() + 10
                if required_width > self.preview_list_min_width:
                    self.preview_list_min_width = required_width
                    grown = True
            needed = int(tile.winfo_reqheight())
            if needed > int(rect[3]):
                item["virtual_height"] = max(int(item.get("virtual_height", 0)), needed)
                grown = True
        if grown:
            self._relayout_preview_grid()

    def _release_preview_tile(self, key: tuple[str, int], item: dict) -> None:
        tile = item.get("tile")
        if tile is None:
            return
        if self.list_hover_tile is tile:
            self._hide_list_zoom()
        self._commit_preview_quantity(item)
        self.preview_widgets.pop(key, None)
        for photo_key in [photo_key for photo_key in self.photo_refs if photo_key[:2] == key]:
            self.photo_refs.pop(photo_key, None)
        window_id = item.get("canvas_window")
        if window_id is not None:
            self.preview_canvas.itemconfigure(window_id, state="hidden")
        tile.preview_item = None
        for field in (
            "choice_widget", "name_entry", "quantity_var", "quantity_plus", "quantity_minus",
            "remove_button", "image_widgets", "edition_bar",
            "face_container", "tile",
            "dpi_capsule", "face_mode_widget", "canvas_window",
            "list_title", "grid_edition_label", "mana_label", "rendered_rect",
        ):
            item.pop(field, None)
        self.preview_active_tiles.pop(key, None)
        self.preview_tile_pool.append(tile)

    def _take_preview_tile(self) -> ttk.Frame:
        if self.preview_tile_pool:
            return self.preview_tile_pool.pop()
        if self.preview_layout.get() == "list":
            return ttk.Frame(self.preview_canvas, padding=(6, 2), style="ListRow.TFrame")
        return ttk.Frame(
            self.preview_canvas, relief="solid", borderwidth=1, padding=(5, 7, 2, 7),
            style="Card.TFrame",
        )

    def _close_variant_popup(self, choice: ttk.Combobox) -> None:
        if self.open_variant_choice is choice:
            self.open_variant_choice = None
            self._schedule_virtual_tile_sync()

    def _edition_menu_opened(self, choice: EditionPicker, kind: str, index: int):
        self._hide_list_zoom()
        self.open_variant_choice = choice
        self._schedule_variant_scan(kind, index)

    def _schedule_variant_scan(self, kind: str, index: int) -> None:
        item = self._item_for(kind, index)
        if item.get("dpi_scan_started"):
            return

        def start():
            try:
                current = self._item_for(kind, index)
            except StopIteration:
                return
            if current is item:
                self._scan_variant_dpis(kind, index)

        # Let Tk paint and handle the opening click before queuing the image work.
        self.root.after(1, start)

    def _edition_menu_hovered(self, picker: EditionPicker, item: dict, row: int | None) -> None:
        """Preview the hovered printing; the image is read and resized by a worker."""
        if self.edition_hover_request is not None:
            self.edition_hover_request[0].set()
            self.edition_hover_request = None
        cards = item.get("candidates", [])
        if row is None or not 0 <= row < len(picker.menu_indices):
            return
        card = cards[picker.menu_indices[row]]
        uris = card_face_uris(card)
        if not uris:
            picker.show_preview(row, None, "Aucun visuel disponible")
            return
        bounds = faces_bounds(picker.preview_bounds, len(uris))
        thumbnail = self.edition_hover_thumbnails.get((uris, bounds))
        if thumbnail is not None:
            self.edition_hover_thumbnails.move_to_end((uris, bounds))
            picker.show_preview(row, ImageTk.PhotoImage(thumbnail, master=picker), size=bounds)
            return
        picker.show_preview(row, None, "Chargement de l’aperçu…", size=bounds)
        ticket = threading.Event()
        self.edition_hover_request = ticket, picker, row
        paths = tuple(generator.preview_image_path(PREVIEW_DIR, uri) for uri in uris)
        self.preview_jobs.put(("edition_hover_image", self.preview_generation, ticket, uris,
                               paths, bounds))

    def _edition_hover_ready(self, ticket: threading.Event, uris: tuple[str, ...],
                             bounds: tuple[int, int], thumbnail: Image.Image | None,
                             error: str = "") -> None:
        if thumbnail is not None:
            self.edition_hover_thumbnails[(uris, bounds)] = thumbnail
            while len(self.edition_hover_thumbnails) > EDITION_HOVER_CACHE_SIZE:
                self.edition_hover_thumbnails.popitem(last=False)
        if ticket is self.list_hover_ticket:
            self.list_hover_ticket = None
            if thumbnail is not None and not ticket.is_set():
                self._display_list_zoom(thumbnail)
            return
        request = self.edition_hover_request
        if request is None or request[0] is not ticket or ticket.is_set():
            return
        self.edition_hover_request = None
        _ticket, picker, row = request
        if thumbnail is None:
            picker.show_preview(row, None, "Aperçu indisponible", size=bounds)
        else:
            picker.show_preview(row, ImageTk.PhotoImage(thumbnail, master=picker), size=bounds)

    def _tag_preview_row_widget(self, widget: tk.Misc) -> None:
        tags = widget.bindtags()
        if "DeckPreviewRow" not in tags:
            widget.bindtags(("DeckPreviewRow", *tags))
        for child in widget.winfo_children():
            self._tag_preview_row_widget(child)

    def _on_list_hover_motion(self, event) -> None:
        if self.preview_layout.get() != "list" or not self.hover_zoom_enabled.get():
            return
        if self.open_variant_choice is not None or self.copy_popup_state is not None:
            return
        widget = event.widget
        tile = widget
        while tile is not None and not getattr(tile, "preview_item", None):
            tile = getattr(tile, "master", None)
        item = tile.preview_item if tile is not None else {}
        if widget is not item.get("list_title") and widget not in item.get("image_widgets", ()):
            self._hide_list_zoom()
            return
        self.list_hover_point = event.x_root, event.y_root
        if tile is self.list_hover_tile:
            if self.list_hover_window is not None:
                self._position_list_zoom()
            return
        self._hide_list_zoom()
        self.list_hover_tile = tile
        self.list_hover_job = self.root.after(LIST_HOVER_DELAY_MS, self._start_list_zoom)

    def _start_list_zoom(self) -> None:
        self.list_hover_job = None
        tile = self.list_hover_tile
        if (tile is None or not tile.winfo_viewable() or not self.hover_zoom_enabled.get()
                or self.root.grab_current() is not None or self.open_variant_choice is not None
                or self.copy_popup_state is not None):
            return
        uris = card_face_uris((tile.preview_item or {}).get("selected") or {})
        if not uris:
            return
        work = monitor_work_area(tile, self.list_hover_point)
        bounds = list_hover_bounds(work, len(uris))
        cached = self.edition_hover_thumbnails.get((uris, bounds))
        if cached is not None:
            self.edition_hover_thumbnails.move_to_end((uris, bounds))
            self._display_list_zoom(cached)
            return
        ticket = self.list_hover_ticket = threading.Event()
        paths = tuple(generator.preview_image_path(PREVIEW_DIR, uri) for uri in uris)
        self.preview_jobs.put(("edition_hover_image", self.preview_generation, ticket,
                               uris, paths, bounds))

    def _display_list_zoom(self, thumbnail: Image.Image) -> None:
        if (self.list_hover_tile is None or self.open_variant_choice is not None
                or self.copy_popup_state is not None or self.root.grab_current() is not None
                or not self.hover_zoom_enabled.get()):
            return
        photo = ImageTk.PhotoImage(thumbnail, master=self.root)
        self.list_hover_window = self._update_zoom_image(self.root, self.list_hover_window, photo)
        self._position_list_zoom()

    def _position_list_zoom(self) -> None:
        window = self.list_hover_window
        tile = self.list_hover_tile
        if window is None or tile is None:
            return
        photo = window.children["image"].photo
        x, y = self.list_hover_point
        work = monitor_work_area(tile, self.list_hover_point)
        px, py = hover_preview_position((x, y, 1, 1), (photo.width(), photo.height()), work)
        self._map_zoom_window(window, px, py)

    def _hide_list_zoom(self, _event=None) -> None:
        if self.list_hover_job is not None:
            self.root.after_cancel(self.list_hover_job)
            self.list_hover_job = None
        if self.list_hover_ticket is not None:
            self.list_hover_ticket.set()
            self.list_hover_ticket = None
        if self.list_hover_window is not None:
            self.list_hover_window.destroy()
            self.list_hover_window = None
        self.list_hover_tile = None

    def _bind_preview_combobox_wheel(self, choice: ttk.Combobox) -> None:
        def scroll(event):
            self._on_preview_mousewheel(event)
            # A closed ttk combobox must never advance its value via the wheel.
            return "break"

        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            choice.bind(sequence, scroll)

    def _on_preview_mousewheel(self, event):
        canvas = self.preview_canvas
        if not canvas.winfo_exists() or not canvas.winfo_viewable():
            return

        # An open edition popup owns the wheel regardless of pointer position.
        if isinstance(self.open_variant_choice, EditionPicker):
            return self.open_variant_choice.scroll_menu(event)
        if self.open_variant_choice is not None or self.copy_popup_state is not None:
            return

        # Tk's native face selector owns a separate popdown grab. Its listbox
        # can handle the wheel and still let the event reach the global binding.
        grab = self.root.tk.call("grab", "current", str(self.root))
        if grab and self.root.tk.call("winfo", "class", grab) == "ComboboxPopdown":
            return
        # A dialog above the preview (add cards, resume prompt, quality details)
        # keeps its wheel: the hidden preview must not scroll behind it.
        widget = getattr(event, "widget", None)
        if isinstance(widget, tk.Misc) and widget.winfo_toplevel() is not self.root:
            return

        if hasattr(event, "x_root") and hasattr(event, "y_root"):
            pointer_x, pointer_y = event.x_root, event.y_root
        else:
            pointer_x, pointer_y = self.root.winfo_pointerxy()

        left, top = canvas.winfo_rootx(), canvas.winfo_rooty()
        if not (left <= pointer_x < left + canvas.winfo_width()
                and top <= pointer_y < top + canvas.winfo_height()):
            return
        if getattr(event, "num", None) == 4:
            pixels = -60
        elif getattr(event, "num", None) == 5:
            pixels = 60
        else:
            # Tk reports 120 units per standard Windows wheel notch. Apply
            # high-resolution deltas immediately and retain half-pixel remainder.
            accumulated = self.wheel_pixel_remainder - float(event.delta) * 0.5
            pixels = int(accumulated)
            self.wheel_pixel_remainder = accumulated - pixels
        if pixels:
            self._hide_list_zoom()
            self.preview_wheel_pixels += pixels
            if self.preview_wheel_job is None:
                self.preview_wheel_job = self.root.after(
                    PREVIEW_WHEEL_FRAME_MS, self._flush_preview_wheel,
                )
        return "break"

    def _flush_preview_wheel(self) -> None:
        self.preview_wheel_job = None
        pixels, self.preview_wheel_pixels = self.preview_wheel_pixels, 0
        if (pixels and self.open_variant_choice is None and self.copy_popup_state is None
                and self.preview_canvas.winfo_viewable()):
            self.preview_canvas.yview_scroll(pixels, "units")

    def _cancel_preview_wheel(self) -> None:
        if self.preview_wheel_job is not None:
            self.root.after_cancel(self.preview_wheel_job)
            self.preview_wheel_job = None
        self.preview_wheel_pixels = 0

    def _build_pdf_tab(self):
        self.pdf_tab.columnconfigure(0, weight=1)
        ttk.Label(self.pdf_tab, text="2. Génération du PDF", style="Heading.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 10))
        output = ttk.LabelFrame(
            self.pdf_tab, text="Sortie", padding=12, style="TLabelframe"
        )
        output.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        output.columnconfigure(0, weight=1)
        ttk.Label(output, text="Dossier de sortie", style="Surface.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Entry(output, textvariable=self.output_dir).grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self._icon_button(
            output, "folder", text="Choisir le dossier de sortie…", command=self._browse_output, style="TButton"
        ).grid(
            row=1, column=1, padx=(8, 0), pady=(3, 0))
        ttk.Label(
            output,
            text="63,5 × 88,9 mm · 9 cartes par page · espace : 0,02 pouce · impression à 100 %.",
            style="SurfaceMuted.TLabel",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self.pdf_duplex = tk.BooleanVar(master=self.root, value=False)
        self.custom_back_uri = tk.StringVar(master=self.root, value="")
        self.custom_back_label = tk.StringVar(master=self.root, value="Dos Magic")
        self.custom_back_dpi = None
        ttk.Checkbutton(
            output, text="Imprimer en recto verso", variable=self.pdf_duplex,
            style="Surface.TCheckbutton",
        ).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
        duplex_hint = ttk.Label(
            output, text="Recto verso : A4, taille réelle (100 %), retournement sur le bord long.",
            style="SurfaceMuted.TLabel",
        )
        duplex_hint.grid(row=4, column=0, columnspan=2, sticky="w")
        duplex_hint.grid_remove()
        back_options = ttk.Frame(output, style="Surface.TFrame")
        back_options.grid(row=5, column=0, columnspan=2, sticky="w", pady=(5, 0))
        ttk.Label(
            back_options, textvariable=self.custom_back_label, style="Surface.TLabel",
        ).pack(side="left", padx=(0, 8))
        custom_back_button = ttk.Button(
            back_options, text="Choisir un dos personnalisé", command=self._choose_custom_back,
        )
        custom_back_button.pack(side="left")
        magic_back_button = ttk.Button(
            back_options, text="Dos Magic", command=self._use_default_back,
        )
        magic_back_button.pack(side="left", padx=6)

        def update_back_selection(*_args):
            custom_selected = bool(self.custom_back_uri.get())
            custom_back_button.configure(style="Accent.TButton" if custom_selected else "TButton")
            magic_back_button.configure(style="TButton" if custom_selected else "Accent.TButton")

        self.custom_back_uri.trace_add("write", update_back_selection)
        update_back_selection()
        back_options.grid_remove()
        back_size_hint = ttk.Label(
            output, text="Image conseillée : 750 × 1 050 px minimum · 300 DPI · format vertical.",
            style="SurfaceMuted.TLabel",
        )
        back_size_hint.grid(row=6, column=0, columnspan=2, sticky="w")
        back_size_hint.grid_remove()

        def show_duplex_options(*_args):
            for widget in (duplex_hint, back_options, back_size_hint):
                widget.grid() if self.pdf_duplex.get() else widget.grid_remove()

        self.pdf_duplex.trace_add("write", show_duplex_options)

        filename = ttk.Frame(output, style="Surface.TFrame")
        filename.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(filename, text="Nom du PDF", style="Surface.TLabel").pack(
            side="left", padx=(0, 8)
        )
        ttk.Entry(filename, textvariable=self.pdf_name).pack(side="left", fill="x", expand=True)

        # Resolution check right above the generation, where it cannot be missed.
        quality = ttk.Frame(self.pdf_tab, style="App.TFrame")
        quality.grid(row=2, column=0, sticky="ew", pady=(4, 10))
        quality.columnconfigure(0, weight=1)
        ttk.Label(quality, textvariable=self.quality_status, style="Muted.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.quality_details = self._icon_button(
            quality, "warning", text="Voir les visuels à vérifier", command=self._open_quality_details,
            style="Large.Quality.TButton", compound="left",
        )
        self.quality_details.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.quality_details.grid_remove()

        actions = ttk.Frame(self.pdf_tab, style="App.TFrame")
        actions.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.generate_button = self._icon_button(
            actions, "pdf", text="Générer le PDF d’impression", command=self.generate,
            state="disabled", style="Large.Accent.TButton", compound="left",
        )
        self.generate_button.pack(side="left")
        self.open_pdf_button = self._icon_button(
            actions, "file-open", text="Ouvrir le PDF généré", command=self._open_pdf,
            state="disabled", style="Large.TButton", compound="left",
        )
        self.open_pdf_button.pack(side="left", padx=(10, 0))
        self.open_folder_button = self._icon_button(
            actions, "folder-open", text="Ouvrir le dossier du PDF", command=self._open_folder,
            state="disabled", style="Large.TButton", compound="left",
        )
        self.open_folder_button.pack(side="left", padx=(10, 0))

    def _build_log_tab(self) -> None:
        """The generation journal, in its own tab."""
        self.log_tab.columnconfigure(0, weight=1)
        self.log_tab.rowconfigure(1, weight=1)
        ttk.Label(self.log_tab, text="Journal de génération", style="Heading.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        log_frame = self.log_tab
        self.log = tk.Text(
            log_frame, height=14, wrap="word", state="disabled", font=("Consolas", 9),
            background=self.ui_colors["surface_alt"], foreground=self.ui_colors["text"],
            insertbackground=self.ui_colors["accent"], selectbackground=self.ui_colors["accent_soft"],
            selectforeground=self.ui_colors["text"], relief="flat", bd=0,
            highlightthickness=1, highlightbackground=self.ui_colors["border"],
            highlightcolor=self.ui_colors["accent"], padx=10, pady=8,
        )
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.grid(row=1, column=0, sticky="nsew")
        # Entries added while the journal was hidden: scroll once it is shown.
        self.log_scroll_pending = False
        self.log.bind("<Map>", self._scroll_log_when_shown, add="+")
        scrollbar.grid(row=1, column=1, sticky="ns")

    def _show_log(self) -> None:
        """A failure points to the journal: show its tab, on its last entries."""
        self.notebook.select(self.log_tab)
        self.log.see("end")

    def _set_settings_expanded(self, expanded: bool) -> None:
        if expanded:
            self.settings_content.grid()
            self.settings_toggle_button.configure(text="Masquer les paramètres")
            self._set_action_icon(self.settings_toggle_button, "up")
        else:
            self.settings_content.grid_remove()
            self.settings_toggle_button.configure(text="Afficher les paramètres")
            self._set_action_icon(self.settings_toggle_button, "down")
        self._refresh_settings_title()

    def _settings_summary(self) -> str:
        if self.mode.get() == "moxfield":
            source = "URL du deck"
        else:
            lines = sum(1 for line in self.deck_text.get("1.0", "end-1c").splitlines() if line.strip())
            source = f"Decklist · {lines} ligne{'s' if lines > 1 else ''}" if lines else "Decklist vide"
        languages = " + ".join(
            code for code, variable in (("FR", self.language_fr), ("EN", self.language_en))
            if variable.get()
        )
        tokens = "tokens inclus" if self.include_tokens.get() else "sans tokens"
        return f"Prochaine préparation : {source} · {languages} · {tokens}"

    def _refresh_settings_title(self) -> None:
        """Show the section title when open, and what will be prepared when folded."""
        if not hasattr(self, "settings_title"):
            return
        expanded = bool(self.settings_content.winfo_manager())
        self.settings_title.configure(text=SETTINGS_TITLE if expanded else self._settings_summary())

    def _focus_decklist(self, _event=None) -> str:
        self.deck_text.focus_set()
        return "break"

    def _update_decklist_example(self, _event=None) -> None:
        if self.deck_text.edit_modified():
            self.deck_text.edit_modified(False)
        if self.deck_text.compare("1.0", "==", "end-1c"):
            self.decklist_example.place(x=11, y=9)
        else:
            self.decklist_example.place_forget()
        self._refresh_settings_title()

    def _switch_source(self):
        if self.mode.get() == "decklist":
            self.url_entry.grid_remove()
            self.deck_text.grid()
        else:
            self.deck_text.grid_remove()
            self.url_entry.grid()

    def _open_storage_settings(self):
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("Dossiers de l’application")
        dialog.transient(self.root)
        dialog.resizable(True, False)
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text="Enregistrement automatique · Effet au prochain démarrage",
                  style="Section.TLabel").grid(row=0, columnspan=4, sticky="w")
        ttk.Label(panel, text="Les fichiers existants ne sont pas déplacés. Les images d’une sauvegarde restent avec son JSON.",
                  wraplength=690).grid(row=1, columnspan=4, sticky="w", pady=(3, 10))
        fields = {}
        buttons = []
        status = tk.StringVar()
        pending = False

        def refresh():
            paths = storage.locations(DEFAULT_FOLDERS, self.folder_choices)
            for key, field in fields.items():
                field.set(str(paths[key]))

        def change(key, reset=False):
            nonlocal pending
            choices = self.folder_choices.copy()
            if reset:
                choices.pop(key, None)
            else:
                value = filedialog.askdirectory(parent=dialog, title=storage.LABELS[key],
                                                initialdir=fields[key].get())
                if not value:
                    return
                choices[key] = Path(value)
            if choices == self.folder_choices:
                return
            pending = True
            for button in buttons:
                button.configure(state="disabled")
            status.set("Enregistrement…")
            result = queue.SimpleQueue()

            def write():
                try:
                    storage.check_layout(storage.locations(DEFAULT_FOLDERS, choices))
                    storage.save(SETTINGS_FILE, choices, key)
                except Exception as exc:
                    result.put(exc)
                else:
                    result.put(None)

            def done():
                nonlocal pending
                try:
                    error = result.get_nowait()
                except queue.Empty:
                    dialog.after(40, done)
                    return
                pending = False
                for button in buttons:
                    button.configure(state="normal")
                if error is not None:
                    status.set("Modification non enregistrée")
                    messagebox.showerror("Dossier indisponible", str(error), parent=dialog)
                    return
                self.folder_choices = choices
                refresh()
                status.set("Enregistré · Redémarre l’application pour appliquer les changements.")

            threading.Thread(target=write, daemon=True).start()
            dialog.after(40, done)

        def close():
            if pending:
                dialog.after(60, close)
            else:
                dialog.destroy()

        for row, (key, label) in enumerate(storage.LABELS.items(), 2):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w")
            fields[key] = tk.StringVar()
            ttk.Entry(panel, textvariable=fields[key], state="readonly", width=52).grid(
                row=row, column=1, sticky="ew", padx=8, pady=2)
            for column, (text, reset) in enumerate((("Choisir…", False), ("Par défaut", True)), 2):
                button = ttk.Button(panel, text=text, style="Quiet.TButton",
                                    command=lambda k=key, r=reset: change(k, r))
                button.grid(row=row, column=column, padx=2)
                buttons.append(button)
        refresh()
        footer = len(fields) + 2
        ttk.Label(panel, textvariable=status).grid(row=footer, columnspan=3, sticky="w")
        ttk.Button(panel, text="Fermer", command=close, style="Accent.TButton").grid(
            row=footer, column=3, pady=(10, 0))
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        self._center_dialog(dialog)
        dialog.deiconify()
        dialog.grab_set()

    def _center_dialog(
        self, dialog: tk.Toplevel, size: tuple[int, int] | None = None,
        work: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int]:
        """Place a dialog in the work area of the main window's monitor."""
        if size is None:
            dialog.update_idletasks()
            size = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
        left, top, right, bottom = work or monitor_work_area(self.root)
        width = min(size[0], max(1, right - left - 24))
        height = min(size[1], max(1, bottom - top - 40))
        x = left + (right - left - width) // 2
        y = top + (bottom - top - height) // 2
        # The leading plus makes a negative coordinate absolute in Tk.
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        return width, height

    def _load_deck_file(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="Charger une decklist", initialdir=str(Path.home() if FROZEN else BASE_DIR),
            filetypes=(("Listes de deck", "*.txt *.dek *.dec *.csv"), ("Tous les fichiers", "*.*")))
        if path:
            try:
                text = Path(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as exc:
                # Keep the typed decklist when the file cannot be read.
                detail = "le fichier n’est pas encodé en UTF-8." if isinstance(
                    exc, UnicodeDecodeError) else str(exc)
                messagebox.showerror("Chargement impossible", detail, parent=self.root)
                return
            self._set_settings_expanded(True)
            self.mode.set("decklist")
            self._switch_source()
            self.deck_text.delete("1.0", "end")
            self.deck_text.insert("1.0", text)

    def _browse_output(self):
        path = filedialog.askdirectory(
            parent=self.root, title="Choisir le dossier du PDF",
            initialdir=self.output_dir.get() or str(BASE_DIR),
        )
        if path:
            self.output_dir.set(path)

    def _language_filter_changed(self, toggled: tk.BooleanVar):
        if not self.language_fr.get() and not self.language_en.get():
            toggled.set(True)
            self.status.set("Au moins une langue doit rester cochée.")

    def _open_add_cards(self) -> None:
        if not self._can_add_cards():
            return
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("Ajouter des cartes au deck")
        dialog.transient(self.root)
        form = ttk.Frame(dialog, padding=16, style="App.TFrame")
        form.pack(fill="both", expand=True)
        ttk.Label(
            form, text="Un nom par ligne. Tu peux préciser une quantité, par exemple « 2 Forêt ».",
        ).pack(anchor="w", pady=(0, 8))
        list_input = tk.Text(
            form, height=8, width=58, wrap="word", undo=True,
            font="TkDefaultFont", relief="solid", borderwidth=1,
            background=self.ui_colors["surface"], foreground=self.ui_colors["text"],
        )
        list_input.pack(fill="both", expand=True)

        def submit() -> None:
            source = list_input.get("1.0", "end-1c").strip()
            if source and self._can_add_cards():
                dialog.destroy()
                self._start_add_cards(source)

        actions = ttk.Frame(form, style="App.TFrame")
        actions.pack(fill="x", pady=(10, 0))
        self._icon_button(
            actions, "plus", text="Ajouter", command=submit, compound="left",
            style="Compact.Accent.TButton",
        ).pack(side="right")
        ttk.Button(actions, text="Annuler", command=dialog.destroy).pack(side="right", padx=(0, 8))
        ttk.Button(actions, text="Carte personnalisée",
                   command=lambda: self._add_custom_card(dialog)).pack(side="left")
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Control-Return>", lambda _event: submit())
        self._center_dialog(dialog)
        dialog.deiconify()
        dialog.grab_set()
        list_input.focus_set()

    def _choose_custom_image(self, parent, face_label=""):
        path = filedialog.askopenfilename(
            parent=parent,
            title=(f"{face_label} · " if face_label else "")
                  + "Image conseillée : 750 × 1050 px minimum (300 DPI), format 63,5 × 88,9 mm",
            filetypes=[("Images PNG, JPEG ou WebP", "*.png *.jpg *.jpeg *.webp")],
        )
        if not path:
            return None
        try:
            source = Path(path)
            if source.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                raise ValueError("Choisis une image PNG, JPEG ou WebP.")
            with Image.open(source) as image:
                if image.format not in {"PNG", "JPEG", "WEBP"} or getattr(image, "is_animated", False):
                    raise ValueError("Choisis une image fixe PNG, JPEG ou WebP.")
                image.load()
                dpi = min(image.width / 2.5, image.height / 3.5)
            data = source.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            directory = FOLDER_CHOICES.get("assets", WORK_DIR / "custom-assets")
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / (digest + source.suffix.lower())
            if not target.exists():
                target.write_bytes(data)
            return target.resolve().as_uri(), dpi
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            messagebox.showerror("Image invalide", str(exc), parent=parent)
            return None

    def _custom_printing(self, name, image, language="fr", back_image=None):
        uri, dpi = image
        card = {"id": "custom-" + hashlib.sha256(
                    (uri + (back_image[0] if back_image else "")).encode()).hexdigest(),
                "name": name, "lang": language, "set": "CUSTOM",
                "set_name": "Personnalisée", "collector_number": "—",
                "image_uris": {"png": uri}, "image_status": "highres_scan",
                "source": "Personnalisée"}
        if back_image:
            card.pop("image_uris")
            card["card_faces"] = [
                {"image_uris": {"png": uri}},
                {"image_uris": {"png": back_image[0]}},
            ]
            dpi = min(dpi, back_image[1])
        return card, dpi

    def _add_custom_card(self, parent):
        if self.preparation_loading or self.adding_cards or self.process is not None:
            messagebox.showinfo("Traitement en cours", "Attends la fin du traitement.", parent=parent)
            return
        dialog = tk.Toplevel(parent)
        dialog.withdraw()
        dialog.title("Ajouter une carte personnalisée")
        dialog.transient(parent)
        form = ttk.Frame(dialog, padding=16)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        name = tk.StringVar(master=dialog)
        quantity = tk.StringVar(master=dialog, value="1")
        type_name = tk.StringVar(master=dialog)
        image_label = tk.StringVar(master=dialog, value="Aucun visuel choisi")
        back_label = tk.StringVar(master=dialog, value="Aucun visuel choisi")
        double_faced = tk.BooleanVar(master=dialog, value=False)
        error = tk.StringVar(master=dialog)
        chosen_image = []
        chosen_back = []
        types = {
            "Créature": "Creature", "Planeswalker": "Planeswalker", "Bataille": "Battle",
            "Éphémère": "Instant", "Rituel": "Sorcery", "Artefact": "Artifact",
            "Enchantement": "Enchantment", "Terrain": "Land", "Parenté": "Kindred",
            "Plan": "Plane", "Phénomène": "Phenomenon", "Stratagème": "Scheme",
            "Conspiration": "Conspiracy", "Donjon": "Dungeon", "Avant-garde": "Vanguard",
        }
        ttk.Label(form, text="Nom *").grid(row=0, column=0, sticky="w", pady=4)
        name_entry = ttk.Entry(form, textvariable=name, width=38)
        name_entry.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="Type *").grid(row=1, column=0, sticky="w", pady=4)
        type_picker = ttk.Combobox(form, textvariable=type_name, values=tuple(types), state="readonly")
        type_picker.grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="Quantité *").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=quantity, width=8).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(form, text="Visuel *").grid(row=3, column=0, sticky="w", pady=4)

        def pick_image():
            selected = self._choose_custom_image(dialog, "Face 1")
            if selected:
                chosen_image[:] = [selected]
                image_label.set(f"Visuel sélectionné · {selected[1]:.0f} DPI")

        image_row = ttk.Frame(form)
        image_row.grid(row=3, column=1, sticky="w", pady=4)
        ttk.Button(image_row, text="Choisir une image", command=pick_image).pack(side="left")
        ttk.Label(image_row, textvariable=image_label).pack(side="left", padx=8)
        ttk.Label(form, text="750 × 1 050 px minimum · 300 DPI · format vertical",
                  style="Muted.TLabel").grid(row=4, column=1, sticky="w")
        ttk.Checkbutton(form, text="Carte à deux faces", variable=double_faced).grid(
            row=5, column=1, sticky="w", pady=(6, 0))
        back_row = ttk.Frame(form)
        back_row.grid(row=6, column=1, sticky="w", pady=4)

        def pick_back():
            selected = self._choose_custom_image(dialog, "Face 2")
            if selected:
                chosen_back[:] = [selected]
                back_label.set(f"Face 2 · {selected[1]:.0f} DPI")

        ttk.Button(back_row, text="Choisir la face 2", command=pick_back).pack(side="left")
        ttk.Label(back_row, textvariable=back_label).pack(side="left", padx=8)

        def toggle_back(*_args):
            if double_faced.get():
                back_row.grid()
            else:
                back_row.grid_remove()

        double_faced.trace_add("write", toggle_back)
        toggle_back()
        ttk.Label(form, textvariable=error, foreground=self.ui_colors["error"]).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(8, 0))

        def close():
            dialog.destroy()
            if parent is not self.root and parent.winfo_exists():
                parent.grab_set()

        def submit():
            try:
                count = int(quantity.get())
            except ValueError:
                count = 0
            if (not name.get().strip() or type_name.get() not in types or count < 1
                    or not chosen_image or (double_faced.get() and not chosen_back)):
                error.set("Renseigne le nom, le type, la quantité et chaque visuel requis.")
                return
            image = chosen_image[0]
            back_image = chosen_back[0] if double_faced.get() else None
            card, dpi = self._custom_printing(name.get().strip(), image, back_image=back_image)
            card["type_line"] = types[type_name.get()]
            index = len(self.rows)
            row = {"input_name": name.get().strip(), "quantity": count, "board": "mainboard", "line": 0}
            item = {"kind": "card", "index": index, "name": name.get().strip(), "quantity": count,
                    "board": "mainboard", "candidates": [card], "selected": card, "warning": "",
                    "candidate_dpis": {0: dpi}}
            self.image_dpis[image[0]] = image[1]
            if back_image:
                self.image_dpis[back_image[0]] = back_image[1]
            self.rows.append(row)
            self.card_items.append(item)
            self.quality_enabled = True
            if not self.prepared:
                self.prepared = True
                self.prepared_include_tokens = self.include_tokens.get()
                self.prepared_languages = frozenset(
                    lang for lang, var in (("fr", self.language_fr), ("en", self.language_en))
                    if var.get()
                )
            self._refresh_prepared_sections()
            self._update_preview_summary()
            self._update_export_buttons()
            self._schedule_quality_refresh()
            close()

        actions = ttk.Frame(form)
        actions.grid(row=8, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(actions, text="Annuler", command=close).pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Ajouter", style="Accent.TButton", command=submit).pack(side="left")
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        self._center_dialog(dialog)
        dialog.deiconify()
        dialog.grab_set()
        name_entry.focus_set()

    def _token_sources(self, parent):
        """Keep third-party creators optional. Do not send deck data to them."""
        button = ttk.Menubutton(parent, text="Sources de jetons")
        menu = tk.Menu(button, tearoff=False)
        for language in ("fr", "en"):
            menu.add_command(
                label=f"Importer un visuel {language.upper()}…",
                command=lambda lang=language: self._add_custom_edition(language=lang),
            )
        menu.add_separator()
        for title, url in (
            ("Créer en français · MTG Token Maker", "https://mtgcardmaker.org/fr/mtg-token-maker"),
            ("Créer un jeton · Cardsmith", "https://mtgcardsmith.com/mtg-token-maker/standard-token"),
            ("Identifier les jetons · MTG.onl", "https://www.mtg.onl/token-finder/"),
            ("Consulter les données · MTGJSON", "https://mtgjson.com/data-models/card/card-token/"),
        ):
            menu.add_command(label=title + " ↗", command=lambda link=url: webbrowser.open(link, new=2))
        button.configure(menu=menu)
        button.pack(side="left", padx=(6, 0))

    def _add_custom_edition(self, *, language=None):
        state = self.copy_popup_state
        if state is None:
            return
        item = state["item"]
        current = state["rows"][state["active_copy"]]["choice"].current()
        source = item["candidates"][current] if current >= 0 else {}
        two_faces = len(card_face_uris(source)) == 2 and not generator.shares_printed_side(source)
        back_image = None
        if two_faces and messagebox.askyesno(
            "Visuel personnalisé", "Ajouter deux images, une pour chaque face ?",
            parent=state["window"],
        ):
            image = self._choose_custom_image(state["window"], "Face 1")
            if image is None:
                return
            back_image = self._choose_custom_image(state["window"], "Face 2")
            if back_image is None:
                return
        else:
            image = self._choose_custom_image(state["window"])
        if image is None:
            return
        if not language:
            language = item["candidates"][current].get("lang", "fr") if current >= 0 else "fr"
        card, dpi = self._custom_printing(item["name"], image, language, back_image)
        if item.get("kind") == "token":
            card["id"] += "-" + language
        index = next((i for i, existing in enumerate(item["candidates"])
                      if existing.get("id") == card["id"]), -1)
        added = index < 0
        if added:
            index = len(item["candidates"])
            item["candidates"].append(card)
        old_dpi = item.setdefault("candidate_dpis", {}).get(index)
        old_image_dpi = self.image_dpis.get(image[0])
        old_back_dpi = self.image_dpis.get(back_image[0]) if back_image else None
        old_extension = state["extension"].get()
        row = state["rows"][state["active_copy"]]
        old_selected = row.get("selected_id")
        try:
            item["candidate_dpis"][index] = dpi
            self.image_dpis[image[0]] = image[1]
            if back_image:
                self.image_dpis[back_image[0]] = back_image[1]
            state["extension"].set("Toutes les extensions")
            self._refresh_copy_popup_candidates(item)
            self._select_copy_edition(state["active_copy"], index)
        except Exception as exc:
            if added:
                item["candidates"].pop()
            if old_dpi is None:
                item["candidate_dpis"].pop(index, None)
            else:
                item["candidate_dpis"][index] = old_dpi
            if old_image_dpi is None:
                self.image_dpis.pop(image[0], None)
            else:
                self.image_dpis[image[0]] = old_image_dpi
            if back_image:
                if old_back_dpi is None:
                    self.image_dpis.pop(back_image[0], None)
                else:
                    self.image_dpis[back_image[0]] = old_back_dpi
            state["extension"].set(old_extension)
            row["choice"].current(current)
            row["selected_id"] = old_selected
            row.pop("render_key", None)
            if ticket := row.pop("preview_ticket", None):
                ticket.set()
            try:
                self._refresh_copy_popup_candidates(item)
            except Exception:
                pass
            self._append_log(f"[IMAGE] Impossible d’ajouter le visuel : {exc}")
            messagebox.showerror("Visuel impossible à ajouter", str(exc), parent=state["window"])

    def _choose_custom_back(self):
        image = self._choose_custom_image(self.root)
        if image:
            self.custom_back_uri.set(image[0])
            self.custom_back_dpi = image[1]
            self.custom_back_label.set(f"Dos personnalisé · {image[1]:.0f} DPI")

    def _use_default_back(self):
        self.custom_back_uri.set("")
        self.custom_back_dpi = None
        self.custom_back_label.set("Dos Magic")

    def _clear_cache(self) -> None:
        busy = (
            self.progress_started is not None or self.process is not None
            or self.preview_jobs.qsize() > 0 or self.clearing_cache or self.saved_decks_loading
        )
        if busy:
            messagebox.showinfo(
                "Traitement en cours",
                "Attends la fin du traitement en cours (ou arrête-le) avant de supprimer le cache.",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "Supprimer le cache",
            "Supprimer le cache des visuels de cartes et les images téléchargées ?\n\n"
            "Les visuels seront téléchargés de nouveau quand ils seront nécessaires. "
            "Le deck en cours et les PDF déjà générés sont conservés.",
            parent=self.root,
        ):
            return
        self.clearing_cache = True
        self.clear_cache_button.configure(state="disabled")
        self.status.set("Suppression du cache…")
        self.preview_image_stamps.clear()
        self._update_export_buttons()

        def clear() -> None:
            # Always report back, or the button would stay disabled.
            try:
                result: cache_cleanup.CleanupResult | Exception = (
                    cache_cleanup.clear_downloads((PREVIEW_DIR, IMAGES_DIR))
                    if FOLDER_CHOICES.keys() & {"cache", "work", "previews", "images"}
                    else cache_cleanup.clear_directories((PREVIEW_DIR, IMAGES_DIR))
                )
            except Exception as exc:
                result = exc
            self.events.put(("cache_cleared", result))

        threading.Thread(target=clear, daemon=True).start()

    def _refresh_cache_size(self) -> None:
        """Measure the cache on a worker thread; the label follows when it is done."""
        if self.cache_size_running:
            self.cache_size_again = True
            return
        self.cache_size_running = True

        def measure() -> None:
            try:
                size: int | None = cache_cleanup.directory_size((PREVIEW_DIR, IMAGES_DIR))
            except OSError:
                size = None
            self.events.put(("cache_size", size))

        threading.Thread(target=measure, name="cache-size", daemon=True).start()

    def _cache_size_measured(self, size: int | None) -> None:
        self.cache_size_running = False
        text = "" if size is None else cache_cleanup.format_size(size)
        if self.cache_size_label.cget("text") != text:
            self.cache_size_label.configure(text=text)
        if self.cache_size_again:
            self.cache_size_again = False
            self._refresh_cache_size()

    def _cache_cleared(self, result: cache_cleanup.CleanupResult | Exception) -> None:
        self.clearing_cache = False
        self.clear_cache_button.configure(state="normal")
        self._update_export_buttons()
        self._refresh_cache_size()
        self._saved_decks_tab_changed()
        if isinstance(result, Exception):
            message = f"Suppression du cache interrompue : {result}"
            self.status.set(message)
            self._append_log(f"[CACHE] {message}")
            return
        message = (
            f"Cache supprimé : {result.files} fichiers, "
            f"{cache_cleanup.format_size(result.freed_bytes)} libérés."
        )
        if result.failures:
            message += f" {result.failures} fichiers en cours d’utilisation ont été conservés."
        self.status.set(message)
        self._append_log(f"[CACHE] {message}")

    def _session_data(self):
        for item in (*self.card_items, *self.token_items):
            self._commit_preview_quantity(item)
        cards = [deck_session.snapshot_item(item) for item in self.card_items]
        tokens = [deck_session.snapshot_item(item) for item in self.token_items]
        partial_cards, partial_tokens = cards, tokens
        if self.resume_items is not None:
            # Saved choices of cards that have not arrived again yet.
            partial_cards = [*cards, *self.resume_items[0]]
            partial_tokens = [*tokens, *self.resume_items[1]]
        return {
            "source": self.deck_text.get("1.0", "end-1c"),
            "url": self.moxfield_url.get(),
            "is_url": self.mode.get() == "moxfield",
            "include_tokens": self.include_tokens.get(),
            "languages": [lang for lang, var in (("en", self.language_en), ("fr", self.language_fr)) if var.get()],
            "output": self.output_dir.get(),
            "pdf_name": self.pdf_name.get(),
            "auto_pdf_name": self.auto_pdf_name,
            "custom_back": self.custom_back_uri.get(),
            "pending": self.pending_preparation,
            "partial_cards": partial_cards if self.preparation_loading else [],
            "partial_tokens": partial_tokens if self.preparation_loading else [],
            "deck": {
                "rows": self.rows, "cards": cards, "tokens": tokens,
                "include_tokens": self.prepared_include_tokens,
                "languages": sorted(self.prepared_languages),
            } if self.prepared else None,
        }

    def _save_session_file(self, path: Path, cover=None) -> bool:
        try:
            data = self._session_data()
            if cover is not None:
                data["cover"] = cover
            deck_session.save_session(path, data)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Sauvegarde impossible", str(exc), parent=self.root)
            return False
        return True

    def _default_decks_directory(self) -> Path:
        if DATA_DIR_OVERRIDE is not None or "decks" in FOLDER_CHOICES:
            directory = FOLDERS["decks"]
            directory.mkdir(parents=True, exist_ok=True)
            return directory
        root = Path(sys.executable).resolve().parent if FROZEN else BASE_DIR
        directory = root / "decks"
        try:
            directory.mkdir(exist_ok=True)
        except OSError:
            # An installed executable may live in a read-only directory.
            directory = user_data_path(APP_NAME, appauthor=False) / "decks"
            directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _export_session(self) -> None:
        commanders = [
            row["input_name"] for row, item in zip(self.rows, self.card_items)
            if str(row.get("board", "")).casefold() in {"commander", "commanders"}
            and int(item.get("quantity", 0)) > 0
        ]
        filename = Path(safe_pdf_name(" - ".join(commanders), "Deck.pdf")).with_suffix(".json").name
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Enregistrer le deck", initialfile=filename,
            initialdir=str(self._default_decks_directory()),
            defaultextension=".json", filetypes=[("Deck Phyrexian Duplicator", "*.json")],
        )
        if not path:
            return
        data = self._session_data()
        deck = data.get("deck") or {}
        cover = saved_decks.commander_cover(deck)
        if cover is None and self.prepared:
            options = [
                (item.get("name", ""), saved_decks.selected_printing(item))
                for item in self.card_items if item.get("quantity", 0) > 0
            ]
            options = [(name, card) for name, card in options if card and preview_uri(card, 0)]
            if options:
                cover = self._choose_deck_cover(options)
                if cover is None:
                    return
        if self._save_session_file(Path(path), cover):
            self.status.set("Deck enregistré.")
            if self.notebook.select() == str(self.decks_tab):
                self._refresh_saved_decks()

    def _choose_deck_cover(self, options):
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("Visuel du deck")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        result = []
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Choisir le visuel du deck").pack(anchor="w", pady=(0, 8))
        picker = ttk.Combobox(frame, state="readonly", width=50,
                              values=[name for name, _card in options])
        picker.current(0)
        picker.pack(fill="x")

        def confirm():
            result.append(options[picker.current()][1])
            dialog.destroy()

        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="Choisir", command=confirm).pack(side="right")
        ttk.Button(actions, text="Annuler", command=dialog.destroy).pack(side="right", padx=8)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Return>", lambda _event: confirm())
        self._center_dialog(dialog)
        dialog.deiconify()
        dialog.grab_set()
        picker.focus_set()
        self.root.wait_window(dialog)
        return result[0] if result else None

    def _build_saved_decks_tab(self) -> None:
        self.saved_decks_view = tk.StringVar(master=self.root, value="grid")
        self.saved_decks_columns = 0
        self.saved_decks_generation = None
        self.saved_decks_records = []
        self.saved_decks_by_path = {}
        self.saved_decks_loading = False
        self.saved_decks_reload_requested = False
        self.saved_decks_summary = ""
        self.saved_decks_title_buttons = []
        self.saved_decks_photos = {}
        self.saved_decks_image_labels = {}
        self.saved_decks_message = tk.StringVar(master=self.root, value="")
        header = ttk.Frame(self.decks_tab, style="App.TFrame")
        header.pack(fill="x")
        ttk.Label(header, text="Decks enregistrés", style="Heading.TLabel").pack(side="left")
        for value, label in (("grid", "Grille"), ("list", "Liste")):
            ttk.Radiobutton(
                header, text=label, value=value, variable=self.saved_decks_view,
                command=self._render_saved_decks,
            ).pack(side="right", padx=4)
        ttk.Label(self.decks_tab, textvariable=self.saved_decks_message,
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 5))
        self.saved_decks_progress = ttk.Progressbar(
            self.decks_tab, style="Accent.Horizontal.TProgressbar",
        )
        body = self.saved_decks_scroll = ttk.Frame(self.decks_tab, style="App.TFrame")
        body.pack(fill="both", expand=True)
        self.saved_decks_canvas = tk.Canvas(
            body, highlightthickness=0, borderwidth=0, background=self.ui_colors["surface_alt"]
        )
        bar = ttk.Scrollbar(body, orient="vertical", command=self.saved_decks_canvas.yview)
        self.saved_decks_canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.saved_decks_canvas.pack(side="left", fill="both", expand=True)
        self.saved_decks_body = ttk.Frame(self.saved_decks_canvas, style="App.TFrame")
        self.saved_decks_window = self.saved_decks_canvas.create_window(
            0, 0, anchor="nw", window=self.saved_decks_body,
        )
        self.saved_decks_body.bind("<Configure>", lambda _event: self.saved_decks_canvas.configure(
            scrollregion=self.saved_decks_canvas.bbox("all")))
        self.saved_decks_canvas.bind("<Configure>", self._resize_saved_decks)
        self.saved_decks_canvas.bind("<MouseWheel>", lambda event: self.saved_decks_canvas.yview_scroll(
            -int(event.delta / 120), "units"))

    def _resize_saved_decks(self, event) -> None:
        self.saved_decks_canvas.itemconfigure(self.saved_decks_window, width=event.width)
        columns = max(1, event.width // 230)
        if self.saved_decks_view.get() == "grid" and columns != self.saved_decks_columns:
            self._render_saved_decks()
        elif self.saved_decks_view.get() == "list":
            self._fit_saved_deck_titles(event.width)

    def _analysis_model(self) -> DeckAnalysisViewModel:
        """Analysis sources, each with its own cache folder and pace."""
        session = requests.Session()
        folder = CACHE_DIR / "analysis"
        day = 86400.0
        return DeckAnalysisViewModel(Services(
            oracle=ScryfallOracle(CachedJsonClient(
                session, folder / "scryfall", label="Scryfall", interval=0.1,
                ttl_seconds=7 * day)),
            stats=EdhrecStats(CachedJsonClient(
                session, folder / "edhrec", label="EDHREC", interval=0.5,
                ttl_seconds=7 * day)),
            combos=CommanderSpellbook(CachedJsonClient(
                session, folder / "spellbook", label="Commander Spellbook", interval=1.0,
                ttl_seconds=day)),
            images=ScryfallCardImages(CachedJsonClient(
                session, folder / "prints", label="Scryfall", interval=0.1,
                ttl_seconds=30 * day), session, folder / "images"),
        ))

    def _analysis_tab_changed(self, _event=None) -> None:
        if self.notebook.select() == str(self.analysis_tab):
            self.analysis_tab.activate()

    def _apply_analysis_changes(self, removed: list[str], added: list[str]) -> None:
        """Apply the simulated swaps: one copy less of each cut, then add the new cards."""
        if not self._can_add_cards():
            self.status.set("Attends la fin du traitement en cours avant d'appliquer les échanges.")
            return
        for name in removed:
            item = next((item for item in self.card_items
                         if item.get("name") == name and item.get("quantity", 0) > 0), None)
            if item is not None:
                self._set_preview_quantity(item, item["quantity"] - 1, keep_visible=True)
        if added:
            self._start_add_cards("\n".join(f"1 {name}" for name in added))
        self.status.set(f"Échanges appliqués : {len(removed)} retrait(s), {len(added)} ajout(s).")
        self.notebook.select(self.prep_tab)

    def _saved_decks_tab_changed(self, _event=None) -> None:
        if self.notebook.select() == str(self.decks_tab) and not self.saved_decks_loading:
            self._refresh_saved_decks()

    def _refresh_saved_decks(self) -> None:
        if self.clearing_cache:
            return
        if self.saved_decks_loading:
            self.saved_decks_reload_requested = True
            return
        self.saved_decks_loading = True
        generation = self.saved_decks_generation = object()
        self.saved_decks_message.set("Recherche des decks enregistrés…")
        self.saved_decks_progress.configure(mode="indeterminate", value=0)
        self.saved_decks_progress.pack(before=self.saved_decks_scroll, fill="x", pady=(0, 5))
        self.saved_decks_progress.start(12)
        threading.Thread(target=self._saved_decks_worker, args=(None, generation), daemon=True).start()

    def _load_saved_deck_cover(self, uri: str) -> bytes | None:
        path = generator.preview_image_path(PREVIEW_DIR, uri)
        try:
            with requests.Session() as session:
                self._download_preview_file(uri, path, session, defer_requests=False)
            stat = path.stat()
            return saved_deck_thumbnail(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError):
            return None

    def _saved_decks_worker(self, directory: Path | None, generation: object) -> None:
        last_update = 0.0

        def progress(stage, done, total):
            nonlocal last_update
            now = time.monotonic()
            if done in (0, total) or now - last_update >= 0.075:
                self.events.put(("saved_decks_progress", (generation, stage, done, total)))
                last_update = now

        try:
            directory = self._default_decks_directory() if directory is None else directory
            saved, invalid = saved_decks.load_saved_decks(
                directory, index_path=CACHE_DIR / "saved-decks-index.json",
                progress=lambda done, total: progress("Lecture des decks", done, total),
            )
            records = []
            covers = defaultdict(list)
            for path, card, colors in saved:
                try:
                    uri = preview_uri(card, 0) if card else None
                except (AttributeError, IndexError, KeyError, TypeError, ValueError):
                    uri = None
                records.append({"path": path, "title": path.stem, "uri": uri, "image": None,
                                "colors": colors})
                if uri:
                    covers[uri].append(path)
            self.events.put(("saved_decks_loaded", (generation, records, invalid, None)))
            if covers and not self.closed:
                total = sum(map(len, covers.values()))
                progress("Chargement des couvertures", 0, total)
                done = 0
                with ThreadPoolExecutor(max_workers=4) as executor:
                    pending = {executor.submit(self._load_saved_deck_cover, uri): paths
                               for uri, paths in covers.items()}
                    for future in as_completed(pending):
                        if self.closed:
                            for task in pending:
                                task.cancel()
                            return
                        image = future.result()
                        for path in pending[future]:
                            self.events.put(("saved_deck_image", (generation, path, image)))
                            done += 1
                        progress("Chargement des couvertures", done, total)
        except OSError as exc:
            self.events.put(("saved_decks_loaded", (generation, [], 0, str(exc))))
        finally:
            self.events.put(("saved_decks_finished", (generation,)))

    def _update_saved_decks_progress(self, generation, stage, done, total) -> None:
        if generation is not self.saved_decks_generation or not self.saved_decks_loading:
            return
        bar = self.saved_decks_progress
        if str(bar.cget("mode")) != "determinate":
            bar.stop()
        bar.configure(mode="determinate", maximum=max(total, 1), value=done)
        self.saved_decks_message.set(f"{stage} · {done}/{total}")

    def _finish_saved_decks_load(self, generation) -> None:
        if generation is not self.saved_decks_generation:
            return
        self.saved_decks_loading = False
        self.saved_decks_progress.stop()
        self.saved_decks_progress.pack_forget()
        self.saved_decks_message.set(self.saved_decks_summary)
        if self.saved_decks_reload_requested:
            self.saved_decks_reload_requested = False
            self._refresh_saved_decks()

    def _saved_decks_loaded(self, generation, records, invalid, error) -> None:
        if generation is not self.saved_decks_generation:
            return
        previous_records = self.saved_decks_records
        for record in records:
            previous = self.saved_decks_by_path.get(record["path"])
            if previous is not None and previous["uri"] == record["uri"]:
                record["image"] = previous["image"]
        self.saved_decks_records = records
        self.saved_decks_by_path = {record["path"]: record for record in records}
        if error:
            message = f"Impossible de lire les decks : {error}"
        elif not records:
            message = "Aucun deck enregistré dans le dossier decks."
        else:
            message = f"{len(records)} deck(s) enregistré(s)."
        if invalid:
            message += f" {invalid} fichier(s) invalide(s) ignoré(s)."
        self.saved_decks_summary = message
        self.saved_decks_message.set(message)
        if records != previous_records:
            self._render_saved_decks()

    def _saved_deck_image(self, generation, path, image) -> None:
        if generation is not self.saved_decks_generation:
            return
        record = self.saved_decks_by_path.get(path)
        if record is None:
            return
        if image is not None and image == record["image"]:
            return
        record["image"] = image
        label = self.saved_decks_image_labels.get(path)
        if label and label.winfo_exists():
            if image is None:
                label.configure(image="", text="Visuel indisponible")
                self.saved_decks_photos.pop(path, None)
                return
            try:
                photo = ImageTk.PhotoImage(data=image, master=self.root)
                self.saved_decks_photos[path] = photo
                label.configure(image=photo, text="")
            except tk.TclError:
                pass

    def _fit_saved_deck_titles(self, width: int) -> None:
        if not self.saved_decks_title_buttons:
            return
        style = ttk.Style(self.root)
        font = tkfont.Font(self.root, font=style.lookup("TButton", "font") or "TkDefaultFont")
        grid = self.saved_decks_view.get() == "grid"
        # Reserve the tile and button padding, the cover in list mode and mana icons.
        available = 176 if grid else max(0, width - 255)
        for button, title, icon_width in self.saved_decks_title_buttons:
            space = available - icon_width
            if font.measure(title) <= space:
                text = title
            elif font.measure("…") <= space:
                count = bisect_right(range(len(title)), space,
                                     key=lambda n: font.measure(title[:n] + "…"))
                text = title[:max(0, count - 1)].rstrip() + "…"
            else:
                text = ""
            if button.cget("text") != text:
                button.configure(text=text)

    def _render_saved_decks(self) -> None:
        for widget in self.saved_decks_body.winfo_children():
            widget.destroy()
        self.saved_decks_photos.clear()
        self.saved_decks_image_labels.clear()
        self.saved_decks_title_buttons.clear()
        grid = self.saved_decks_view.get() == "grid"
        columns = max(1, self.saved_decks_canvas.winfo_width() // 230) if grid else 1
        previous = self.saved_decks_columns
        self.saved_decks_columns = columns
        for column in range(max(previous, columns)):
            self.saved_decks_body.columnconfigure(column, weight=int(not grid and column == 0))
        for index, record in enumerate(self.saved_decks_records):
            tile = ttk.Frame(self.saved_decks_body, padding=8, style="Card.TFrame",
                             width=220 if grid else 1, height=340 if grid else 1)
            if grid:
                tile.pack_propagate(False)
            tile.grid(row=index // columns, column=index % columns,
                      sticky="n" if grid else "ew", padx=4, pady=4)
            photo = None
            if record["image"]:
                try:
                    photo = ImageTk.PhotoImage(data=record["image"], master=self.root)
                    self.saved_decks_photos[record["path"]] = photo
                except tk.TclError:
                    pass
            image_label = ttk.Label(
                tile, image=photo or "", text=("" if photo else
                    "Chargement…" if record["uri"] and self.saved_decks_loading
                    else "Visuel indisponible"),
                style="Surface.TLabel",
            )
            self.saved_decks_image_labels[record["path"]] = image_label
            image_label.pack(side="top" if grid else "left", padx=8, pady=4)
            button = ttk.Button(tile, command=lambda path=record["path"]:
                                self._open_saved_deck(path))
            button.action_hint_text = record["title"]
            tags = button.bindtags()
            button.bindtags((tags[0], "DeckAction", *tags[1:]))
            icon_width = 0
            colors = record.get("colors", ())
            if colors and all(symbol in self.list_mana_icons for symbol in colors):
                icons = Image.new("RGBA", (18 * len(colors) - 2, 16))
                for position, symbol in enumerate(colors):
                    icons.paste(self.list_mana_icons[symbol], (18 * position, 0))
                button.color_photo = ImageTk.PhotoImage(icons, master=self.root)
                button.configure(image=button.color_photo, compound="right")
                icon_width = icons.width + 6
                icons.close()
            self.saved_decks_title_buttons.append((button, record["title"], icon_width))
            button.pack(side="top" if grid else "left", fill="x", expand=True)
            image_label.bind("<Button-1>", lambda _event, path=record["path"]: self._open_saved_deck(path))
            for widget in (tile, image_label, button):
                widget.bind("<MouseWheel>", lambda event: self.saved_decks_canvas.yview_scroll(
                    -int(event.delta / 120), "units"))

        self._fit_saved_deck_titles(self.saved_decks_canvas.winfo_width())

    def _open_saved_deck(self, path: Path) -> None:
        if self._cache_is_clearing():
            return
        if self.progress_started is not None:
            messagebox.showinfo("Traitement en cours", "Arrête le traitement avant d’ouvrir un deck.",
                                parent=self.root)
            return
        self._restore_session_file(path)

    def _browse_session(self) -> None:
        if self._cache_is_clearing():
            return
        if self.progress_started is not None:
            messagebox.showinfo("Traitement en cours", "Arrête le traitement avant d’ouvrir un deck.", parent=self.root)
            return
        path = filedialog.askopenfilename(
            parent=self.root, title="Ouvrir un deck",
            initialdir=str(self._default_decks_directory()),
            filetypes=[("Deck Phyrexian Duplicator", "*.json")],
        )
        if path:
            self._restore_session_file(Path(path))

    def _offer_session_resume(self, path: Path) -> None:
        """At startup, ask whether to resume the last deck or start a new one."""
        try:
            data = deck_session.load_session(path)
            saved_at = datetime.fromtimestamp(path.stat().st_mtime)
        except (OSError, ValueError) as exc:
            # Set the file aside: the next close would otherwise overwrite it.
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            kept = path.with_name(f"{path.stem}.illisible-{stamp}{path.suffix}")
            try:
                path.replace(kept)
            except OSError as move_error:
                self._append_log(
                    f"[SAUVEGARDE] Dernier deck illisible ({exc}) et impossible à mettre "
                    f"de côté ({move_error}) : il sera remplacé à la fermeture."
                )
                return
            self._append_log(f"[SAUVEGARDE] Dernier deck illisible, conservé dans {kept} : {exc}")
            return
        summary = deck_session.describe_session(data)
        if summary is None:
            return
        resume = self._ask_resume_session(summary, saved_at.strftime("%d/%m/%Y à %H:%M"))
        if self.closed:
            return  # The main window was closed while the prompt was open.
        if resume:
            self._apply_session(data)
        else:
            self.status.set("Nouveau deck.")

    def _ask_resume_session(self, summary: str, saved_at: str) -> bool:
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("Reprendre le dernier deck ?")
        dialog.resizable(False, False)
        if self.root.winfo_viewable():
            dialog.transient(self.root)
        resume = tk.BooleanVar(master=dialog, value=False)
        form = ttk.Frame(dialog, padding=18, style="Section.TFrame")
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="Reprendre le dernier deck ?", style="SectionTitle.TLabel").pack(anchor="w")
        ttk.Label(form, text=f"Enregistré le {saved_at}", style="SurfaceMuted.TLabel").pack(
            anchor="w", pady=(2, 10),
        )
        ttk.Label(form, text=summary, justify="left", style="Surface.TLabel").pack(anchor="w")
        ttk.Label(
            form, style="SurfaceMuted.TLabel", wraplength=440, justify="left",
            text="Avec « Nouveau deck », ce travail sera remplacé à la prochaine fermeture. "
                 "Pour le garder, reprends-le puis utilise « Enregistrer le deck ».",
        ).pack(anchor="w", pady=(10, 0))

        def choose(value: bool) -> None:
            resume.set(value)
            dialog.destroy()

        actions = ttk.Frame(form, style="Surface.TFrame")
        actions.pack(fill="x", pady=(16, 0))
        resume_button = self._icon_button(
            actions, "file-open", text="Reprendre le dernier deck", command=lambda: choose(True),
            compound="left", style="Compact.Accent.TButton",
        )
        resume_button.pack(side="right")
        new_button = self._icon_button(
            actions, "plus", text="Nouveau deck", command=lambda: choose(False), compound="left",
        )
        new_button.pack(side="right", padx=(0, 8))
        self.resume_dialog_buttons = {"resume": resume_button, "new": new_button}
        dialog.protocol("WM_DELETE_WINDOW", lambda: choose(False))
        dialog.bind("<Escape>", lambda _event: choose(False))
        dialog.bind("<Return>", lambda _event: choose(True))
        self._center_dialog(dialog)
        dialog.deiconify()
        dialog.grab_set()
        resume_button.focus_set()
        self.root.wait_window(dialog)
        self.resume_dialog_buttons = {}
        if self.closed:
            return False
        return resume.get()

    def _restore_session_file(self, path: Path) -> None:
        try:
            data = deck_session.load_session(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Ouverture impossible", str(exc), parent=self.root)
            return
        self._apply_session(data)

    def _apply_session(self, data: dict) -> None:
        self.mode.set("moxfield" if data.get("is_url") else "decklist")
        self.deck_text.delete("1.0", "end")
        self.deck_text.insert("1.0", data["source"])
        self.moxfield_url.set(data["url"])
        self._switch_source()
        self.include_tokens.set(data.get("include_tokens", True))
        self.language_fr.set("fr" in data.get("languages", ["fr", "en"]))
        self.language_en.set("en" in data.get("languages", ["fr", "en"]))
        self.output_dir.set(str(FOLDER_CHOICES.get("downloads", data["output"])))
        self.pdf_name.set(data["pdf_name"])
        self.auto_pdf_name = data["auto_pdf_name"]
        self.custom_back_uri.set(data.get("custom_back", ""))
        if self.custom_back_uri.get():
            try:
                back = deck_session._local_path(self.custom_back_uri.get())
                self.custom_back_dpi = generator.image_dpi(back)
                self.custom_back_label.set(f"Dos personnalisé · {self.custom_back_dpi:.0f} DPI")
            except (OSError, ValueError):
                self.custom_back_label.set("Dos personnalisé indisponible")
        else:
            self._use_default_back()
        self.prepared = False
        self._clear_preview()
        self.rows = []
        self._update_export_buttons()
        result = data.get("deck")
        if result is not None:
            self._install_preparation(result, restored=True)
            self.quality_enabled = True
            self._schedule_quality_refresh()
            self.status.set("Deck restauré.")
        pending = data.get("pending")
        if pending and pending["append"] and self.prepared:
            self._start_add_cards(pending["source"])
        elif pending and not pending["append"]:
            self.resume_items = (data.get("partial_cards", []), data.get("partial_tokens", []))
            self._start_preparation(
                pending["source"], pending["is_url"], pending["include_tokens"], set(pending["languages"]),
            )

    @staticmethod
    def _partial_card_key(item: dict) -> tuple[object, object]:
        return item.get("index"), item.get("name")

    @staticmethod
    def _restore_partial_editions(items, saved_items, key) -> None:
        by_key = {key(item): item for item in saved_items}
        for item in items:
            saved = by_key.get(key(item))
            if saved is None:
                continue
            merged = {card["id"]: card for card in item["candidates"]}
            merged.update((card["id"], card) for card in saved["candidates"])
            item["candidates"] = list(merged.values())
            for field in ("selected", "quantity", "face_mode", "copy_printing_ids"):
                if field in saved:
                    item[field] = saved[field]

    def _can_add_cards(self) -> bool:
        return (self.prepared and not self.adding_cards and not self.clearing_cache
                and not self.checking_preparation
                and not self.waiting_export_checks and self.progress_phase != "PDF"
                and self.process is None)

    def _start_add_cards(self, source: str) -> None:
        self.adding_cards = True
        self.pending_preparation = {
            "source": source, "is_url": False, "include_tokens": self.prepared_include_tokens,
            "languages": sorted(self.prepared_languages), "append": True,
        }
        self.preparation_cancel = threading.Event()
        self.stop_preparation_button.grid()
        self.prepare_button.configure(state="disabled")
        self._update_export_buttons()
        self._start_progress("Lecture des cartes à ajouter…", phase="Ajout")
        self.worker = threading.Thread(
            target=self._prepare_worker,
            args=(source, False, self.prepared_include_tokens, set(self.prepared_languages)),
            kwargs={"append": True, "cancel": self.preparation_cancel}, daemon=True,
        )
        self.worker.start()

    def _cache_is_clearing(self) -> bool:
        if self.clearing_cache:
            self.status.set("Attends la fin de la suppression du cache.")
        return self.clearing_cache

    def prepare(self):
        if self.adding_cards or (self.worker and self.worker.is_alive()) or self._cache_is_clearing():
            return
        if self.mode.get() == "moxfield":
            source = self.moxfield_url.get().strip()
            if not source.startswith(("https://", "http://")):
                messagebox.showerror(
                    "URL invalide", "Colle une URL complète de deck public Moxfield, Archidekt ou EDHREC.",
                    parent=self.root,
                )
                return
            try:
                from src.app.infra.deck_sources import deck_endpoint
                deck_endpoint(source)
            except ValueError as exc:
                messagebox.showerror("URL invalide", str(exc), parent=self.root)
                return
            is_url = True
        else:
            source = self.deck_text.get("1.0", "end-1c").strip()
            if not source:
                messagebox.showerror(
                    "Decklist vide", "Colle une decklist avant de préparer les visuels.",
                    parent=self.root,
                )
                return
            try:
                generator.parse_list_text(source, allow_bare_names=True)
            except ValueError as exc:
                messagebox.showwarning("Decklist invalide", str(exc), parent=self.root)
                return
            is_url = False
        self._start_preparation(
            source, is_url, self.include_tokens.get(),
            {lang for lang, var in (("fr", self.language_fr), ("en", self.language_en)) if var.get()},
        )

    def _start_preparation(self, source, is_url, include_tokens, allowed_languages):
        self.pending_preparation = {
            "source": source, "is_url": is_url, "include_tokens": include_tokens,
            "languages": sorted(allowed_languages), "append": False,
        }
        self._set_settings_expanded(False)
        self.prepared = False
        self.prepare_button.configure(state="disabled")
        self._update_export_buttons()
        self.preview_summary.configure(text="Les visuels apparaissent à mesure qu’ils sont prêts.")
        self._clear_preview()
        self._start_progress(
            "Import du deck…" if is_url else "Lecture de la decklist…",
            phase="Préparation",
        )
        self.preparation_loading = True
        self.preparation_cancel = threading.Event()
        self.stop_preparation_button.grid()
        self.quality_enabled = True
        self.worker = threading.Thread(target=self._prepare_worker,
                                       args=(source, is_url, include_tokens, allowed_languages),
                                       kwargs={"cancel": self.preparation_cancel}, daemon=True)
        self.worker.start()

    def _stop_current_work(self):
        if self.progress_phase == "PDF":
            if self.export_cancel is not None:
                self.export_cancel.set()
            if self.process is not None and self.process.poll() is None:
                self._terminate_process_async(self.process)
            self.stop_preparation_button.state(["disabled"])
            self.status.set("Arrêt de la génération…")
        elif self.prepared and (self.checking_preparation or self.waiting_export_checks):
            self._stop_visual_checks()
        else:
            self._stop_preparation()

    @staticmethod
    def _terminate_process_async(process: subprocess.Popen[str]) -> None:
        # taskkill is a process of its own: keep the UI thread responsive.
        threading.Thread(target=terminate_process_tree, args=(process,), daemon=True).start()

    def _stop_visual_checks(self):
        self.checking_preparation = False
        self.waiting_export_checks = False
        self.preparation_cancel = None
        self.preview_generation = object()
        self.preview_jobs.discard_pending()
        self.quality_pending.clear()
        if self.quality_job is not None:
            self.root.after_cancel(self.quality_job)
            self.quality_job = None
        for item in (*self.card_items, *self.token_items):
            item.pop("dpi_scan_token", None)
            item.pop("dpi_scan_started", None)
            item.pop("placeholder_search_state", None)
            item.pop("low_res_followup_started", None)
            item.pop("preview_requested", None)
        self._end_progress("Vérification arrêtée. Le deck est conservé.", success=False)
        self._update_export_buttons()

    def _stop_preparation(self):
        cancel = self.preparation_cancel
        if cancel is None:
            return
        cancel.set()
        self.pending_preparation = None
        self.resume_items = None
        self.preparation_cancel = None
        self.worker = None
        self.stop_preparation_button.grid_remove()
        self.prepare_button.configure(state="normal")
        if self.adding_cards:
            self.adding_cards = False
            self._end_progress("Ajout arrêté.", success=False)
            self._update_export_buttons()
            return
        self.prepared = False
        self._clear_preview()
        self._set_settings_expanded(True)
        self.preview_summary.configure(text="Aucun deck préparé.")
        self._end_progress("Chargement arrêté.", success=False)
        self._update_export_buttons()

    def _prepare_worker(self, source: str, is_url: bool, include_tokens: bool,
                        allowed_languages: set[str], *, append: bool = False,
                        cancel: threading.Event | None = None):
        def stopped():
            return cancel is not None and cancel.is_set()

        def emit(event):
            if not stopped():
                self.events.put(event if cancel is None else ("preparation_event", (cancel, event)))

        try:
            if is_url:
                with requests.Session() as session:
                    session.headers.update(generator.HEADERS)
                    parsed = generator.parse_deck_url(source, session, self.api_logger)
            elif append:
                parsed = [row for row in generator.parse_list_text(source, allow_bare_names=True)
                          if row["quantity"] > 0]
            else:
                parsed = generator.parse_list_text(source, allow_bare_names=True)
            if stopped():
                return
            rows, related = generator.split_token_rows(parsed)
            if not rows and not related:
                raise ValueError("Aucune carte n'a été reconnue dans la decklist.")
            catalog = (self.prepared_catalog if append else None) or generator.GathererCatalog(
                CACHE_DIR, self.api_logger
            )
            indexed_rows = defaultdict(list)
            for index, row in enumerate(rows):
                indexed_rows[generator.norm(row["input_name"])].append((index, row))
            card_total = len(rows)
            gatherer_total = len(indexed_rows)
            names = (entries[0][1]["input_name"] for key, entries in indexed_rows.items()
                     if key not in BASIC_LAND_NAMES and not key.startswith("snow covered "))
            # Basic lands can fill several pages on their own.
            groups = (
                [group for group in batched(names, SCRYFALL_GROUP_SIZE) if len(group) > 1]
                if gatherer_total >= SCRYFALL_GROUP_SIZE else []
            )
            gathered = groups_done = cards_done = 0
            checking_cards = True
            progress_lock = threading.Lock()
            card_end = 73 if include_tokens else 92
            prefetch_jobs = {}

            def report_cards():
                # Late batches must not replace the status for the tokens.
                if not checking_cards:
                    return
                group_share = 7 if groups else 0
                percent = (3 + 12 * gathered / gatherer_total
                           + (card_end - 15 - group_share) * cards_done / card_total)
                message = f"Préparation des cartes {cards_done}/{card_total} · Gatherer {gathered}/{gatherer_total}"
                if groups:
                    percent += group_share * groups_done / len(groups)
                    message += f" · Scryfall {groups_done}/{len(groups)} lots"
                else:
                    message += " · Vérification Scryfall"
                emit(("prepare_progress", (percent, message)))

            def prefetch_editions(group):
                nonlocal groups_done
                if stopped():
                    return
                try:
                    generator.prefetch_scryfall_printings(
                        group, CACHE_DIR, generator.metadata_session(catalog), self.api_logger,
                        languages=allowed_languages | ({"en"} if include_tokens else set()),
                    )
                finally:
                    with progress_lock:
                        groups_done += 1
                        report_cards()

            def prepare_entry(index, row, printings, gatherer_error):
                nonlocal cards_done
                if stopped():
                    return None, {}
                name = next((card.get("oracleName") for card in printings
                             if card.get("oracleName")), row["input_name"])
                prefetch = (
                    prefetch_jobs.get(generator.norm(name))
                    or prefetch_jobs.get(generator.norm(row["input_name"]))
                )
                if prefetch is not None:
                    try:
                        prefetch.result()
                    except OSError as exc:
                        self.api_logger.write(f"[AVERTISSEMENT] Cache Scryfall ignoré : {exc}")
                item = self._prepare_card(catalog, row, index, printings, gatherer_error,
                                          allowed_languages)
                is_token = classify_resolved_token(item)
                if is_token:
                    # A token entered as an ordinary deck line bypasses _prepare_token.
                    editions = generator.wizards_printings(item, item["candidates"], self.api_logger)
                    if editions:
                        choices = gui_candidates(item["candidates"] + editions, allowed_languages)
                        if choices:
                            selected, warning = generator.choose_token_printing(choices)
                            item.update(candidates=choices, selected=selected, warning=warning)
                if not append and not is_token:
                    emit(("prepared_item", dict(item)))
                refs = generator.related_token_refs(
                    catalog, item["selected"] or {"name": name}, item["candidates"]
                ) if include_tokens and not is_token else {}
                with progress_lock:
                    cards_done += 1
                    report_cards()
                return item, refs

            if rows:
                report_cards()
            cards = []
            card_rows = []
            tokens = []
            with (
                ThreadPoolExecutor(max_workers=PREPARATION_WORKERS,
                                   thread_name_prefix="préparation") as pool,
                ThreadPoolExecutor(max_workers=2, thread_name_prefix="prélecture-scryfall") as prefetch,
            ):
                for group in groups:
                    work = prefetch.submit(prefetch_editions, group)
                    for name in group:
                        prefetch_jobs[generator.norm(name)] = work
                card_jobs = {}
                # Keep the source order for token precedence and export.
                for name, printings, gatherer_error in catalog.iter_printings(
                    [row["input_name"] for row in rows], cancel=cancel
                ):
                    if stopped():
                        return
                    with progress_lock:
                        gathered += 1
                        report_cards()
                    for index, row in indexed_rows[generator.norm(name)]:
                        card_jobs[index] = pool.submit(prepare_entry, index, row, printings, gatherer_error)
                for index in sorted(card_jobs):
                    item, refs = card_jobs[index].result()
                    if stopped():
                        return
                    if item.get("kind") == "token":
                        if existing := matching_prepared_token(tokens, item):
                            existing["quantity"] = max(existing["quantity"], item["quantity"])
                        else:
                            tokens.append(item)
                    else:
                        cards.append(item)
                        card_rows.append(rows[index])
                    related.extend(refs.values())
                with progress_lock:
                    checking_cards = False

                if related:
                    exact_ids = dict.fromkeys(ref["scryfall_id"] for ref in related if ref.get("scryfall_id"))
                    exact_total = len(exact_ids)
                    emit(("prepare_progress", (
                        73, f"Identification des tokens · Scryfall 0/{exact_total}" if exact_total else
                        "Identification des tokens à partir du deck…"
                    )))
                    refs_done = 0

                    def lookup_printing(card_id):
                        nonlocal refs_done
                        if stopped():
                            return None
                        printing = generator.scryfall_card_by_id(
                            card_id, CACHE_DIR, generator.metadata_session(catalog), self.api_logger)
                        with progress_lock:
                            refs_done += 1
                            emit(("prepare_progress", (73 + 8 * refs_done / exact_total,
                                f"Identification des tokens · Scryfall {refs_done}/{exact_total}")))
                        return printing

                    identified = dict(zip(exact_ids, pool.map(lookup_printing, exact_ids), strict=True))
                    token_refs = generator.resolve_token_refs(related, identified.get)
                    token_total = len(token_refs)
                    if token_total:
                        emit(("prepare_progress", (
                            81, f"Préparation des tokens 0/{token_total} · Gatherer, Scryfall et Wizards"
                        )))
                    tokens_done = 0

                    def prepare_token(ref):
                        nonlocal tokens_done
                        if stopped():
                            return None
                        token = self._prepare_token(catalog, ref, allowed_languages)
                        with progress_lock:
                            tokens_done += 1
                            emit(("prepare_progress", (81 + 11 * tokens_done / token_total,
                                f"Préparation des tokens {tokens_done}/{token_total} · {ref['name']}")))
                        return token

                    for token in pool.map(prepare_token, token_refs):
                        if stopped():
                            return
                        if existing := matching_prepared_token(tokens, token):
                            existing["quantity"] = max(existing["quantity"], token["quantity"])
                        else:
                            tokens.append(token)
            if not append:
                for token in tokens:
                    emit(("prepared_item", dict(token)))
            emit(("prepare_progress", (92, "Mise en place des aperçus…")))
            result = {"rows": card_rows, "cards": cards, "tokens": tokens,
                      "include_tokens": include_tokens, "languages": sorted(allowed_languages),
                      "source": source, "is_url": is_url, "catalog": catalog}
            emit(("cards_added" if append else "prepared", result))
        except Exception as exc:
            emit(("add_cards_error" if append else "prepare_error", str(exc)))

    def _prepare_card(self, catalog, row: dict, index: int, printings: list[dict],
                      gatherer_error: requests.RequestException | None,
                      allowed_languages: set[str]) -> dict:
        session = generator.metadata_session(catalog)
        editions = {card["id"]: card for card in printings if card.get("id")}
        searched = set()
        input_name = row["input_name"]
        search_name = input_name
        if " // " not in input_name:
            search_name = next(
                (card["oracleName"] for card in printings if card.get("oracleName")), input_name
            )
        if gatherer_error:
            self.api_logger.write(
                f"[AVERTISSEMENT] Recherche initiale Gatherer indisponible pour « {input_name} » : {gatherer_error}"
            )

        def load_editions(name, languages):
            for language in ("fr", "en"):
                if language not in languages or (name, language) in searched:
                    continue
                searched.add((name, language))
                try:
                    gathered = generator.printings_for_language(catalog, name, language)
                except requests.RequestException as exc:
                    self.api_logger.write(
                        f"[AVERTISSEMENT] Recherche Gatherer {language.upper()} échouée pour « {name} » : {exc}"
                    )
                else:
                    for card in gathered:
                        editions.setdefault(card["id"], card)
                try:
                    scryfall = generator.scryfall_printings_for_name(
                        name, language, CACHE_DIR, session, self.api_logger
                    )
                except requests.RequestException as exc:
                    self.api_logger.write(
                        f"[AVERTISSEMENT] Recherche Scryfall {language.upper()} échouée pour « {name} » : {exc}"
                    )
                else:
                    editions.update((card["id"], card) for card in scryfall)

        def complete_localized_lookup(languages):
            # A pasted French name can resolve through Scryfall even when it
            # yields no Gatherer match. The exact translated result identifies
            # the English name needed to list all printings on both sites.
            canonical = next((
                card["name"] for card in editions.values()
                if card.get("name") and card.get("printed_name")
                and generator.norm(card["printed_name"]) == generator.norm(input_name)
                and generator.norm(card["name"]) != generator.norm(search_name)
            ), None)
            if canonical:
                load_editions(canonical, languages)

        def printable_in(languages):
            return gui_candidates(
                [card for card in editions.values() if generator.has_printable_image(card)], languages
            )

        load_editions(search_name, allowed_languages)
        complete_localized_lookup(allowed_languages)
        candidates = printable_in(allowed_languages)
        fallback_used = False
        if not candidates:
            fallback_languages = {"fr", "en"}
            load_editions(search_name, fallback_languages)
            complete_localized_lookup(fallback_languages)
            candidates = printable_in(allowed_languages)
            if not candidates:
                candidates = printable_in(fallback_languages)
                fallback_used = bool(candidates)

        if not candidates:
            try:
                canonical = generator.scryfall_alternate_name(
                    input_name, CACHE_DIR, session, self.api_logger
                )
            except (requests.RequestException, ValueError) as exc:
                self.api_logger.write(
                    f"[AVERTISSEMENT] Recherche du nom alternatif échouée "
                    f"pour « {input_name} » : {exc}"
                )
            else:
                if canonical:
                    self.api_logger.write(f"[NOM ALTERNATIF] {input_name} → {canonical}")
                    load_editions(canonical, {"fr", "en"})
                    candidates = printable_in(allowed_languages)
                    if not candidates:
                        candidates = printable_in({"fr", "en"})
                        fallback_used = bool(candidates)
        localized_placeholder_seen = any(generator.is_localized_placeholder(card)
                                         for card in editions.values())
        selected, warning = generator.choose_from_printings(candidates) if candidates else (
            None, "Aucune impression FR/EN avec image disponible dans Gatherer ou Scryfall.")
        if fallback_used:
            warning = "Aucune image dans les langues demandées; variantes FR/EN ajoutées en secours."
        item = {"kind": "card", "index": index, "name": row["input_name"],
                "quantity": row["quantity"], "board": row.get("board", "mainboard"),
                "candidates": candidates, "selected": selected, "warning": warning,
                "localized_placeholder_seen": localized_placeholder_seen}
        return item

    def _prepare_token(self, catalog, ref: dict, allowed_languages: set[str]) -> dict:
        candidates = self._token_printings(catalog, ref, allowed_languages)
        selected, warning = generator.choose_token_printing(candidates)
        # Preserve the explicit Moxfield printing when its language already won.
        exact = ref.get("printing")
        if (selected and ref.get("source") in {"Moxfield", "Archidekt"} and exact
                and exact.get("lang") == selected.get("lang")
                and generator.has_printable_image(exact)):
            selected = exact
        if selected and selected.get("lang") not in allowed_languages:
            warning = "Aucun token dans les langues demandées; variantes FR/EN ajoutées en secours."
        if not selected:
            warning = "Token identifié, mais aucun visuel FR/EN disponible."
            self.api_logger.write(f"[AVERTISSEMENT TOKEN] {ref['name']} : {warning}")
        return {
            "kind": "token", "board": "token",
            "name": (selected or {}).get("printed_name") or ref["name"],
            "search_name": ref["name"], "quantity": ref.get("quantity", 1),
            "oracle_id": ref.get("oracle_id"), "scryfall_id": ref.get("scryfall_id"),
            "id": ref.get("id"), "source": ref.get("source"), "printing": exact,
            "candidates": candidates, "selected": selected, "warning": warning,
        }

    def _token_printings(self, catalog, ref: dict, languages: set[str]) -> list[dict]:
        session = generator.metadata_session(catalog)
        name = ref["name"]
        exact = ref.get("printing")
        options = [exact] if exact else []

        def load_editions(requested: set[str]) -> None:
            oracle = exact.get("oracle_id") if exact else None
            for language in sorted(requested):
                try:
                    gathered = generator.printings_for_language(catalog, name, language)
                except requests.RequestException as exc:
                    self.api_logger.write(
                        f"[AVERTISSEMENT TOKEN] Gatherer {language.upper()} indisponible pour {name} : {exc}"
                    )
                else:
                    options.extend(card for card in gathered if generator.gatherer_token_matches(card, ref))
                try:
                    results = generator.scryfall_printings_for_name(
                        name, language, CACHE_DIR, session, self.api_logger,
                        oracle_id=oracle, tokens_only=True)
                except (requests.RequestException, ValueError) as exc:
                    self.api_logger.write(
                        f"[AVERTISSEMENT TOKEN] Scryfall {language.upper()} indisponible pour {name} : {exc}"
                    )
                    continue
                options.extend(card for card in results
                               if generator.is_scryfall_token_printing(card, oracle))

        def available(requested: set[str]) -> list[dict]:
            distinct = {card["id"]: card for card in options
                        if card.get("id") and generator.has_printable_image(card)}
            return gui_candidates(list(distinct.values()), requested)

        load_editions(languages)
        if ref.get("id"):
            linked = generator.print_by_id(catalog, ref["id"])
            if isinstance(linked, dict) and generator.gatherer_token_matches(linked, ref):
                options.append(linked)
        options.extend(generator.wizards_printings(ref, options, self.api_logger))
        selected_languages = available(languages)
        if not selected_languages:
            load_editions({"en", "fr"} - languages)
            # An English fallback may supply the first reliable Oracle ID.
            options.extend(generator.wizards_printings(ref, options, self.api_logger))
            selected_languages = available(languages) or available({"en", "fr"})
        return selected_languages

    def _install_preparation(self, result: dict, *, restored: bool = False):
        self.pending_preparation = None
        if self.resume_items is not None:
            # Cards shown while loading already got their saved choices.
            saved_cards, saved_tokens = self.resume_items
            self.resume_items = None
            if not self.preparation_loading:
                self._restore_partial_editions(result["cards"], saved_cards, self._partial_card_key)
                self._restore_partial_editions(result["tokens"], saved_tokens, generator.token_selection_key)
                self._clear_preview()
            self.quality_enabled = True
        if self.preparation_loading:
            self.preparation_loading = False
            if self.preparation_layout_job is not None:
                self.root.after_cancel(self.preparation_layout_job)
                self.preparation_layout_job = None
            self.card_items.sort(key=lambda item: item["index"])
        else:
            self._clear_preview()
            self.card_items = result["cards"]
            self.token_items = result["tokens"]
        if restored:
            rows, cards = [], []
            for row, item in zip(result["rows"], self.card_items, strict=True):
                if classify_resolved_token(item):
                    if existing := matching_prepared_token(self.token_items, item):
                        existing["quantity"] = max(existing["quantity"], item["quantity"])
                    else:
                        self.token_items.append(item)
                else:
                    rows.append(row)
                    cards.append(item)
            self.card_items = cards
            # Older sessions lack the gallery. Append only missing variants,
            # without changing saved per-copy IDs, languages or custom artwork.
            for item in self.token_items:
                candidates = item["candidates"]
                known = {card["id"] for card in candidates}
                added = [
                    card for card in generator.wizards_printings(item, candidates, self.api_logger)
                    if card["lang"] in result["languages"] and card["id"] not in known
                ]
                if added:
                    item["candidates"] = gui_candidates(candidates + added)
                    if not item.get("selected"):
                        item["selected"], item["warning"] = generator.choose_token_printing(added)
            result = {**result, "rows": rows}
        self.prepared_catalog = result.get("catalog")
        self.rows = result["rows"]
        self._update_pdf_name()
        self.prepared_include_tokens = result["include_tokens"]
        self.prepared_languages = frozenset(result["languages"])
        self._refresh_prepared_sections()
        if self.preview_search_job is not None:
            self.root.after_cancel(self.preview_search_job)
            self.preview_search_job = None
        copies, token_copies = self._update_preview_summary()
        self.prepared = True
        self.prepare_button.configure(state="normal")
        self.checking_preparation = self.quality_enabled
        self._update_export_buttons()
        if self.checking_preparation:
            self._set_progress(92, "Vérification des visuels sélectionnés…")
            for item in (*self.card_items, *self.token_items):
                if item["quantity"] > 0:
                    self._maybe_search_placeholder_editions(
                        item["kind"], item["grid_index"], item.get("selected")
                    )
            self._schedule_quality_refresh()
        self._append_log(f"Préparation : {len(self.card_items)} entrées deck, {copies} cartes, {token_copies} tokens prévisualisés.")
        self.notebook.select(self.prep_tab)
        if not self.checking_preparation and not restored:
            self._finish_preparation()

    def _install_added_cards(self, result: dict) -> None:
        def entry_key(row: dict) -> tuple[str, str]:
            board = row.get("board", "mainboard")
            return ("commander" if board == "commanders" else board, generator.norm(row["input_name"]))

        entries = {entry_key(row): item for row, item in zip(self.rows, self.card_items, strict=True)}
        added_copies = 0
        for row, item in zip(result["rows"], result["cards"], strict=True):
            added_copies += item["quantity"]
            key = entry_key(row)
            existing = entries.get(key)
            if existing is not None and (existing.get("selected") or not item.get("selected")):
                self._update_item_quantity(existing, existing["quantity"] + item["quantity"])
                continue
            item["index"] = len(self.rows)
            self.rows.append(row)
            self.card_items.append(item)
            entries[key] = item

        known_tokens = {generator.token_selection_key(item) for item in self.token_items}
        added_tokens = 0
        for item in result["tokens"]:
            key = generator.token_selection_key(item)
            if key in known_tokens:
                continue
            known_tokens.add(key)
            self.token_items.append(item)
            added_tokens += item["quantity"]

        self.prepared_catalog = result["catalog"]
        self._update_pdf_name()
        self._refresh_prepared_sections()
        self._schedule_quality_refresh()
        self.adding_cards = False
        self.pending_preparation = None
        self.preparation_cancel = None
        self.stop_preparation_button.grid_remove()
        self.prepare_button.configure(state="normal")
        self._update_export_buttons()
        message = f"Ajout terminé · {added_copies} carte(s) et {added_tokens} nouveau(x) token(s)."
        self._end_progress(message, success=True)
        self._append_log(message)

    def _finish_preparation(self) -> None:
        self._refresh_cache_size()
        self.preparation_cancel = None
        self.stop_preparation_button.grid_remove()
        self.checking_preparation = False
        self._update_export_buttons()
        self._end_progress("Préparation terminée. Vérifie les avertissements de résolution.", success=True)
        self._notify_completion_async()

    def _append_prepared_item(self, item: dict) -> None:
        if not self.preparation_loading:
            return
        token = item["kind"] == "token"
        if self.resume_items is not None:
            # Apply the interrupted session's choices as soon as the card is shown,
            # so that new changes and a new interruption both keep them.
            saved = self.resume_items[1 if token else 0]
            key = generator.token_selection_key if token else self._partial_card_key
            matches = [entry for entry in saved if key(entry) == key(item)]
            self._restore_partial_editions([item], matches[:1], key)
            if matches:
                saved.remove(matches[0])
        items = self.token_items if token else self.card_items
        items.append(item)
        if self.preparation_layout_job is None:
            self.preparation_layout_job = self.root.after(40, self._refresh_prepared_sections)

    def _queue_item_quality(self, item: dict) -> None:
        self._refresh_dpi_capsule(item)
        if not self.quality_enabled:
            return
        for card in selected_printings(item):
            for uri in print_face_uris(card, item.get("face_mode", "both")):
                if uri and uri not in self.image_dpis and uri not in self.quality_pending:
                    self.quality_pending.add(uri)
                    self.preview_jobs.put(("quality_dpi", self.preview_generation, uri), priority=2)
        self._schedule_quality_refresh()

    def _record_image_dpi(self, uri: str, dpi: float | None) -> None:
        self.quality_pending.discard(uri)
        if dpi is None and self.image_dpis.get(uri) is not None:
            return  # A successful preview can overtake a separate failed job.
        self.image_dpis[uri] = dpi
        self._schedule_quality_refresh()

    def _schedule_quality_refresh(self) -> None:
        if getattr(self, "quality_enabled", False) and self.quality_job is None:
            self.quality_job = self.root.after(150, self._refresh_print_quality)

    def _preview_scroll_anchor(self) -> tuple[dict | None, float]:
        top = float(self.preview_canvas.canvasy(0))
        if top <= 0:
            return None, 0
        for section in self.preview_layout_sections:
            for _, item in section.get("matching", []):
                rect = item.get("virtual_rect")
                if rect and rect[1] + rect[3] > top:
                    return item, top - rect[1]
        return None, 0

    def _refresh_prepared_sections(self) -> None:
        self._populate_extensions(self.extension_picker, (*self.card_items, *self.token_items))
        anchor, offset = self._preview_scroll_anchor()
        self.preparation_layout_job = None
        self.preview_canvas.delete("preview-section")
        self.preview_section_headers.clear()
        self.preview_layout_sections.clear()
        for title, count, entries in group_preview_sections(self.card_items, self.token_items):
            section_title = preview_section_heading(title, count)
            heading = self.preview_canvas.create_text(
                12, 0, anchor="w", text=section_title, font=("Segoe UI", 10, "bold"),
                fill=self.ui_colors["text"], tags=("preview-section", "section-heading"),
            )
            separator = self.preview_canvas.create_line(
                5, 0, 5, 0, fill=self.ui_colors["border"],
                tags=("preview-section", "section-divider"),
            )
            self.preview_section_headers.append((heading, section_title))
            self.preview_layout_sections.append({
                "heading": heading, "separator": separator, "title": section_title,
                "label": title, "entries": entries,
            })
            for kind, item in entries:
                item["kind"] = kind
                key = id(item)
                index = self.preview_item_indexes.get(key)
                if index is not None:
                    continue
                index = self.preview_item_indexes[key] = len(self.preview_item_indexes)
                item["grid_index"] = index
                if generator.shares_printed_side(item.get("selected") or {}):
                    item["face_mode"] = "both"
                item.setdefault("face_mode", "both")
                item["copy_printing_ids"] = copy_printing_ids(
                    item.get("copy_printing_ids", []),
                    item.get("selected", {}).get("id") if item.get("selected") else None,
                    int(item.get("quantity", 1)),
                )
                item.setdefault("preview_faces_ready", set())
                item.setdefault("preview_face_dpi", {})
                item.setdefault("preview_face_paths", {})
                item.setdefault("preview_thumbnail_bytes", {})
                item.setdefault("preview_requested", set())
                item.setdefault("preview_errors", {})
                item.setdefault("candidate_dpis", {})
                item.setdefault("candidate_dpi_errors", set())
                item.setdefault("candidate_dpi_parts", {})
                item.setdefault("candidate_face_counts", {})
                item.setdefault("candidate_dpi_pending", [])
                item.setdefault("effective_dpi", None)
                item.setdefault("scryfall_check_started", False)
                item.setdefault("dpi_scan_started", False)
                self._refresh_item_search_cache(item)
                self._queue_item_quality(item)
        self._relayout_preview_grid()
        if anchor is not None and any(
            item is anchor for section in self.preview_layout_sections
            for _, item in section["matching"]
        ):
            top = max(0.0, anchor["virtual_rect"][1] + offset)
            self.preview_canvas.yview_moveto(top / self.preview_content_height)
        self._update_preview_summary()

    def _add_preview_tile(
        self, kind: str, item: dict, grid_index: int,
        grid_position: tuple[int, int] | None = None, columnspan: int = 1,
    ):
        rect = item.get("virtual_rect")
        if rect is None:
            column_count, minimum_width, row_estimate = self._preview_layout_metrics()
            canvas_width = max(1, int(self.preview_canvas.winfo_width()))
            column_width = max(minimum_width, max(1, canvas_width - 12) / column_count)
            inset, gap = (2, 4) if column_count >= 7 else (4, 10)
            row, col = grid_position or divmod(grid_index, column_count)
            rect = (
                int(round(col * column_width + inset)), row * row_estimate + 5,
                max(1, int(round(columnspan * column_width - gap))),
                self._estimated_tile_height(item),
            )
        tile = self._take_preview_tile()
        window_id = self.preview_tile_windows.get(tile)
        if window_id is None:
            window_id = self.preview_canvas.create_window(
                rect[0], rect[1], window=tile, anchor="nw",
                width=rect[2], height=rect[3], tags=("preview-card",),
            )
            self.preview_tile_windows[tile] = window_id
        else:
            self.preview_canvas.coords(window_id, rect[0], rect[1])
            self.preview_canvas.itemconfigure(
                window_id, width=rect[2], height=rect[3], state="normal"
            )
        state = self.preview_tile_states.get(tile)
        if state is None:
            state = self._create_preview_tile_state(tile)
            self.preview_tile_states[tile] = state
        item["rendered_rect"] = rect
        self._bind_preview_tile(tile, state, kind, item, grid_index, window_id)

    def _add_edition_filters(self, bar, languages_bar=None, *, surface=False):
        """Edition filters; the languages go on their own line when a bar is given.

        ``surface`` matches the labels and boxes to a bar drawn on the surface color.
        """
        def changed():
            if self.copy_popup_state:
                self._refresh_copy_gallery()

        prefix = "Surface." if surface else ""
        for label, variable in zip(
            ("Full art", "Foil", "200 DPI ou plus"), self.edition_filters, strict=True
        ):
            ttk.Checkbutton(
                bar, text=label, variable=variable, command=changed,
                style=f"{prefix}TCheckbutton",
            ).pack(side="left")
        languages = bar if languages_bar is None else languages_bar
        ttk.Label(languages, text="Langues des éditions", style=f"{prefix}TLabel").pack(
            side="left", padx=(12 if languages_bar is None else 0, 4)
        )
        for language, variable in self.edition_languages.items():
            ttk.Checkbutton(
                languages, text=language.upper(), variable=variable, command=changed,
                style=f"{prefix}TCheckbutton",
            ).pack(side="left")

    def _add_edition_switches(self, parent: tk.Misc) -> list[ttk.Checkbutton]:
        """The edition window's filters, as switches: formats, then languages."""
        def changed():
            if self.copy_popup_state:
                self._refresh_copy_gallery()

        labels = (
            *zip(("Full art", "Foil", "200 DPI ou plus"), self.edition_filters, strict=True),
            *((language.upper(), variable) for language, variable in self.edition_languages.items()),
        )
        switches = []
        for label, variable in labels:
            switch = ttk.Checkbutton(
                parent, text=label, variable=variable, command=changed,
                style="Switch.TCheckbutton",
            )
            switches.append(switch)
        return switches

    @staticmethod
    def _layout_flow(frame: tk.Misc, widgets: list[tk.Widget], *, gap: int = 6) -> None:
        """Place ``widgets`` left to right, wrapping them to the frame's width."""
        width = frame.winfo_width()
        if width <= 1:
            width = sum(widget.winfo_reqwidth() + gap for widget in widgets)
        rows: list[list[tk.Widget]] = [[]]
        x = 0
        for widget in widgets:
            requested = widget.winfo_reqwidth()
            if x and x + requested > width:
                rows.append([])
                x = 0
            rows[-1].append(widget)
            x += requested + gap
        y = 0
        for row in rows:
            # Each row is as tall as its tallest widget; the others are centred.
            height = max(widget.winfo_reqheight() for widget in row)
            x = 0
            for widget in row:
                widget.place(x=x, y=y + height // 2, anchor="w")
                x += widget.winfo_reqwidth() + gap
            y += height + 4
        y -= 4
        if int(frame.cget("height")) != y:
            frame.configure(height=y)

    def _extension_picker(
        self, parent, on_select, *, label_padding=12, width=25, surface=False,
    ):
        ttk.Label(
            parent, text="Extension", style="Surface.TLabel" if surface else "TLabel",
        ).pack(side="left", padx=(label_padding, 4))
        picker = ttk.Combobox(parent, state="readonly", width=width,
                              values=("Toutes les extensions",))
        picker.current(0)
        picker.pack(side="left")
        picker.bind("<<ComboboxSelected>>", lambda _event: on_select(picker))
        attach_extension_typeahead(picker)
        return picker

    @staticmethod
    def _extension_label(card):
        code = str(card.get("set") or "").upper()
        language = str(card.get("lang") or "").upper()
        if code and language:
            return f"{card.get('set_name') or code} ({code}) · {language}"
        return ""

    def _populate_extensions(self, picker, items):
        # Deduplicate by set code and language across Gatherer and Scryfall.
        labels = {}
        for item in items:
            for card in item.get("candidates", []):
                label = self._extension_label(card)
                if label:
                    labels.setdefault((card["set"].casefold(), card["lang"].casefold()), label)
        values = ("Toutes les extensions", *sorted(labels.values(), key=str.casefold))
        if picker.cget("values") == values:
            return
        previous = picker.get()
        picker.configure(values=values)
        picker.set(previous if previous in values else values[0])

    def _extension_matches(self, item, picker):
        key = picker.get().rsplit(" (", 1)[-1].casefold()
        return [i for i, card in enumerate(item.get("candidates", []))
                if key == self._extension_label(card).rsplit(" (", 1)[-1].casefold()]

    def _extension_indices(self, item, picker):
        indices = self._edition_indices(item)
        if picker.get() == "Toutes les extensions":
            return indices
        matches = set(self._extension_matches(item, picker))
        return [i for i in indices if i in matches] if matches else indices

    def _apply_deck_extension(self, picker):
        for item in (*self.card_items, *self.token_items):
            indices = self._extension_matches(item, picker)
            if not indices or item["quantity"] <= 0:
                continue
            candidates = item["candidates"]
            matching_ids = {candidates[index]["id"]: index for index in indices}
            selected = (item.get("selected") or {}).get("id")
            current = matching_ids.get(selected, indices[0])
            fallback = candidates[current]["id"]
            copies = copy_printing_ids(item.get("copy_printing_ids", []), selected, item["quantity"])
            item["copy_printing_ids"] = [
                printing_id if printing_id in matching_ids else fallback for printing_id in copies
            ]
            if selected != fallback:
                self._variant_changed(
                    item["kind"], item["grid_index"], reset_copy_choices=False,
                    selected_index=current, relayout=False,
                )
            elif copies != item["copy_printing_ids"]:
                self._queue_item_quality(item)
        self._relayout_preview_grid()

    def _apply_popup_extension(self, picker):
        state = self.copy_popup_state
        matches = self._extension_matches(state["item"], picker)
        indices = self._extension_indices(state["item"], picker)
        # Prefer the extension's printings that the edition filters keep.
        allowed = [index for index in indices if index in matches] or matches
        index = state["active_copy"]
        choice = state["rows"][index]["choice"]
        if allowed and choice.current() not in allowed:
            self._select_copy_edition(index, allowed[0])
        self._refresh_copy_gallery(state, reset=True)

    def _randomize_copy_editions(self, *, all_copies=False):
        state = self.copy_popup_state
        indices = self._extension_indices(state["item"], state["extension"])
        if not indices:
            self.root.bell()
            return
        copies = range(len(state["rows"])) if all_copies else (state["active_copy"],)
        for index in copies:
            self._select_copy_edition(index, random.choice(indices))

    def _edition_indices(self, item: dict) -> list[int]:
        full_art, foil, dpi = self.edition_filters
        languages = {lang for lang, enabled in self.edition_languages.items() if enabled.get()}
        if not languages:
            languages.update(self.edition_languages)
        return [
            index for index in edition_indices(item, full_art.get(), foil.get(), dpi.get())
            if item["candidates"][index].get("lang") in languages
        ]

    def _step_tile_edition(self, tile: ttk.Frame, delta: int) -> None:
        item = tile.preview_item
        if not item:
            return
        choice = item["choice_widget"]
        if self.edition_filters[2].get():
            self._schedule_variant_scan(item["kind"], item["grid_index"])
        index = choice.neighbor(delta)
        if index is not None:
            choice.current(index)
            self._tile_variant_selected(tile)

    def _create_preview_tile_state(self, tile: ttk.Frame) -> dict:
        in_list = self.preview_layout.get() == "list"
        name_entry = list_title = grid_edition_label = None
        if in_list:
            tile.columnconfigure(1, weight=1)
            title_slot = ttk.Frame(tile, width=1, style="ListRow.TFrame")
            title_slot.grid(row=0, column=1, sticky="nsew")
            title_slot.pack_propagate(False)
            list_title = ttk.Button(
                title_slot, width=0, style="ListTitle.TButton",
                command=lambda t=tile: self._open_list_editions(t),
            )
            list_title.pack(side="left")
            list_title.bindtags(("DeckPreviewZoom", *list_title.bindtags()))
            stats = ttk.Frame(tile, style="ListRow.TFrame")
            stats.grid(row=0, column=2, padx=(6, 8))
            mana_label = ttk.Label(stats, style="Card.TLabel")
            mana_label.pack(side="left", padx=(0, 4))
        else:
            header = ttk.Frame(tile, style="ListRow.TFrame")
            header.pack(fill="x", pady=(0, 3))
            mana_label = ttk.Label(header, style="Card.TLabel")
            mana_label.pack(side="right", padx=(3, 0))
            name_entry = ttk.Entry(
                header, width=1, style="CardName.TEntry", justify="left",
                font=("Segoe UI", 10, "bold"), state="readonly",
            )
            name_entry.pack(side="left", fill="x", expand=True)
            grid_edition_label = ttk.Label(
                tile, width=1, anchor="w", style="GridEdition.TLabel",
            )
            grid_edition_label.pack(fill="x", padx=4, pady=(0, 3))
            grid_edition_label.edition_text = ""
            grid_edition_label.action_hint_text = ""
            grid_edition_label.bindtags(("DeckAction", *grid_edition_label.bindtags()))
            grid_edition_label.bind(
                "<Configure>", lambda event: self._update_grid_caption(event.widget, event.width)
            )

        face_container = ttk.Frame(
            tile, style="ListRow.TFrame",
            height=44 if in_list else 314,
            **({"width": 74} if in_list else {}),
        )
        face_container.pack_propagate(False)
        face_container.grid_propagate(False)
        if in_list:
            face_container.grid(row=0, column=0, padx=(0, 5))
        else:
            face_container.pack(fill="x")
        face_labels = self._create_preview_face_widgets(face_container, 1)

        edition_bar = ttk.Frame(tile, style="ListRow.TFrame")
        if in_list:
            edition_bar.grid(row=0, column=3, padx=(0, 8))
            arrows = edition_bar
        else:
            edition_bar.pack(fill="x", pady=(4, 0))
            arrows = ttk.Frame(edition_bar, style="ListRow.TFrame")
            arrows.pack(side="left")
        action_style = "TileAction.TButton"
        for delta, icon, title in (
            (-1, "back", "Édition précédente"),
            (1, "next", "Édition suivante"),
        ):
            self._icon_button(
                arrows,
                icon,
                text=title,
                style=action_style,
                command=lambda step=delta: self._step_tile_edition(tile, step),
            ).pack(side="left")

        # Keep the tile's selection state for the arrows and DPI synchronization.
        # The visible edition menu is hosted by the per-copy dialog.
        choice = EditionPicker(
            edition_bar, style="Edition.TCombobox",
            palette=self.ui_colors,
            rows=lambda: edition_rows(tile.preview_item),
            indices=lambda: self._extension_indices(tile.preview_item or {}, self.extension_picker),
            on_open=lambda picker: self._edition_menu_opened(picker, *self._tile_key(tile)),
            on_empty=lambda: self._schedule_variant_scan(*self._tile_key(tile))
            if self.edition_filters[2].get() else None,
            on_close=self._close_variant_popup,
            on_hover=lambda picker, row: self._edition_menu_hovered(
                picker, tile.preview_item, row
            ),
        )
        self._bind_preview_combobox_wheel(choice)
        choice.bind("<<ComboboxSelected>>", lambda _event, t=tile: self._tile_variant_selected(t))

        if in_list:
            # One grid per list row keeps the native widget hierarchy shallow.
            actions, action_column = tile, 4
        else:
            actions, action_column = ttk.Frame(edition_bar, style="ListRow.TFrame"), 0
            actions.columnconfigure(4, weight=1)
        quantity_var = tk.StringVar(value="1")
        minus = self._icon_button(
            actions, "minus", text="Retirer un exemplaire",
            style=action_style,
            command=lambda t=tile: self._change_tile_quantity(t, -1),
        )
        minus.grid(row=0, column=action_column)
        quantity_entry = ttk.Entry(
            actions, width=4 if in_list else 3, justify="center",
            textvariable=quantity_var, style="Quantity.TEntry",
        )
        quantity_entry.grid(row=0, column=action_column + 1, sticky="" if in_list else "ns")
        for event in ("<FocusOut>", "<Return>"):
            quantity_entry.bind(event, lambda _event, t=tile: self._change_tile_quantity(t))
        plus = self._icon_button(
            actions, "plus", text="Ajouter un exemplaire",
            style=action_style,
            command=lambda t=tile: self._change_tile_quantity(t, 1),
        )
        plus.grid(row=0, column=action_column + 2)
        # The card image itself opens the edition window: no extra button.
        remove_button = self._icon_button(
            actions, "remove-card", text="Retirer de l’impression…",
            style="TileRemove.TButton",
            command=lambda t=tile: self._remove_tile_copies(t),
        )
        remove_button.grid(row=0, column=7 if in_list else 5, sticky="e",
                           padx=(8 if in_list else 4, 0))
        dpi_capsule = tk.Canvas(
            stats if in_list else actions, width=1, height=1,
            highlightthickness=0, borderwidth=0,
        )
        dpi_capsule.action_hint_text = ""
        dpi_capsule.bindtags(("DeckAction", *dpi_capsule.bindtags()))
        if in_list:
            dpi_capsule.pack(side="left")
        else:
            dpi_capsule.grid(row=0, column=4, sticky="w", padx=(3, 0))
        if in_list:
            self._tag_preview_row_widget(tile)
        return {
            "name_entry": name_entry,
            "grid_edition_label": grid_edition_label,
            "edition_bar": edition_bar,
            "list_title": list_title,
            "mana_label": mana_label,
            "face_container": face_container,
            "face_count": 1,
            "image_widgets": face_labels,
            "choice_widget": choice,
            "quantity_var": quantity_var,
            "quantity_minus": minus,
            "quantity_plus": plus,
            "actions": actions,
            "remove_button": remove_button,
            "dpi_capsule": dpi_capsule,
            "face_mode_widget": None,
        }

    def _bind_preview_tile(
        self, tile: ttk.Frame, state: dict, kind: str, item: dict,
        grid_index: int, window_id: int,
    ) -> None:
        item["kind"] = kind
        item["grid_index"] = grid_index
        tile.preview_item = item
        self.preview_active_tiles[(kind, grid_index)] = item

        item.setdefault("face_mode", "both")
        item.setdefault("preview_faces_ready", set())
        item.setdefault("preview_face_dpi", {})
        item.setdefault("preview_face_paths", {})
        item.setdefault("preview_thumbnail_bytes", {})
        item.setdefault("preview_requested", set())
        item.setdefault("preview_errors", {})
        item.setdefault("effective_dpi", None)
        item.setdefault("scryfall_check_started", False)
        item.setdefault("low_res_followup_started", False)
        item.setdefault("dpi_scan_started", False)
        item.setdefault("candidate_dpis", {})
        item.setdefault("candidate_dpi_errors", set())
        item.setdefault("candidate_dpi_parts", {})
        item.setdefault("candidate_face_counts", {})
        item.setdefault("candidate_dpi_pending", [])
        item.setdefault("placeholder_search_state", "idle")
        item["copy_printing_ids"] = copy_printing_ids(
            item.get("copy_printing_ids", []),
            item.get("selected", {}).get("id") if item.get("selected") else None,
            int(item.get("quantity", 1)),
        )

        item["name_entry"] = state["name_entry"]
        item["grid_edition_label"] = state["grid_edition_label"]
        item["list_title"] = state["list_title"]
        item["mana_label"] = state["mana_label"]
        self._refresh_tile_printing(item)

        options = item.get("candidates", [])
        selected = item.get("selected")
        selected_index = next(
            (index for index, card in enumerate(options)
             if selected and card.get("id") == selected.get("id")),
            -1,
        )
        choice = state["choice_widget"]
        choice.configure(
            values=candidate_labels(options, item["candidate_dpis"], item["candidate_dpi_errors"]),
            state="readonly" if options else "disabled",
        )
        if selected_index >= 0:
            choice.current(selected_index)
        else:
            choice.set("")
        item["choice_widget"] = choice

        face_count = len(list(generator.image_candidates(selected or {})))
        needed_face_widgets = max(1, face_count)
        if state["face_count"] != needed_face_widgets:
            for child in state["face_container"].winfo_children():
                child.destroy()
            labels = self._create_preview_face_widgets(
                state["face_container"], face_count
            )
            state["face_count"] = needed_face_widgets
            state["image_widgets"] = labels
        image_widgets = state["image_widgets"]
        missing = (
            self.missing_card_list_preview if self.preview_layout.get() == "list"
            else self.missing_card_preview
        )
        for face_index, image_widget in enumerate(image_widgets):
            error = item.get("preview_errors", {}).get(face_index)
            image_widget.configure(
                image=missing if not options else "",
                text="" if not options
                else "Aucun visuel disponible" if face_count == 0
                else "!" if error and self.preview_layout.get() == "list"
                else "Aperçu indisponible" if error
                else "…" if self.preview_layout.get() == "list"
                else "Chargement de l’aperçu…",
            )
        item["image_widgets"] = image_widgets
        item["face_container"] = state["face_container"]
        item["tile"] = tile
        item["canvas_window"] = window_id
        item["remove_button"] = state["remove_button"]
        item["dpi_capsule"] = state["dpi_capsule"]
        item["face_mode_widget"] = state.get("face_mode_widget")

        for field in ("quantity_var", "quantity_minus", "quantity_plus"):
            item[field] = state[field]
        self._refresh_quantity_controls(item)

        item["edition_bar"] = state["edition_bar"]
        if self.preview_layout.get() != "list":
            state["actions"].pack(side="right", fill="x", expand=True)
        self._update_face_mode_control(item, face_count)
        state["face_mode_widget"] = item.get("face_mode_widget")
        self._update_copy_choice_button(item)
        self.preview_widgets[(kind, grid_index)] = (image_widgets, choice)
        self._apply_face_mode_to_preview(item)
        if face_count == 1:
            self._paint_preview_face(item, 0)
        self._refresh_tile_resolution(item)

        if selected_index >= 0:
            for face_index in range(face_count):
                if (face_index not in item.get("preview_errors", {})
                        and face_index not in item.get("preview_thumbnail_bytes", {})):
                    self._queue_preview(kind, grid_index, options[selected_index], face_index)
            self._maybe_search_placeholder_editions(kind, grid_index, selected)

    def _measure_grid_caption(self, text: str, width: int) -> tuple[str, int]:
        for size, font in self.grid_caption_fonts.items():
            if font.measure(text) <= width:
                return text, size
        font = self.grid_caption_fonts[7]
        end = bisect_right(
            range(len(text)), width,
            key=lambda index: font.measure(text[:index] + "…"),
        )
        return text[:max(0, end - 1)].rstrip() + "…", 7

    def _update_grid_caption(self, label: ttk.Label, width: int) -> None:
        text = label.edition_text
        caption, size = self.grid_caption_fit(text, width - 2) if width > 2 else (text, 9)
        result = caption, size, text
        if getattr(label, "edition_fit", None) == result:
            return
        label.edition_fit = result
        label.action_hint_text = text if caption != text else ""
        label.configure(text=caption, font=self.grid_caption_fonts[size])

    def _refresh_tile_printing(self, item: dict) -> None:
        mana = item.get("mana_label")
        if mana is None:
            return
        printing = item.get("selected") or {}
        edition = printing_edition(printing)
        name = item["name"]
        if (title := item.get("list_title")) is not None:
            title.configure(text=f"{name} — {edition}" if edition else name)
        else:
            caption = item["grid_edition_label"]
            if caption.edition_text != edition:
                caption.edition_text = edition
                self._update_grid_caption(caption, caption.winfo_width())
            entry = item["name_entry"]
            if entry.get() != name:
                entry.configure(state="normal")
                entry.delete(0, "end")
                entry.insert(0, name)
                entry.xview_moveto(0)
                entry.configure(state="readonly")
        symbols = mana_symbols(printing)
        if symbols is None:
            symbols = next(
                (cost for candidate in item.get("candidates", [])
                 if (cost := mana_symbols(candidate)) is not None),
                (),
            )
        raw = "".join(symbol if symbol == "//" else f"{{{symbol}}}" for symbol in symbols)
        if not symbols or any(s not in self.list_mana_icons and s != "//" for s in symbols):
            mana.configure(image="", text=raw)
            mana.photo = None
            return
        divider_color = self.ui_colors["text"] if "//" in symbols else ""
        key = symbols, divider_color
        photo = self.mana_photos.get(key)
        if photo is None:
            image = Image.new("RGBA", (18 * len(symbols) - 2, 16))
            draw = ImageDraw.Draw(image)
            for index, symbol in enumerate(symbols):
                x = 18 * index
                if symbol == "//":
                    draw.text((x + 2, 1), symbol, fill=divider_color)
                else:
                    image.paste(self.list_mana_icons[symbol], (x, 0))
            photo = self.mana_photos[key] = ImageTk.PhotoImage(image, master=self.root)
            if len(self.mana_photos) > PREVIEW_PHOTO_CACHE_SIZE:
                self.mana_photos.popitem(last=False)
        else:
            self.mana_photos.move_to_end(key)
        mana.photo = photo
        mana.configure(image=photo, text="")

    def _open_list_editions(self, tile: ttk.Frame) -> None:
        item = tile.preview_item
        if preview_can_choose_edition(item):
            self._open_tile_copy_editions(tile)
        elif item.get("quantity", 0) > 0:
            notes = self._printing_notes(item) or ["Aucun visuel disponible."]
            messagebox.showinfo(item["name"], "\n\n".join(notes), parent=self.root)

    def _tile_key(self, tile: ttk.Frame) -> tuple[str, int] | None:
        item = getattr(tile, "preview_item", None)
        if not isinstance(item, dict):
            return None
        return str(item["kind"]), int(item["grid_index"])

    def _tile_variant_selected(self, tile: ttk.Frame) -> None:
        key = self._tile_key(tile)
        if key is not None:
            self._close_variant_popup(tile.preview_item["choice_widget"])
            self._variant_changed(*key)

    def _change_tile_quantity(self, tile: ttk.Frame, delta: int = 0) -> None:
        item = getattr(tile, "preview_item", None)
        if item is not None:
            self._commit_preview_quantity(item, delta)

    def _open_tile_copy_editions(self, tile: ttk.Frame) -> None:
        key = self._tile_key(tile)
        if key is not None:
            self._open_copy_editions(*key)

    def _remove_tile_copies(self, tile: ttk.Frame) -> None:
        key = self._tile_key(tile)
        if key is None:
            return
        kind, index = key
        item = self._item_for(kind, index)
        self._commit_preview_quantity(item)
        if removed := self._confirm_removed_copies(
            item, self.root, all_copies=self.preview_layout.get() == "list"
        ):
            self._remove_copies(item, removed)

    @staticmethod
    def _confirm_removed_copies(
        item: dict, parent: tk.Misc, *, all_copies=False,
    ) -> int | None:
        quantity = int(item["quantity"])
        if quantity <= 0:
            return None
        name = item["name"]
        if quantity == 1 or all_copies:
            return quantity if messagebox.askyesno(
                "Retirer de l’impression", f"Retirer « {name} » de l’impression ?",
                parent=parent,
            ) else None
        return simpledialog.askinteger(
            "Retirer des exemplaires",
            f"Combien d’exemplaires de « {name} » retirer (1 à {quantity}) ?\n"
            "Les derniers exemplaires sont retirés en premier.",
            parent=parent, initialvalue=1, minvalue=1, maxvalue=quantity,
        )

    def _remove_copies(self, item: dict, removed: int) -> None:
        self._set_preview_quantity(item, item["quantity"] - removed)
        self._append_log(
            f"[PRÉPARATION] {removed} exemplaire(s) de « {item['name']} » retiré(s)."
        )

    def _remove_copy_popup_copies(self) -> None:
        state = self.copy_popup_state
        if not state:
            return
        item = state["item"]
        removed = self._confirm_removed_copies(item, state["window"])
        if removed is None:
            # The number dialog releases its grab without restoring the popup's:
            # take it back, or the main window would accept clicks again.
            window = state["window"]
            if self.copy_popup_state is state and window.winfo_exists():
                window.grab_set()
            return
        target = item
        if removed == item["quantity"]:
            target = (self._adjacent_visible_edition_item(item)
                      or self._adjacent_visible_edition_item(item, previous=True))
        self._close_copy_popup(True)
        self._remove_copies(item, removed)
        if target is not None:
            self._show_edition_item(target)

    def _face_mode_for_tile(self, tile: ttk.Frame) -> None:
        key = self._tile_key(tile)
        if key is not None:
            self._face_mode_changed(*key)

    def _item_for(self, kind: str, grid_index: int) -> dict:
        items = self.card_items if kind == "card" else self.token_items
        return next(item for item in items if item.get("grid_index") == grid_index)

    def _refresh_copy_controls(self, item: dict):
        """Refresh the per-copy edition button and any open edition popup."""
        self._update_copy_choice_button(item)
        self._populate_extensions(self.extension_picker, (*self.card_items, *self.token_items))
        self._refresh_copy_popup_candidates(item)

    def _resize_preview_faces(self, item: dict, face_count: int):
        container = item["face_container"]
        for child in container.winfo_children():
            child.destroy()
        labels = self._create_preview_face_widgets(container, face_count)
        if not face_count:
            labels[0].configure(text="Aucun visuel disponible")
        item["image_widgets"] = labels
        state = self.preview_tile_states.get(item["tile"])
        if state is not None:
            state["face_count"] = max(1, face_count)
            state["image_widgets"] = labels
        self.preview_widgets[(item["kind"], item["grid_index"])] = (labels, item["choice_widget"])
        self._update_face_mode_control(item, face_count)
        if state is not None:
            state["face_mode_widget"] = item.get("face_mode_widget")
        self._update_copy_choice_button(item)
        self._apply_face_mode_to_preview(item)
        for key in [key for key in self.photo_refs if key[0] == item["kind"] and key[1] == item["grid_index"]]:
            self.photo_refs.pop(key, None)

    def _variant_changed(
        self, kind: str, grid_index: int, reset_copy_choices: bool = True,
        *, selected_index: int | None = None, relayout: bool = True,
    ):
        item = self._item_for(kind, grid_index)
        choice = item.get("choice_widget")
        if selected_index is None:
            selected_index = choice.current() if choice is not None else -1
        elif choice is not None:
            labels = candidate_labels(item.get("candidates", []), item.get("candidate_dpis", {}),
                                      item.get("candidate_dpi_errors", set()))
            if tuple(choice.cget("values")) != tuple(labels):
                choice.configure(values=labels)
            choice.current(selected_index)
        if selected_index < 0:
            return
        item["selected"] = item["candidates"][selected_index]
        self._refresh_tile_printing(item)
        if item.get("tile") is not None:
            self._schedule_preview_tile_fit()
        if reset_copy_choices:
            item["copy_printing_ids"] = [
                item["selected"].get("id", "")
            ] * int(item.get("quantity", 1))
        self._update_copy_choice_button(item)
        item["warning"] = ""
        item["preview_faces_ready"] = set()
        item["preview_face_dpi"] = {}
        item["preview_face_paths"] = {}
        item["preview_thumbnail_bytes"] = {}
        item["preview_compact_thumbnails"] = {}
        item["preview_requested"] = set()
        item["preview_errors"] = {}
        item["effective_dpi"] = None
        item["scryfall_check_started"] = False
        item["low_res_followup_started"] = False
        item["resolution_message"] = ""
        item["show_scryfall_link"] = False
        self._refresh_tile_resolution(item)
        face_count = len(list(generator.image_candidates(item["selected"])))
        if choice is not None and len(item["image_widgets"]) != max(1, face_count):
            self._resize_preview_faces(item, face_count)
        if relayout:
            self._relayout_preview_grid()
        for face_index in range(face_count if choice is not None else 0):
            self._queue_preview(kind, grid_index, item["selected"], face_index)
        self._maybe_search_placeholder_editions(kind, grid_index, item["selected"])
        self._queue_item_quality(item)

    def _update_copy_choice_button(self, item: dict):
        """The card image opens the edition window: show it with a hand cursor."""
        available = preview_can_choose_edition(item)
        for picture in item.get("image_widgets", []):
            picture.configure(cursor="hand2" if available else "")
        if (title := item.get("list_title")) is not None:
            title.configure(state="normal" if item.get("quantity", 0) > 0 else "disabled")

    def _commit_preview_quantity(self, item: dict, delta: int = 0) -> None:
        variable = item.get("quantity_var")
        if variable is None:
            return
        current = int(item.get("quantity", 1))
        try:
            entered = int(variable.get())
        except (TypeError, ValueError):
            entered = current
        quantity = max(0, entered + delta)
        if item.get("kind") == "token":
            quantity = min(99, quantity)
        if quantity == current:
            if variable.get() != str(current):
                variable.set(str(current))
            return
        self._set_preview_quantity(item, quantity, keep_visible=True)

    def _refresh_quantity_controls(self, item: dict) -> None:
        quantity = item["quantity"]
        if (variable := item.get("quantity_var")) is not None:
            variable.set(str(quantity))
            item["quantity_minus"].configure(state="normal" if quantity else "disabled")
            capped = item.get("kind") == "token" and quantity >= 99
            item["quantity_plus"].configure(state="disabled" if capped else "normal")
            item["remove_button"].configure(state="normal" if quantity else "disabled")

    def _update_item_quantity(self, item: dict, quantity: int, *, keep_visible: bool = False) -> None:
        item["quantity"] = quantity
        # A stepper at zero remains available to re-add the card. The explicit
        # removal action still hides it, and both paths omit zero from export.
        item["show_zero_quantity"] = keep_visible and quantity == 0
        item["copy_printing_ids"] = copy_printing_ids(
            item.get("copy_printing_ids", []),
            (item.get("selected") or {}).get("id"),
            quantity,
        )
        self._refresh_quantity_controls(item)
        self._update_copy_choice_button(item)
        self._queue_item_quality(item)

    def _set_preview_quantity(self, item: dict, quantity: int, *, keep_visible: bool = False) -> None:
        self._update_item_quantity(item, quantity, keep_visible=keep_visible)
        self._update_preview_summary()
        self._update_export_buttons()
        if not self._has_printable_items():
            self.status.set("Aucune carte ni aucun token à imprimer.")
        elif self.status.get() == "Aucune carte ni aucun token à imprimer.":
            self.status.set("Quantités d’impression mises à jour.")
        self._relayout_preview_grid()

    def _update_preview_summary(self) -> tuple[int, int]:
        cards = [item for item in self.card_items if item["quantity"] > 0]
        copies = sum(item["quantity"] for item in cards)
        tokens = sum(item["quantity"] for item in self.token_items)
        missing = sum(1 for item in cards if not item.get("selected"))
        # Listed first so that a narrow window clips the counts, not the warning.
        warning = f"{missing} impression(s) introuvable(s) · " if missing else ""
        names = set()
        for item in cards:
            selected = item.get("selected") or {}
            name = selected.get("oracleName") or selected.get("name") or item["name"]
            reverse = (selected.get("compositeCard") or {}).get("oracleName")
            if reverse:
                name = f"{name} // {reverse}"
            names.add(generator.norm(name))
        copies_label = "carte" if copies == 1 else "cartes"
        distinct_label = "carte différente" if len(names) == 1 else "cartes différentes"
        text = (
            f"{warning}{copies} {copies_label} hors jetons · {copies + tokens} avec jetons "
            f"· {len(names)} {distinct_label}"
        )
        self.preview_summary.configure(text=text)
        return copies, tokens

    def _has_printable_items(self) -> bool:
        return any(item["quantity"] > 0 for item in (*self.card_items, *self.token_items))

    def _update_export_buttons(self) -> None:
        can_export = self.prepared and not self.adding_cards and self._has_printable_items()
        self.add_cards_button.configure(state="normal" if self._can_add_cards() else "disabled")
        self.continue_button.configure(state="normal" if can_export else "disabled")
        self._update_copy_navigation()
        self.generate_button.configure(
            state="normal" if can_export and self.process is None and not self.clearing_cache
            else "disabled"
        )

    def _copy_popup_indices(self) -> list[int]:
        """Candidate indices the open edition window offers with its filters."""
        state = self.copy_popup_state
        if state is None:
            return []
        return self._extension_indices(state["item"], state["extension"])

    def _select_copy_edition(self, copy_index: int, index: int) -> None:
        """Choose the printing ``index`` for one copy in the open edition window."""
        state = self.copy_popup_state
        if state is None or not 0 <= copy_index < len(state["rows"]):
            return
        state["rows"][copy_index]["choice"].current(index)
        self._queue_copy_popup_preview(copy_index)

    def _apply_edition_to_all_copies(self) -> None:
        """Stage the active printing without closing the picker or changing the deck."""
        state = self.copy_popup_state
        if not state or state["single"]:
            return
        rows = state["rows"]
        index = rows[state["active_copy"]]["choice"].current()
        if not 0 <= index < len(state["item"]["candidates"]):
            return
        self._end_copy_hover(state)
        selected_row = rows[state["active_copy"]]
        back_id = selected_row.get("back_id")
        back_explicit = selected_row.get("back_explicit", False)
        for position, row in enumerate(rows):
            if row["choice"].current() != index:
                self._select_copy_edition(position, index)
            row["back_id"] = back_id
            row["back_explicit"] = back_explicit
            row.pop("render_key", None)
        self._queue_copy_popup_preview(state["active_copy"])
        self._refresh_copy_popup_details(state["item"])

    def _refresh_copy_edition_info(self) -> None:
        """Extension, resolution and image size of the copy shown in large."""
        state = self.copy_popup_state
        if state is None:
            return
        row = state["rows"][state["active_copy"]]
        cards = state["item"]["candidates"]
        index = row["choice"].current()
        if not 0 <= index < len(cards):
            text = ""
        else:
            card = cards[index]
            code = str(card.get("set") or "").upper()
            name = str(card.get("set_name") or "")
            edition = f"{name} ({code})" if name and code else name or code or "Édition sans nom"
            sizes = row.get("pixel_sizes") or ()
            size = " + ".join(f"{width} × {height} px" for width, height in sizes) or "taille …"
            text = f"{edition} · {self._copy_row(state, state['active_copy']).dpi} · {size}"
        label = state["edition_info"]
        if label.cget("text") != text:
            label.configure(text=text)

    def _copy_image_bounds(self, state: dict) -> tuple[int, int]:
        label = state["image"]
        return label.winfo_width() - 8, label.winfo_height() - 8

    def _queue_copy_popup_preview(self, row_index: int, purpose: str = "preview"):
        """Record a copy's choice; render the large image of the copy being edited."""
        state = self.copy_popup_state
        if not state or not 0 <= row_index < len(state["rows"]):
            return
        row = state["rows"][row_index]
        index = row["choice"].current()
        cards = state["item"]["candidates"]
        card = cards[index] if 0 <= index < len(cards) else {}
        printing_id = str(card.get("id") or "")
        active = row_index == state["active_copy"]
        if row.get("selected_id") != printing_id:
            row["selected_id"] = printing_id
            if not row.get("back_explicit"):
                row["back_id"] = printing_id
            row.pop("render_key", None)
            row.pop("pixel_sizes", None)
            # The choice is kept at once; the deck takes it when the window closes
            # or moves to another card, so its downloads never delay this window.
            if state["copy_list"] is not None:
                state["copy_list"].set_row(row_index, self._copy_row(state, row_index))
            if active:
                # A click on the hovered cell already shows this printing; a key
                # press elsewhere must not leave the hovered one on screen.
                self._end_copy_hover(state, restore=state.get("hover_index") != index)
                state["gallery"].hovered = None
                state["gallery"].select(index)
                self._refresh_copy_popup_details(state["item"])
                self._refresh_copy_edition_info()
        if active:
            self._sync_back_edition_choice(state)
        if not active:
            return
        back_id = row.get("back_id")
        if back_id and back_id != printing_id:
            back = next((candidate for candidate in cards
                         if str(candidate.get("id")) == back_id), None)
            if back is not None and len(card_face_uris(card)) == 2:
                try:
                    card = mixed_face_printing(card, back)
                    printing_id = card["id"]
                except ValueError:
                    pass
        label = state["image"]
        uris = card_face_uris(card)
        bounds = self._copy_image_bounds(state)
        stacked = stack_faces(bounds, len(uris))
        key = (printing_id, uris, bounds, stacked)
        if row.get("render_key") == key and row.get("photo") is not None:
            if state.get("hover_index") is None:
                label.configure(image=row["photo"], text="")
            return
        if row.get("preview_ticket"):
            row["preview_ticket"].set()
        if not uris:
            row["photo"] = None
            row["render_key"] = key
            row["status"] = "Aucun visuel disponible"
            label.configure(image="", text=row["status"])
            return
        if min(bounds) < 1:
            return
        # The previous image stays on screen until the new one is ready.
        row["render_key"] = key
        row["status"] = "Chargement de l’aperçu…"
        ticket = row["preview_ticket"] = threading.Event()
        paths = tuple(generator.preview_image_path(PREVIEW_DIR, uri) for uri in uris)
        self.preview_jobs.put(("copy_popup_image", state["generation"], row_index, purpose,
                               ticket, uris, paths, bounds, stacked))

    def _schedule_copy_image(self, state: dict) -> None:
        """Redraw the large image once the pane has stopped changing size."""
        if self.copy_popup_state is not state:
            return
        if state.get("resize_job"):
            self.root.after_cancel(state["resize_job"])

        def resize():
            state["resize_job"] = None
            if self.copy_popup_state is state:
                self._queue_copy_popup_preview(state["active_copy"])
                if state.get("hover_index") is not None:
                    self._queue_copy_hover(state["hover_index"])

        state["resize_job"] = self.root.after(COPY_IMAGE_RESIZE_DELAY_MS, resize)

    def _hover_copy_edition(self, index: int | None) -> None:
        """Preview the hovered printing in the card pane; leaving restores the choice."""
        state = self.copy_popup_state
        if state is None:
            return
        if state.get("hover_job"):
            self.root.after_cancel(state["hover_job"])
            state["hover_job"] = None
        current = state["rows"][state["active_copy"]]["choice"].current()
        if index is None or index == current:
            self._end_copy_hover(state)
            return

        def show():
            state["hover_job"] = None
            if self.copy_popup_state is state:
                self._queue_copy_hover(index)

        state["hover_job"] = self.root.after(COPY_HOVER_DELAY_MS, show)

    def _queue_copy_hover(self, index: int) -> None:
        state = self.copy_popup_state
        if state is None:
            return
        state["hover_index"] = index
        row_index = state["active_copy"]
        row = state["rows"][row_index]
        if row.get("hover_ticket"):
            row["hover_ticket"].set()
        label = state["image"]
        card = state["item"]["candidates"][index]
        uris = card_face_uris(card)
        if not uris:
            label.configure(image="", text="Aucun visuel disponible")
            return
        bounds = self._copy_image_bounds(state)
        if min(bounds) < 1:
            return
        stacked = stack_faces(bounds, len(uris))
        key = state["hover_key"] = (uris, bounds, stacked)
        cache = state["hover_cache"]
        if (thumbnail := cache.get(key)) is not None:
            cache.move_to_end(key)
            state["hover_photo"] = ImageTk.PhotoImage(data=thumbnail, master=label)
            label.configure(image=state["hover_photo"], text="")
            return
        ticket = row["hover_ticket"] = threading.Event()
        paths = tuple(generator.preview_image_path(PREVIEW_DIR, uri) for uri in uris)
        self.preview_jobs.put(("copy_popup_image", state["generation"], row_index, "hover",
                               ticket, uris, paths, bounds, stacked))

    def _end_copy_hover(self, state: dict, *, restore: bool = True) -> None:
        if state.get("hover_job"):
            self.root.after_cancel(state["hover_job"])
            state["hover_job"] = None
        if state.get("hover_index") is None:
            return
        state["hover_index"] = None
        if restore:
            # Without a restore the label still shows it: keep the image alive.
            state.pop("hover_photo", None)
        for row in state["rows"]:
            if row.get("hover_ticket"):
                row.pop("hover_ticket").set()
        if restore:
            row = state["rows"][state["active_copy"]]
            photo = row.get("photo")
            if photo is not None:
                state["image"].configure(image=photo, text="")
            else:
                # No image for the choice (none, failed or loading): say so.
                state["image"].configure(
                    image="", text=row.get("status") or "Chargement de l’aperçu…"
                )

    def _activate_copy(self, copy_index: int) -> None:
        """Edit another copy: the list and the large image follow it."""
        state = self.copy_popup_state
        if state is None or not 0 <= copy_index < len(state["rows"]):
            return
        if state["copy_list"] is not None:
            state["copy_list"].select(copy_index)
        if state["active_copy"] == copy_index:
            return
        self._end_copy_hover(state, restore=False)
        previous = state["rows"][state["active_copy"]]
        if previous.get("preview_ticket"):
            previous.pop("preview_ticket").set()
            previous.pop("render_key", None)
        state["active_copy"] = copy_index
        state["gallery"].select(state["rows"][copy_index]["choice"].current())
        self._sync_back_edition_choice(state)
        self._queue_copy_popup_preview(copy_index)
        self._refresh_copy_edition_info()

    def _sync_back_edition_choice(self, state: dict) -> None:
        """Show the back-printing choice of the active exemplar."""
        row = state["rows"][state["active_copy"]]
        index = row["choice"].current()
        cards = state["item"]["candidates"]
        front = cards[index] if 0 <= index < len(cards) else {}
        picker = state["back_choice"]
        if len(card_face_uris(front)) != 2 or generator.shares_printed_side(front):
            picker.pack_forget()
            return
        if not picker.winfo_manager():
            picker.pack(side="left", padx=(8, 0))
        back_id = row.get("back_id") or str(front.get("id", ""))
        ids = state["back_ids"]
        if not ids:
            picker.pack_forget()
            return
        fallback = ids.index(str(front["id"])) if str(front.get("id")) in ids else 0
        picker.current(ids.index(back_id) if back_id in ids else fallback)

    def _back_edition_changed(self, _event=None) -> None:
        state = self.copy_popup_state
        if state is None:
            return
        index = state["back_choice"].current()
        if index < 0:
            return
        row = state["rows"][state["active_copy"]]
        row["back_id"] = state["back_ids"][index]
        row["back_explicit"] = True
        row.pop("render_key", None)
        self._queue_copy_popup_preview(state["active_copy"])

    def _copy_row(self, state: dict, row_index: int) -> CopyRow:
        """The printing chosen for one copy, as the list of copies shows it."""
        cards = state["item"]["candidates"]
        index = state["rows"][row_index]["choice"].current()
        code = str(cards[index].get("set") or "").upper() if 0 <= index < len(cards) else ""
        dpi = "DPI …"
        if 0 <= index < len(cards):
            mode = ("both", "face1", "face2")[state["face_choice"].current()]
            card = cards[index]
            back_id = state["rows"][row_index].get("back_id")
            if back_id and back_id != str(card.get("id")):
                back = next((candidate for candidate in cards
                             if str(candidate.get("id")) == back_id), None)
                if back is not None and len(card_face_uris(card)) == 2:
                    try:
                        card = mixed_face_printing(card, back)
                    except ValueError:
                        pass
            uris = [preview_uri(card, face) for face in print_face_indexes(card, mode)]
            scores = [self.image_dpis.get(uri) for uri in uris]
            if (index in state["item"].get("candidate_dpi_errors", set())
                    or any(uri in self.image_dpis and self.image_dpis[uri] is None for uri in uris)):
                dpi = "DPI ?"
            elif scores and all(score is not None for score in scores):
                dpi = f"{min(scores):.0f} DPI"
            elif index in state["item"].get("candidate_dpis", {}) and mode == "both":
                dpi = f"{state['item']['candidate_dpis'][index]:.0f} DPI"
        return CopyRow(index, code, dpi)

    def _request_copy_list_thumbnails(self, order: list[int]) -> None:
        """Load the thumbnails of the copies in view, shared with the gallery cache."""
        state = self.copy_popup_state
        if state is None or state["copy_list"] is None:
            return
        copy_list = state["copy_list"]
        tickets = state["copy_thumb_tickets"]
        wanted = set(order)
        for index, (_key, ticket) in list(tickets.items()):
            if index not in wanted:
                ticket.set()
                del tickets[index]
        cards = state["item"]["candidates"]
        bounds = COPY_THUMB_BOUNDS
        for index in order:
            if index in tickets or index in copy_list.photos:
                continue
            # The front face alone: its illustration stands for the printing.
            # The bounds are not card-shaped, so these keys never meet the gallery's.
            faces = thumbnail_faces(cards[index], bounds[0])[:1]
            key = faces, bounds
            if not faces or key in state["thumb_failed"]:
                copy_list.set_thumbnail(index, None)
                continue
            if (cached := self.gallery_thumbnails.get(key)) is not None:
                self.gallery_thumbnails.move_to_end(key)
                copy_list.set_thumbnail(index, ImageTk.PhotoImage(cached, master=copy_list))
                continue
            ticket = threading.Event()
            tickets[index] = key, ticket
            self.preview_jobs.put(
                ("copy_list_thumbnail", state["generation"], ticket, index, faces, bounds),
                priority=1,
            )

    def _copy_list_thumbnail_ready(
        self, generation: object, ticket: threading.Event, index: int,
        faces: tuple[tuple[str, str], ...], bounds: tuple[int, int],
        thumbnail: Image.Image | None, error: str = "",
    ) -> None:
        if thumbnail is not None:
            self.gallery_thumbnails[(faces, bounds)] = thumbnail
            while len(self.gallery_thumbnails) > GALLERY_THUMBNAIL_CACHE_SIZE:
                self.gallery_thumbnails.popitem(last=False)
        state = self.copy_popup_state
        if state is None or state["generation"] is not generation:
            return
        if thumbnail is None and not ticket.is_set():
            state["thumb_failed"].add((faces, bounds))
        entry = state["copy_thumb_tickets"].get(index)
        if entry is None or entry[1] is not ticket or ticket.is_set():
            return
        del state["copy_thumb_tickets"][index]
        copy_list = state["copy_list"]
        copy_list.set_thumbnail(
            index, None if thumbnail is None else ImageTk.PhotoImage(thumbnail, master=copy_list)
        )

    def _gallery_entries(self, item: dict, indices: list[int]) -> list[GalleryEntry]:
        cards = item.get("candidates", [])
        dpis = item.get("candidate_dpis", {})
        errors = item.get("candidate_dpi_errors", set())
        entries = []
        for index in indices:
            card = cards[index]
            code = str(card.get("set") or "").upper()
            name = str(card.get("set_name") or code or "Édition sans nom")
            language = str(card.get("lang") or "").upper()
            scryfall = printing_is_scryfall(card)
            fallback = {"large": " · JPEG large", "normal": " · JPEG normal",
                        "mixed": " · JPEG"}.get(card.get("image_format"), "")
            entries.append(GalleryEntry(
                index,
                f"{name} ({code})" if code else name,
                f"#{card.get('collector_number', '?')} · {language}",
                printing_provider(card) + fallback,
                scryfall,
                candidate_capsule_style(index, dpis, errors, generator.LOW_RESOLUTION_DPI),
            ))
        return entries

    def _refresh_copy_gallery(self, state: dict | None = None, *, reset: bool = False, renumbered: bool = False) -> None:
        """Show the printings the filters keep, with their current resolution."""
        state = state or self.copy_popup_state
        if state is None or self.copy_popup_state is not state:
            return
        item = state["item"]
        indices = self._extension_indices(item, state["extension"])
        entries = self._gallery_entries(item, indices)
        gallery = state["gallery"]
        selected = state["rows"][state["active_copy"]]["choice"].current()
        if reset or renumbered:
            # An explicit opening starts at the top. Background additions can
            # renumber candidates, but must not interrupt manual scrolling.
            gallery.set_entries(entries, selected, reveal=False)
            if reset:
                gallery.scroll_to(0)
        else:
            gallery.update_entries(entries)
        count_text = (
            "Aucune édition" if not indices
            else "1 édition" if len(indices) == 1 else f"{len(indices)} éditions"
        )
        state["count"].configure(text=count_text)
        self._refresh_copy_edition_info()

    def _request_gallery_thumbnails(self, order: list[int], bounds: tuple[int, int]) -> None:
        """Load the thumbnails the list shows, cancelling those scrolled away."""
        state = self.copy_popup_state
        if state is None:
            return
        state["gallery_visible"] = tuple(order)
        gallery = state["gallery"]
        tickets = state["thumb_tickets"]
        wanted = set(order)
        for index, (key, ticket) in list(tickets.items()):
            if index not in wanted or key[1] != bounds:
                ticket.set()
                del tickets[index]
        cards = state["item"]["candidates"]
        for index in order:
            if index in tickets or index in gallery.photos:
                continue
            faces = thumbnail_faces(cards[index], bounds[0])
            if not faces:
                gallery.set_thumbnail(index, None)
                continue
            key = faces, bounds
            if key in state["thumb_failed"]:
                # Already failed in this window: do not download it again on each scroll.
                gallery.set_thumbnail(index, None)
                continue
            if (cached := self.gallery_thumbnails.get(key)) is not None:
                self.gallery_thumbnails.move_to_end(key)
                gallery.set_thumbnail(index, ImageTk.PhotoImage(cached, master=gallery))
                continue
            ticket = threading.Event()
            tickets[index] = key, ticket
            # Behind the large image and the visible tiles; the four workers bound the load.
            self.preview_jobs.put(
                ("gallery_thumbnail", state["generation"], ticket, index, faces, bounds),
                priority=1,
            )

    def _gallery_thumbnail_ready(
        self, generation: object, ticket: threading.Event, index: int,
        faces: tuple[tuple[str, str], ...], bounds: tuple[int, int],
        thumbnail: Image.Image | None, error: str = "",
    ) -> None:
        if thumbnail is not None:
            self.gallery_thumbnails[(faces, bounds)] = thumbnail
            while len(self.gallery_thumbnails) > GALLERY_THUMBNAIL_CACHE_SIZE:
                self.gallery_thumbnails.popitem(last=False)
        state = self.copy_popup_state
        if state is None or state["generation"] is not generation:
            return
        if thumbnail is None and not ticket.is_set():
            state["thumb_failed"].add((faces, bounds))
        entry = state["thumb_tickets"].get(index)
        if entry is None or entry[1] is not ticket or ticket.is_set():
            return
        del state["thumb_tickets"][index]
        gallery = state["gallery"]
        gallery.set_thumbnail(
            index, None if thumbnail is None else ImageTk.PhotoImage(thumbnail, master=gallery)
        )

    def _clamp_copy_sash(self, state: dict) -> None:
        """After a drag, keep both panes usable and remember the new proportion."""
        panes = state["panes"]
        width = panes.winfo_width()
        if width > 1:
            position = panes.sashpos(0)
            clamped = clamp_sash(position, width)
            if clamped != position:
                panes.sashpos(0, clamped)
            state["sash_ratio"] = clamped / width

    def _place_copy_sash(self, state: dict) -> None:
        if self.copy_popup_state is not state:
            return
        panes = state["panes"]
        width = panes.winfo_width()
        if width > 1:
            position = clamp_sash(round(width * state["sash_ratio"]), width)
            if panes.sashpos(0) != position:
                panes.sashpos(0, position)

    def _layout_copy_footer(self, state: dict) -> None:
        """One row when everything fits, otherwise the actions wrap under the navigation."""
        if "footer_end" not in state:
            return
        footer, start, end = state["footer"], state["footer_start"], state["footer_end"]
        fits = start.winfo_reqwidth() + end.winfo_reqwidth() + 24 <= footer.winfo_width()
        place = (0, 2) if fits else (1, 0)
        if state.get("footer_place") != place:
            state["footer_place"] = place
            row, column = place
            end.grid(row=row, column=column, columnspan=3 if column == 0 else 1,
                     sticky="e", pady=(0 if fits else 6, 0))

    def _copy_popup_key(self, event) -> str | None:
        """Enter closes the window, unless the focus is on a button (Enter presses it)."""
        widget = event.widget
        if isinstance(widget, ttk.Button):
            widget.invoke()
        else:
            self._close_copy_popup(True)
        return "break"

    def _copy_popup_wheel(self, event) -> str | None:
        state = self.copy_popup_state
        if state is None:
            return None
        window = state["window"]
        # The native face and extension menus own the wheel while they are open.
        grab = window.tk.call("grab", "current", str(window))
        if grab and window.tk.call("winfo", "class", grab) == "ComboboxPopdown":
            return None
        pointed = window.winfo_containing(event.x_root, event.y_root)
        if pointed is None:
            return None
        if (copy_list := state["copy_list"]) is not None and (
            str(pointed) + "."
        ).startswith(str(copy_list) + "."):
            return copy_list.scroll(event)
        pane = str(state["list_pane"])
        if (str(pointed) + ".").startswith(pane + "."):
            return state["gallery"].scroll(event)
        return None

    def _adjacent_visible_edition_item(self, current: dict, *, previous=False) -> dict | None:
        sections = self.preview_layout_sections
        found = False
        for section in reversed(sections) if previous else sections:
            entries = section["matching"]
            for _, item in reversed(entries) if previous else entries:
                if found and preview_can_choose_edition(item):
                    return item
                if item is current:
                    found = True
        return None

    def _update_copy_navigation(self) -> None:
        state = self.copy_popup_state
        if not state or "apply_next" not in state:
            return
        item = state["item"]
        following = self._adjacent_visible_edition_item(item)
        previous = self._adjacent_visible_edition_item(item, previous=True)
        state["apply_next"].configure(state="normal" if following else "disabled")
        state["apply_previous"].configure(state="normal" if previous else "disabled")
        printing = state["apply_print"]
        if following is None:
            printing.pack(side="left", padx=(6, 0), after=state["apply_next"])
            printing.state(["disabled"] if self.continue_button.instate(["disabled"])
                           else ["!disabled"])
        else:
            printing.pack_forget()
        if "footer" in state:
            self._layout_copy_footer(state)

    def _apply_copy_and_next(self, _event=None) -> str:
        return self._apply_copy_and_move()

    def _apply_copy_and_move(self, *, previous=False) -> str:
        state = self.copy_popup_state
        if state and (target := self._adjacent_visible_edition_item(
            state["item"], previous=previous
        )):
            if self._close_copy_popup(True):
                self._show_edition_item(target)
        return "break"

    def _apply_copy_and_print(self) -> None:
        if self.continue_button.instate(["!disabled"]):
            if self._close_copy_popup(True):
                self.continue_button.invoke()

    def _show_edition_item(self, target: dict) -> None:
        x, y, width, height = target["virtual_rect"]
        inset = sum(
            self.preview_canvas.winfo_pixels(self.preview_canvas.cget(option))
            for option in ("borderwidth", "highlightthickness")
        )
        left = self.preview_canvas.canvasx(inset)
        viewport_width = max(1, self.preview_canvas.winfo_width() - 2 * inset)
        if x < left or width >= viewport_width:
            self.preview_canvas.xview_moveto(x / self.preview_content_width)
        elif x + width > left + viewport_width:
            self.preview_canvas.xview_moveto(
                (x + width - viewport_width) / self.preview_content_width
            )
        top = self.preview_canvas.canvasy(0)
        viewport = self.preview_canvas.winfo_height()
        heading = self.preview_sticky_frame.winfo_reqheight()
        if y < top + heading or y + height > top + viewport:
            self.preview_canvas.yview_moveto(max(0, y - heading) / self.preview_content_height)
        self._open_copy_editions(target["kind"], target["grid_index"])
        self._schedule_virtual_tile_sync()

    def _open_copy_editions(self, kind: str, grid_index: int):
        if (state := self.copy_popup_state) is not None:
            # One edition window at a time: its state is shared.
            state["window"].lift()
            state["window"].focus_set()
            return
        self._hide_list_zoom()
        item = self._item_for(kind, grid_index)
        quantity = int(item.get("quantity", 1))
        candidates = item.get("candidates", [])
        if not preview_can_choose_edition(item):
            return
        ids = copy_printing_ids(
            item.get("copy_printing_ids", []),
            (item.get("selected") or {}).get("id"), quantity,
        )
        single = quantity == 1
        popup = tk.Toplevel(self.root)
        popup_title = (
            f"Choisir l’édition — {item['name']}" if single
            else f"Éditions par exemplaire — {item['name']}"
        )
        popup.title(popup_title)
        popup.transient(self.root)
        work = monitor_work_area(self.root)
        left, top, right, bottom = work
        # About 80 % of the main window, kept inside the work area by _center_dialog.
        size = dialog_size(
            (self.root.winfo_width(), self.root.winfo_height()),
            (right - left - 24, bottom - top - 40),
            self.copy_popup_sizes.get(single),
        )
        width, height = self._center_dialog(popup, size, work)
        popup.minsize(min(DIALOG_MIN_SIZE[0], width), min(DIALOG_MIN_SIZE[1], height))
        outer = ttk.Frame(popup, padding=10)
        outer.pack(fill="both", expand=True)
        panes = ttk.PanedWindow(outer, orient="horizontal")
        panes.pack(fill="both", expand=True)
        card_pane = ttk.Frame(panes, padding=(0, 0, 8, 0))
        list_pane = ttk.Frame(panes, padding=(8, 0, 0, 0))
        panes.add(card_pane, weight=3)
        panes.add(list_pane, weight=2)

        # Card pane: the list of copies, then the large image and the controls of
        # the copy being edited.
        copy_list = apply_all = None
        card_body = card_pane
        if not single:
            copies_pane = ttk.Frame(card_pane)
            copies_pane.pack(side="left", fill="y", padx=(0, 10))
            copy_list = CopyList(
                copies_pane, self.ui_colors,
                on_select=self._activate_copy,
                on_visible=self._request_copy_list_thumbnails,
            )
            copy_list.pack(fill="both", expand=True)
            card_body = ttk.Frame(card_pane)
            card_body.pack(side="left", fill="both", expand=True)
        image = ttk.Label(card_body, text="Chargement de l’aperçu…", anchor="center")
        controls = ttk.Frame(card_body)
        controls.pack(side="bottom", fill="x", pady=(6, 0))
        image.pack(fill="both", expand=True)
        # Under the large card: its extension, its resolution and its image size.
        edition_info = ttk.Label(
            controls, style="EditionInfo.TLabel", anchor="center", justify="center",
        )
        edition_info.pack(fill="x")
        navigation = ttk.Frame(controls)
        navigation.pack(fill="x", pady=(4, 0))
        details = ttk.Frame(navigation)
        details.pack(side="left", fill="x", expand=True)
        face_choice = ttk.Combobox(
            details, values=("Les deux faces", "Face 1 uniquement", "Face 2 uniquement"),
            width=20, state="readonly",
        )
        modes = ("both", "face1", "face2")
        mode = item.get("face_mode", "both")
        face_choice.current(modes.index(mode) if mode in modes else 0)
        back_choices = [card for card in candidates
                        if len(card_face_uris(card)) == 2
                        and not generator.shares_printed_side(card)
                        and not card.get("mixed_face_source_ids")]
        back_ids = [str(card["id"]) for card in back_choices]
        back_choice = ttk.Combobox(
            details, state="readonly", width=42,
            values=[f"Face 2 · {card.get('set_name') or card.get('set')} "
                    f"#{card.get('collector_number', '?')} · {str(card.get('lang', '')).upper()}"
                    for card in back_choices],
        )
        back_choice.bind("<<ComboboxSelected>>", self._back_edition_changed)
        attach_extension_typeahead(back_choice)
        details_link = ttk.Button(
            details, text="Chercher sur Scryfall",
            command=lambda: self._search_scryfall(kind, grid_index),
        )
        details_label = ttk.Label(controls, wraplength=420, justify="left")
        def wrap_details(event: tk.Event) -> None:
            for label in (details_label, edition_info):
                label.configure(wraplength=max(200, event.width - 8))

        controls.bind("<Configure>", wrap_details)

        # List pane: compact filters, the number of printings, then the gallery.
        filters = ttk.Frame(list_pane)
        filters.pack(fill="x")
        extension_bar = ttk.Frame(filters)
        extension_bar.pack(anchor="w", fill="x")
        extension = self._extension_picker(
            extension_bar, self._apply_popup_extension, label_padding=0, width=65,
        )
        extension.set(self.extension_picker.get())
        self._populate_extensions(extension, (item,))
        # The count, the custom visual and the filter switches share one line,
        # wrapped when the pane is narrow.
        summary = ttk.Frame(list_pane, height=1)
        summary.pack(fill="x", pady=(6, 2))
        count = ttk.Label(summary, style="Muted.TLabel")
        custom_visual = ttk.Button(
            summary, text="+ Visuel personnalisé", command=self._add_custom_edition,
        )
        switches = self._add_edition_switches(summary)
        flow = [count, custom_visual, *switches]
        summary.bind("<Configure>", lambda _event: self._layout_flow(summary, flow))
        if item.get("kind") == "token":
            sources = ttk.Frame(list_pane)
            sources.pack(anchor="w", pady=(2, 0))
            self._token_sources(sources)
        hint = ttk.Label(
            list_pane,
            text="Image conseillée : 750 × 1 050 px minimum · 300 DPI · format vertical.",
            style="Muted.TLabel", justify="left",
        )
        hint.pack(anchor="w", fill="x", pady=(2, 0))
        hint.bind("<Configure>", lambda event: hint.configure(wraplength=max(200, event.width)))
        random_bar = ttk.Frame(list_pane)
        random_bar.pack(fill="x", pady=(2, 4))
        if not single:
            ttk.Button(
                random_bar, text="Aléatoire pour tous",
                command=lambda: self._randomize_copy_editions(all_copies=True),
                style="Quiet.TButton",
            ).pack(side="right", padx=(4, 0))
        ttk.Button(
            random_bar, text="Aléatoire",
            command=self._randomize_copy_editions, style="Quiet.TButton",
        ).pack(side="right")
        gallery = EditionGallery(
            list_pane, self.ui_colors,
            on_select=lambda index: self._select_copy_edition(
                self.copy_popup_state["active_copy"], index
            ),
            on_hover=self._hover_copy_edition,
            on_visible=self._request_gallery_thumbnails,
        )
        gallery.pack(fill="both", expand=True)
        if not single:
            apply_all = ttk.Button(
                list_pane, text="Appliquer à tous", style="Quiet.TButton",
                command=self._apply_edition_to_all_copies,
            )
            apply_all.pack(side="bottom", before=gallery, anchor="e", pady=(6, 0))

        # Full-width footer: card navigation on the left, the decision on the right.
        footer = ttk.Frame(outer)
        footer.pack(side="bottom", before=panes, fill="x", pady=(8, 0))
        ttk.Separator(outer, orient="horizontal").pack(
            side="bottom", before=panes, fill="x", pady=(8, 0)
        )
        footer.columnconfigure(1, weight=1)
        footer_start = ttk.Frame(footer)
        footer_start.grid(row=0, column=0, sticky="w")
        footer_end = ttk.Frame(footer)

        state = {
            "window": popup, "generation": object(), "item": item,
            "kind": kind, "grid_index": grid_index, "rows": [], "single": single,
            "extension": extension, "face_choice": face_choice,
            "back_choice": back_choice, "back_ids": back_ids, "details": details,
            "details_label": details_label, "details_link": details_link,
            "controls": controls, "panes": panes, "card_pane": card_pane,
            "list_pane": list_pane, "image": image, "gallery": gallery, "count": count,
            "edition_info": edition_info, "summary": summary, "switches": switches,
            "apply_all": apply_all, "copy_list": copy_list, "copy_thumb_tickets": {}, "active_copy": 0,
            "thumb_tickets": {}, "thumb_failed": set(), "hover_cache": OrderedDict(),
            "hover_index": None,
            "footer": footer, "footer_start": footer_start, "footer_end": footer_end,
            "candidate_ids": tuple(str(card.get("id", "")) for card in candidates),
            "sash_ratio": self.copy_popup_ratios.get(single, LEFT_PANE_SHARE),
        }
        self.copy_popup_state = state
        def face_mode_chosen(_event: tk.Event) -> None:
            self._refresh_copy_popup_candidates(item)

        face_choice.bind("<<ComboboxSelected>>", face_mode_chosen)
        by_id = {str(card.get("id", "")): index for index, card in enumerate(candidates)}
        default_index = by_id.get(str((item.get("selected") or {}).get("id", "")), 0)
        for copy_index in range(quantity):
            saved = candidates[by_id[ids[copy_index]]] if ids[copy_index] in by_id else {}
            sources = saved.get("mixed_face_source_ids") or []
            selected_index = by_id.get(sources[0] if sources else ids[copy_index], default_index)
            state["rows"].append({
                "choice": CopyChoice(
                    lambda: self._extension_indices(item, extension), selected_index
                ),
                "preview": image,
                "selected_id": str(candidates[selected_index].get("id", "")),
                "back_id": sources[1] if len(sources) == 2 else
                           str(candidates[selected_index].get("id", "")),
                "back_explicit": bool(sources),
                "photo": None,
            })
        if copy_list is not None:
            copy_list.set_rows([self._copy_row(state, i) for i in range(quantity)])

        state["apply_previous"] = self._icon_button(
            footer_start, "back", text="Carte précédente", compound="left", style="Quiet.TButton",
            command=lambda: self._apply_copy_and_move(previous=True),
        )
        state["apply_previous"].action_hint_text = "Revenir à la carte précédente"
        state["apply_previous"].pack(side="left")
        # A card crossed out, in the theme's text and error colours.
        state["remove_copies"] = self._icon_button(
            footer_start, "remove-card", text="Retirer de l’impression…",
            style="CopyRemove.TButton", command=self._remove_copy_popup_copies,
            icon_size=COPY_REMOVE_ICON_SIZE,
        )
        state["remove_copies"].pack(side="left", padx=(6, 0))
        # Each choice is applied as soon as it is made: no Apply or Cancel.
        state["apply_next"] = self._icon_button(
            footer_end, "next", text="Carte suivante",
            command=self._apply_copy_and_next, compound="left",
        )
        state["apply_next"].pack(side="left")
        state["apply_print"] = self._icon_button(
            footer_end, "pdf", text="Passer à l’impression",
            command=self._apply_copy_and_print, compound="left",
        )
        self._update_copy_navigation()
        footer.bind("<Configure>", lambda _event: self._layout_copy_footer(state))
        self._layout_copy_footer(state)

        image.bind("<Configure>", lambda _event: self._schedule_copy_image(state))
        panes.bind("<ButtonRelease-1>", lambda _event: self._clamp_copy_sash(state), add="+")
        # The panes keep their proportion when the window is resized.
        panes.bind("<Configure>", lambda _event: self._place_copy_sash(state))
        for sequence in ("<Control-Return>", "<Control-KP_Enter>"):
            popup.bind(sequence, self._apply_copy_and_next)
        for sequence in ("<Return>", "<KP_Enter>"):
            popup.bind(sequence, self._copy_popup_key)
        popup.bind("<Escape>", lambda _event: self._close_copy_popup(True))
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            popup.bind(sequence, self._copy_popup_wheel)
        popup.protocol("WM_DELETE_WINDOW", lambda: self._close_copy_popup(True))
        self._refresh_copy_popup_details(item)
        popup.update_idletasks()
        self._place_copy_sash(state)
        self._refresh_copy_gallery(state, reset=True)
        self._queue_copy_popup_preview(0)
        gallery.canvas.focus_set()
        popup.grab_set()
        self._schedule_variant_scan(kind, grid_index)

    def _commit_copy_popup(self, state: dict) -> bool:
        """Apply the copies' printings and face mode to the deck, as the window closes."""
        # The deck refresh must not reach back into the window being applied.
        self.copy_popup_state = None
        try:
            return self._apply_copy_choices(state)
        finally:
            self.copy_popup_state = state

    def _apply_copy_choices(self, state: dict) -> bool:
        item = state["item"]
        popup = state["window"]
        candidates = item["candidates"]
        by_id = {str(card.get("id")): card for card in candidates}
        selected_ids = []
        for row in state["rows"]:
            front_id = str(row["selected_id"])
            back_id = row.get("back_id")
            if back_id and back_id != front_id:
                front, back = by_id.get(front_id), by_id.get(back_id)
                if front is None or back is None:
                    messagebox.showerror(
                        "Face introuvable", "Une édition de face n’est plus disponible.",
                        parent=popup,
                    )
                    return False
                try:
                    mixed = mixed_face_printing(front, back)
                except ValueError as exc:
                    messagebox.showerror("Faces incompatibles", str(exc), parent=popup)
                    return False
                if mixed["id"] not in by_id:
                    candidates.append(mixed)
                    by_id[mixed["id"]] = mixed
                front_id = mixed["id"]
            selected_ids.append(front_id)
        face_mode = ("both", "face1", "face2")[state["face_choice"].current()]
        changed_mode = item.get("face_mode", "both") != face_mode
        item["face_mode"] = face_mode
        if (choice := item.get("face_mode_widget")) is not None:
            choice.current(state["face_choice"].current())
        if changed_mode:
            self._apply_face_mode_to_preview(item)
        if len(selected_ids) == int(item.get("quantity", 1)) and all(selected_ids):
            previous_copy_ids = item.get("copy_printing_ids")
            if previous_copy_ids == selected_ids and not changed_mode:
                return True
            item["copy_printing_ids"] = selected_ids
            first = next(
                (index for index, card in enumerate(item["candidates"])
                 if str(card.get("id", "")) == selected_ids[0]),
                -1,
            )
            current = str((item.get("selected") or {}).get("id", ""))
            if first >= 0 and current != selected_ids[0]:
                try:
                    self._variant_changed(
                        state["kind"], state["grid_index"], reset_copy_choices=False,
                        selected_index=first,
                    )
                except (tk.TclError, ValueError, IndexError) as exc:
                    item["copy_printing_ids"] = previous_copy_ids
                    self._append_log(f"[ÉDITION] Application impossible : {exc}")
                    messagebox.showerror("Édition impossible à appliquer", str(exc),
                                         parent=popup)
                    return False
            else:
                # Same edition: keep its notes and previews, measure the copies.
                self._queue_item_quality(item)
            self._update_copy_choice_button(item)
        return True

    def _close_copy_popup(self, apply: bool = True):
        """Close the edition window; its choices are applied unless ``apply`` is false."""
        state = self.copy_popup_state
        if state is None:
            return False
        if apply and not self._commit_copy_popup(state):
            return False
        self._end_copy_hover(state, restore=False)
        if state.get("resize_job"):
            self.root.after_cancel(state["resize_job"])
        for tickets in (state["thumb_tickets"], state["copy_thumb_tickets"]):
            for _key, ticket in tickets.values():
                ticket.set()
            tickets.clear()
        for row in state["rows"]:
            if row.get("preview_ticket"):
                row["preview_ticket"].set()
        self.copy_popup_state = None
        popup = state["window"]
        width, height = popup.winfo_width(), popup.winfo_height()
        if width >= DIALOG_MIN_SIZE[0] and height >= DIALOG_MIN_SIZE[1]:
            self.copy_popup_sizes[state["single"]] = (width, height)
            self.copy_popup_ratios[state["single"]] = state["sash_ratio"]
        try:
            popup.grab_release()
            popup.destroy()
        except tk.TclError:
            pass
        return True

    def _refresh_copy_popup_details(self, item: dict) -> None:
        state = self.copy_popup_state
        if state is None or state["item"] is not item:
            return
        notes = "\n".join(self._printing_notes(item))
        label = state["details_label"]
        if notes:
            if label.cget("text") != notes:
                label.configure(text=notes)
            if not label.winfo_manager():
                label.pack(fill="x", pady=(4, 0))
        elif label.winfo_manager():
            label.pack_forget()
        link = state["details_link"]
        if item.get("show_scryfall_link"):
            if not link.winfo_manager():
                link.pack(side="right")
        else:
            link.pack_forget()
        # The face choice applies to every copy: offer it when one shows two faces.
        face_choice = state["face_choice"]
        cards = item.get("candidates", [])
        two_faces = any(
            0 <= (index := row["choice"].current()) < len(cards)
            and len(card_face_uris(cards[index])) == 2
            for row in state["rows"]
        )
        if two_faces:
            if not face_choice.winfo_manager():
                face_choice.pack(side="left")
        else:
            face_choice.pack_forget()

    def _refresh_copy_popup_candidates(self, item: dict):
        state = self.copy_popup_state
        if state is None or state["item"] is not item:
            return
        self._populate_extensions(state["extension"], (item,))
        candidates = item["candidates"]
        back_choices = [card for card in candidates
                        if len(card_face_uris(card)) == 2
                        and not generator.shares_printed_side(card)
                        and not card.get("mixed_face_source_ids")]
        state["back_ids"] = [str(card["id"]) for card in back_choices]
        state["back_choice"].configure(values=[
            f"Face 2 · {card.get('set_name') or card.get('set')} "
            f"#{card.get('collector_number', '?')} · {str(card.get('lang', '')).upper()}"
            for card in back_choices
        ])
        by_id = {str(card.get("id", "")): index for index, card in enumerate(candidates)}
        for row in state["rows"]:
            selected_index = by_id.get(row.get("selected_id", ""))
            if selected_index is not None and row["choice"].current() != selected_index:
                row["choice"].current(selected_index)
        ids = tuple(str(card.get("id", "")) for card in candidates)
        reset = ids != state["candidate_ids"]
        if reset:
            # New printings shift the indices: forget the hover and the thumbnails
            # keyed by index, or they would show another printing.
            self._end_copy_hover(state)
            state["candidate_ids"] = ids
            state["thumb_failed"].clear()  # New sources: worth another try.
            for _key, ticket in state["thumb_tickets"].values():
                ticket.set()
            state["thumb_tickets"].clear()
            state["gallery"].clear_thumbnails()
        self._refresh_copy_gallery(state, renumbered=reset)
        if state["copy_list"] is not None:
            for index in range(len(state["rows"])):
                state["copy_list"].set_row(index, self._copy_row(state, index))
        self._refresh_copy_popup_details(item)
        self._sync_back_edition_choice(state)

    def _show_copy_popup_preview(
        self,
        generation: object,
        row_index: int,
        purpose: str,
        ticket: threading.Event,
        thumbnail: bytes | None,
        error: str = "",
        sizes: tuple[tuple[int, int], ...] = (),
    ):
        state = self.copy_popup_state
        if not state or state["generation"] is not generation or ticket.is_set():
            return
        row = state["rows"][row_index]
        if row.get(purpose + "_ticket") is not ticket:
            return
        row.pop(purpose + "_ticket")
        label = state["image"]
        active = row_index == state["active_copy"]
        hovering = state.get("hover_index") is not None
        if purpose == "hover":
            if not active or not hovering:
                return
            if error or thumbnail is None:
                label.configure(image="", text="Aperçu indisponible")
                return
            cache = state["hover_cache"]
            cache[state["hover_key"]] = thumbnail
            while len(cache) > COPY_HOVER_CACHE_SIZE:
                cache.popitem(last=False)
            state["hover_photo"] = ImageTk.PhotoImage(data=thumbnail, master=label)
            label.configure(image=state["hover_photo"], text="")
            return
        if error or thumbnail is None:
            row["photo"] = None
            row["status"] = "Aperçu indisponible"
            if active and not hovering:
                label.configure(image="", text=row["status"])
            return
        row["photo"] = ImageTk.PhotoImage(data=thumbnail, master=label)
        row["pixel_sizes"] = sizes
        if active:
            self._refresh_copy_edition_info()
        if active and not hovering:
            label.configure(image=row["photo"], text="")


    @staticmethod
    def _update_zoom_image(parent, window, photo) -> tk.Toplevel:
        if window is None:
            window = tk.Toplevel(parent)
            window.withdraw()
            window.overrideredirect(True)
            window.transient(parent)
            tk.Label(window, name="image", bd=0, highlightthickness=0).pack()
        label = window.children["image"]
        label.configure(image=photo)
        label.photo = photo
        return window

    @staticmethod
    def _map_zoom_window(window: tk.Toplevel, x: int, y: int) -> None:
        window.geometry(f"+{x}+{y}")
        if not window.winfo_ismapped():
            window.deiconify()
        window.lift()

    def _update_edition_activity(self) -> None:
        if not hasattr(self, "edition_activity"):
            return
        pending = sum(item.get("placeholder_search_state") == "running"
                      for item in (*self.card_items, *self.token_items) if item["quantity"] > 0)
        self.edition_activity.set(f"Éditions complémentaires en cours · {pending} visuel(s)" if pending else "")
        if self.copy_popup_state:
            self._refresh_copy_popup_details(self.copy_popup_state["item"])

    def _refresh_tile_resolution(self, item: dict) -> None:
        self._refresh_dpi_capsule(item)
        self._refresh_copy_popup_details(item)

    def _refresh_dpi_capsule(self, item: dict) -> None:
        capsule = item.get("dpi_capsule")
        if capsule is None:
            return
        dpi, unavailable, pending = self._item_print_quality(item)
        item["effective_dpi"] = dpi
        colors = self.ui_colors
        # The edition window's list draws the same capsule from the same rule.
        style = dpi_capsule_style(dpi, unavailable, pending, generator.LOW_RESOLUTION_DPI)
        text, fill, foreground = style.text, colors[style.fill], colors[style.foreground]
        hint = ""
        if unavailable:
            hint = "Résolution indisponible pour au moins un visuel à imprimer."
        elif style.foreground == "warning":
            hint = "Résolution inférieure au seuil de 200 DPI."
        key = text, fill, foreground, colors["surface"]
        if getattr(capsule, "dpi_style", None) == key:
            return
        capsule.dpi_style = key
        capsule.action_hint_text = hint
        capsule.delete("all")
        caption = capsule.create_text(0, 0, text=text, fill=foreground, font=("Segoe UI", 8))
        left, top, right, bottom = capsule.bbox(caption)
        width, height = right - left + 10, bottom - top + 2
        capsule.configure(width=width, height=height, background=colors["surface"])
        radius = height / 2
        background = capsule.create_line(
            radius, radius, width - radius, radius, fill=fill, width=height, capstyle="round",
        )
        capsule.tag_lower(background)
        capsule.coords(caption, width / 2, height / 2)

    @staticmethod
    def _printing_notes(item: dict) -> list[str]:
        notes = [item[field] for field in ("warning", "resolution_message") if item.get(field)]
        if item.get("preview_errors"):
            notes.append("Un aperçu est indisponible.")
        status = item.get("placeholder_search_state")
        if status == "running":
            notes.append("Recherche d’éditions FR/EN en cours…")
        elif status == "failed":
            notes.append("Recherche d’éditions partiellement indisponible.")
        return notes

    def _maybe_search_placeholder_editions(self, kind: str, grid_index: int,
                                           card: dict | None, *, low_resolution=False):
        if not card or self.preparation_loading:
            return
        has_two_faces = not generator.shares_printed_side(card) and (
            len(card.get("card_faces") or []) > 1
            or len(list(generator.image_candidates(card))) == 2
        )
        has_localized_placeholder = generator.is_localized_placeholder(card)
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        has_localized_placeholder |= bool(item.get("localized_placeholder_seen"))
        warning = str(item.get("warning") or "").casefold()
        has_no_french_warning = "aucune impression française trouvée" in warning
        has_single_printing = len(item.get("candidates") or []) == 1
        if not (
            has_two_faces or has_localized_placeholder
            or has_no_french_warning or has_single_printing or low_resolution
        ):
            return
        if item.get("placeholder_search_state") in {"running", "complete", "failed"}:
            if item.get("placeholder_search_state") == "complete":
                item["scryfall_check_started"] = True
            return
        generation = object()
        item["placeholder_generation"] = generation
        item["placeholder_search_state"] = "running"
        # Search both languages and providers once for every fallback case;
        # this also prevents a duplicate DPI-triggered Scryfall-only lookup.
        item["scryfall_check_started"] = True
        name = (card.get("oracleName") or card.get("oracle_name") or card.get("name")
                or item.get("name", ""))
        oracle_id = (item.get("printing") or {}).get("oracle_id") or card.get("oracle_id")
        reasons = []
        if has_two_faces:
            reasons.append("carte à deux faces")
        if has_localized_placeholder:
            reasons.append("image localisée indisponible")
        if has_no_french_warning:
            reasons.append("aucune impression française trouvée")
        if has_single_printing:
            reasons.append("une seule impression disponible")
        if low_resolution:
            reasons.append("résolution inférieure à 200 DPI")
        self._update_edition_activity()
        reason = " et ".join(reasons)
        self._append_log(
            f"[ÉDITIONS] {item['name']} : recherche FR/EN Gatherer et Scryfall ({reason})…")
        self.edition_jobs.put((self.preview_generation, kind, grid_index, generation, name, oracle_id))

    def _edition_worker(self) -> None:
        while (job := self.edition_jobs.get()) is not None:
            if job[0] is self.preview_generation:
                self._placeholder_editions_worker(*job[1:])

    def _placeholder_editions_worker(self, kind: str, grid_index: int, generation: object,
                                     name: str, oracle_id: str | None):
        gatherer_printings = []
        scryfall_printings = []
        gatherer_error = ""
        scryfall_errors = []
        session: requests.Session | None = None
        own_session: requests.Session | None = None
        try:
            catalog = getattr(self, "prepared_catalog", None) or self._fallback_catalog()
            # The catalog owns this session and its request pacing.
            session = generator.metadata_session(catalog)
            gatherer_printings = generator.printings_for_name(catalog, name)
            gatherer_printings = [card for card in gatherer_printings
                                  if card.get("lang") in {"fr", "en"} and generator.has_printable_image(card)]
        except Exception as exc:
            gatherer_error = str(exc)
        if session is None:
            session = own_session = requests.Session()
            session.headers.update(generator.HEADERS)
        try:
            scryfall_printings = self._placeholder_scryfall_printings(
                session, kind, name, oracle_id, scryfall_errors)
        finally:
            if own_session is not None:
                own_session.close()
        self.events.put(("placeholder_editions_ready", (
            kind, grid_index, generation, gatherer_printings, scryfall_printings,
            gatherer_error, "; ".join(scryfall_errors))))

    def _fallback_catalog(self):
        """One shared catalog for a restored deck, so requests keep one pace."""
        with self.fallback_catalog_lock:
            if self.fallback_catalog is None:
                self.fallback_catalog = generator.GathererCatalog(CACHE_DIR, self.api_logger)
            return self.fallback_catalog

    def _placeholder_scryfall_printings(self, session: requests.Session, kind: str, name: str,
                                        oracle_id: str | None, errors: list[str]) -> list[dict]:
        scryfall_printings: list[dict] = []
        for language in ("fr", "en"):
            try:
                results = generator.scryfall_printings_for_name(
                    name, language, CACHE_DIR, session, self.api_logger,
                    oracle_id=oracle_id, tokens_only=kind == "token")
                results = [card for card in results
                           if card.get("lang") in {"fr", "en"} and generator.has_printable_image(card)
                           and (kind != "token" or
                                generator.is_scryfall_token_printing(card, oracle_id))]
                scryfall_printings.extend(results)
            except Exception as exc:
                errors.append(f"{language.upper()}: {exc}")
        return scryfall_printings

    def _add_placeholder_editions(self, kind: str, grid_index: int, generation: object,
                                  gatherer_printings: list[dict],
                                  scryfall_printings: list[dict],
                                  gatherer_error: str, scryfall_error: str):
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        if item.get("placeholder_generation") is not generation:
            return
        errors = []
        if gatherer_error:
            errors.append(f"Gatherer : {gatherer_error}")
            self.api_logger.write(
                f"[AVERTISSEMENT] Recherche des éditions Gatherer échouée pour {item['name']} : {gatherer_error}")
        if scryfall_error:
            errors.append(f"Scryfall : {scryfall_error}")
            self.api_logger.write(
                f"[AVERTISSEMENT] Recherche des éditions Scryfall échouée pour {item['name']} : {scryfall_error}")
        item["placeholder_search_state"] = "failed" if errors else "complete"

        gatherer_printings = [card for card in gatherer_printings
                              if card.get("lang") in {"fr", "en"} and generator.has_printable_image(card)
                              and (kind != "token" or generator.gatherer_token_matches(card, item))]
        scryfall_printings = [card for card in scryfall_printings
                              if card.get("lang") in {"fr", "en"} and generator.has_printable_image(card)
                              and (kind != "token" or generator.gatherer_token_matches(card, item))]
        known_ids = {card.get("id") for card in item.get("candidates", [])}
        added_gatherer = []
        added_scryfall = []
        for provider, printings, added in (
                ("Gatherer", gatherer_printings, added_gatherer),
                ("Scryfall", scryfall_printings, added_scryfall)):
            for card in printings:
                card_id = card.get("id")
                if card_id and card_id not in known_ids:
                    added.append(card)
                    known_ids.add(card_id)
        added = added_gatherer + added_scryfall
        if added:
            selected_id = (item.get("selected") or {}).get("id")
            was_scanned = item.get("dpi_scan_started", False)
            item["candidates"] = gui_candidates(item.get("candidates", []) + added, {"fr", "en"})
            self._refresh_item_search_cache(item)
            item["candidate_dpis"] = {}
            item["candidate_dpi_errors"] = set()
            item["candidate_dpi_parts"] = {}
            item["candidate_face_counts"] = {}
            item["candidate_dpi_pending"] = []
            item["dpi_scan_started"] = False
            item["dpi_scan_token"] = None
            choice = item.get("choice_widget")
            if choice is not None:
                choice.configure(
                    values=candidate_labels(item["candidates"], item["candidate_dpis"]))
            selected_index = next((index for index, card in enumerate(item["candidates"])
                                   if card.get("id") == selected_id), -1)
            if selected_index >= 0 and choice is not None:
                choice.current(selected_index)
            self._refresh_tile_printing(item)
            self._refresh_copy_controls(item)
            self._apply_dpi_highlights(item)
            if was_scanned:
                self.root.after_idle(self._scan_variant_dpis, kind, grid_index)
        else:
            self._refresh_copy_controls(item)
        detail = (f"{len(added_gatherer)} Gatherer, {len(added_scryfall)} Scryfall; "
                  "les éditions déjà présentes sont ignorées.")
        if errors:
            detail += " Erreur(s) : " + "; ".join(errors)
        self._relayout_preview_if_ready()
        self._update_edition_activity()
        self._schedule_quality_refresh()
        self._append_log(f"[ÉDITIONS] {item['name']} : {detail}")

    def _queue_preview(self, kind: str, grid_index: int, card: dict, face_index: int = 0):
        generation = self.preview_generation
        uri = preview_uri(card, face_index)
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        if face_index in item.get("preview_thumbnail_bytes", {}):
            return
        requested = item.setdefault("preview_requested", set())
        if face_index in requested:
            return
        if not uri:
            self.events.put(("preview_error", (
                generation, kind, grid_index, face_index, uri, "URI d’aperçu indisponible."
            )))
            return
        requested.add(face_index)
        digest = hashlib.sha256(uri.encode("utf-8")).hexdigest()
        path = PREVIEW_DIR / f"{digest}.img"
        face_count = len(list(generator.image_candidates(card)))
        self.preview_jobs.put(("image", generation, kind, grid_index, face_index, uri,
                               path, face_count == 2))

    def _scan_variant_dpis(self, kind: str, grid_index: int):
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        if item.get("dpi_scan_started"):
            return
        item["dpi_scan_started"] = True
        scan_token = object()
        item["dpi_scan_token"] = scan_token
        item.setdefault("candidate_dpi_parts", {})
        item.setdefault("candidate_dpis", {})
        item.setdefault("candidate_dpi_errors", set())
        item["candidate_face_counts"] = {}
        item["candidate_dpi_pending"] = []
        for index, card in enumerate(item.get("candidates", [])):
            if index in item["candidate_dpis"]:
                continue
            if card.get("source") == "Wizards" and card.get("native_dpi"):
                # The bundled dimensions avoid downloading every original to filter by DPI.
                item["candidate_dpis"][index] = card["native_dpi"]
                continue
            faces = list(generator.image_candidates(card))
            item["candidate_face_counts"][index] = len(faces)
            parts = item["candidate_dpi_parts"].setdefault(index, {})
            if not faces:
                item["candidate_dpi_errors"].add(index)
            for face in range(len(faces)):
                if face in parts:
                    continue
                uri = preview_uri(card, face)
                if not uri:
                    item["candidate_dpi_errors"].add(index)
                    continue
                if uri in self.image_dpis:
                    value = self.image_dpis[uri]
                    if value is None:
                        item["candidate_dpi_errors"].add(index)
                    else:
                        parts[face] = value
                    continue
                item["candidate_dpi_pending"].append((index, face, uri))
            if parts and len(parts) == len(faces):
                item["candidate_dpis"][index] = min(parts.values())
        self._refresh_candidate_labels(item)
        self._queue_next_candidate_dpi(item, scan_token)

    def _item_print_quality(self, item: dict) -> tuple[float | None, bool, bool]:
        cards = selected_printings(item)
        if not cards:
            return None, True, False
        mode = item.get("face_mode", "both")
        uris = {uri for card in cards for uri in print_face_uris(card, mode)}
        known = [self.image_dpis[uri] for uri in uris if uri in self.image_dpis]
        dpi = min((score for score in known if score is not None), default=None)
        unavailable = not uris or None in uris or None in known
        pending = any(uri and uri not in self.image_dpis for uri in uris)
        return dpi, unavailable, pending

    def _quality_findings(self) -> tuple[list[tuple[dict, float | None, bool]], int]:
        findings = []
        pending = 0
        for item in (*self.card_items, *self.token_items):
            if item.get("quantity", 0) <= 0:
                continue
            dpi, unavailable, measuring = self._item_print_quality(item)
            pending += int(measuring)
            if unavailable or (dpi is not None and dpi < generator.LOW_RESOLUTION_DPI):
                findings.append((item, dpi, unavailable))
        return findings, pending

    def _format_fallbacks(self, item: dict) -> None:
        mode = item.get("face_mode", "both")
        for card in selected_printings(item):
            key = item["grid_index"], str(card.get("id")), mode
            if card.get("image_format") or key in self.format_searches:
                continue
            faces = list(generator.image_candidates(card))
            selected_faces = print_face_indexes(card, mode)
            if any((uri := preview_uri(card, face)) and uri not in self.image_dpis
                   for face in selected_faces):
                continue
            failed_faces = [
                face for face in selected_faces
                if (uri := preview_uri(card, face)) in self.image_dpis and self.image_dpis[uri] is None
            ]
            if not failed_faces:
                continue
            options = [
                tuple(fmt for fmt in generator.image_formats(faces[face])
                      if fmt != "png" and faces[face][fmt] != preview_uri(card, face))
                for face in failed_faces
            ]
            if all(options):
                self.format_searches.add(key)
                self.preview_jobs.put((
                    "format_dpi", self.preview_generation, item["kind"], item["grid_index"],
                    mode, card, failed_faces, options,
                ), priority=1)

    def _refresh_print_quality(self) -> None:
        if self.quality_job is not None:
            self.root.after_cancel(self.quality_job)
            self.quality_job = None
        findings, pending = self._quality_findings()
        for item in self.preview_active_tiles.values():
            self._refresh_dpi_capsule(item)
        low = sum(dpi is not None and dpi < generator.LOW_RESOLUTION_DPI for _, dpi, _ in findings)
        unavailable = sum(failed for _, _, failed in findings)
        parts = []
        if low:
            parts.append(f"{low} visuel(s) sous 200 DPI")
        if unavailable:
            parts.append(f"{unavailable} visuel(s) indisponible(s)")
        if pending:
            parts.append(f"{pending} mesure(s) en cours")
        status = " · ".join(parts) or "Résolution des visuels sélectionnés vérifiée."
        if self.quality_status.get() != status:
            self.quality_status.set(status)
        if bool(findings) != bool(self.quality_details.winfo_manager()):
            if findings:
                self.quality_details.grid()
            else:
                self.quality_details.grid_remove()
        self._render_quality_details(findings)
        if self.preview_review_all:
            review_items = {id(item) for item, _, _ in findings}
            if not findings and not pending:
                # Every visual to check is fixed: drop the filter, back to the PDF.
                self._continue_to_pdf()
            elif self.preview_review_items != review_items:
                self.preview_review_items = review_items
                self._relayout_preview_if_ready()
        for item, dpi, failed in findings:
            if "grid_index" not in item:
                continue  # A newly streamed item will be registered by the next layout.
            if failed:
                self._format_fallbacks(item)
            if failed or (dpi is not None and dpi < generator.LOW_RESOLUTION_DPI):
                self._maybe_search_placeholder_editions(
                    item["kind"], item["grid_index"], item.get("selected"), low_resolution=True
                )
                self._schedule_variant_scan(item["kind"], item["grid_index"])
        self._update_edition_activity()
        if self.checking_preparation or self.waiting_export_checks:
            self._update_image_check_progress(pending)

    def _update_image_check_progress(self, pending: int) -> None:
        preparing = self.checking_preparation
        if pending:
            total = sum(item["quantity"] > 0 for item in (*self.card_items, *self.token_items))
            checked = total - pending
            percent = 92 + 7 * checked / total if preparing else 99 * checked / total
            message = "Vérification des visuels" if preparing else "Mesure des visuels avant export"
            self._set_progress(percent, f"{message} · {checked}/{total} contrôlés · {pending} en attente")
        elif preparing:
            self._finish_preparation()
        elif self.waiting_export_checks:
            generation = self.preview_generation
            def resume_export():
                if self.closed or not self.waiting_export_checks or self.preview_generation is not generation:
                    return
                self.waiting_export_checks = False
                self._end_progress("Visuels vérifiés. Génération du PDF…", success=True)
                self._update_export_buttons()
                self.generate()
            self.root.after_idle(resume_export)

    def _open_quality_details(self) -> None:
        if self.quality_dialog is not None:
            dialog = self.quality_dialog
            self._center_dialog(dialog, (dialog.winfo_width(), dialog.winfo_height()))
            dialog.lift()
            return
        findings, _ = self._quality_findings()
        dialog = self.quality_dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("Résolution des visuels à imprimer")
        dialog.transient(self.root)
        results = ttk.Frame(dialog, padding=6, style="App.TFrame")
        results.pack(fill="both", expand=True)
        table = ttk.Treeview(results, columns=("dpi", "suggestion"), show="tree headings", height=10)
        table.heading("#0", text="Carte ou jeton")
        table.heading("dpi", text="Sélection actuelle")
        table.heading("suggestion", text="Meilleure variante mesurée")
        table.column("#0", width=230)
        table.column("dpi", width=120)
        table.column("suggestion", width=480)
        scrollbar = ttk.Scrollbar(results, command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        table.pack(side="top", fill="both", expand=True)
        self.quality_table = table

        def show_card(_event=None) -> None:
            selection = table.selection()
            if selection:
                item = self.quality_dialog_items.get(selection[0])
                if item is not None:
                    self._show_preview_review([item], update_findings=False)

        def show_all() -> None:
            self._show_preview_review(list(self.quality_dialog_items.values()), update_findings=True)

        actions = ttk.Frame(dialog, padding=(6, 0, 6, 6), style="App.TFrame")
        actions.pack(fill="x")
        self._icon_button(actions, "card", text="Voir la carte", command=show_card).pack(side="left", padx=(0, 8))
        self.quality_all_button = self._icon_button(
            actions, "grid", text="Voir toutes les cartes concernées", command=show_all, style="Quiet.TButton",
        )
        self.quality_all_button.pack(side="left")
        self._icon_button(actions, "close", text="Fermer", command=self._close_quality_details).pack(side="right")
        self._render_quality_details(findings)
        table.bind("<Double-Button-1>", show_card)
        dialog.protocol("WM_DELETE_WINDOW", self._close_quality_details)
        self._center_dialog(dialog)
        dialog.deiconify()

    def _close_quality_details(self) -> None:
        if self.quality_dialog is not None:
            self.quality_dialog.destroy()
            self.quality_dialog = None
        self.quality_table = None
        self.quality_all_button = None
        self.quality_dialog_items.clear()
        self.quality_dialog_rows.clear()

    def _render_quality_details(self, findings: list[tuple[dict, float | None, bool]]) -> None:
        table = self.quality_table
        if table is None:
            return
        if self.quality_all_button is not None:
            self.quality_all_button.configure(state="normal" if findings else "disabled")
        previous = self.quality_dialog_rows
        current = {}
        self.quality_dialog_items = {str(id(item)): item for item, _, _ in findings}
        for key in previous.keys() - self.quality_dialog_items.keys():
            table.delete(key)
        for item, dpi, failed in findings:
            proposal = recommend_printing(item, dpi if dpi is not None and not failed else 0, self.image_dpis)
            in_progress = (item.get("dpi_scan_active")
                           or item.get("placeholder_search_state") == "running")
            message = "Mesure des variantes en cours" if in_progress else "Aucune meilleure variante mesurée"
            if proposal:
                card, measured = proposal
                message = f"{measured:.0f} DPI · {candidate_label(card)}"
                if in_progress:
                    message += " · mesure en cours"
            values = ("Indisponible" if failed else f"{dpi:.1f} DPI", message)
            key = str(id(item))
            display = current[key] = (item["name"], *values)
            if key not in previous:
                table.insert("", "end", iid=key, text=item["name"], values=values)
            elif previous[key] != display:
                table.item(key, text=item["name"], values=values)
        self.quality_dialog_rows = current


    def _schedule_candidate_labels(self, item: dict) -> None:
        if item.get("choice_widget") is None and not (
            self.copy_popup_state and self.copy_popup_state["item"] is item
        ):
            return
        key = id(item)
        if key in self.candidate_label_jobs:
            return
        generation = self.preview_generation

        def refresh() -> None:
            self.candidate_label_jobs.pop(key, None)
            if generation is self.preview_generation:
                self._refresh_candidate_labels(item)

        self.candidate_label_jobs[key] = self.root.after(80, refresh)

    def _refresh_candidate_labels(self, item: dict):
        choice = item.get("choice_widget")
        selected_id = (item.get("selected") or {}).get("id")
        labels = candidate_labels(item.get("candidates", []), item.get("candidate_dpis", {}),
                                  item.get("candidate_dpi_errors", set()))
        if choice is not None:
            choice.configure(values=labels)
        selected_index = next((index for index, card in enumerate(item.get("candidates", []))
                               if card.get("id") == selected_id), -1)
        if selected_index >= 0 and choice is not None:
            choice.current(selected_index)
        self._refresh_copy_popup_candidates(item)
        self._apply_dpi_highlights(item)

    def _queue_next_candidate_dpi(self, item: dict, scan_token):
        if item.get("dpi_scan_token") is not scan_token:
            return
        pending = item.get("candidate_dpi_pending", [])
        if not pending:
            item["dpi_scan_active"] = False
            return
        item["dpi_scan_active"] = True
        picker = self.open_variant_choice
        visible = ()
        if isinstance(picker, EditionPicker) and (
            picker is item.get("choice_widget")
            or (self.copy_popup_state and self.copy_popup_state["item"] is item)
        ):
            visible = picker.visible_indices
        elif self.copy_popup_state and self.copy_popup_state["item"] is item:
            # Measure first the printings the edition window's list shows.
            visible = self.copy_popup_state.get("gallery_visible", ())
        first = next((i for i, (index, _, _) in enumerate(pending) if index in visible), None)
        index, face, uri = pending.pop(first if first is not None else 0)
        self.preview_jobs.put(("candidate_dpi", self.preview_generation, item["kind"],
                               item["grid_index"], scan_token, index, face, uri),
                              priority=1 if first is not None else 3)

    def _apply_dpi_highlights(self, item: dict):
        state = self.copy_popup_state
        if state and state["item"] is item:
            self._refresh_copy_gallery(state)
        picker = self.open_variant_choice
        if isinstance(picker, EditionPicker) and (
            picker is item.get("choice_widget")
            or (self.copy_popup_state and self.copy_popup_state["item"] is item)
        ):
            picker.refresh_menu()

    def _preview_image_lock(self, uri: str) -> threading.Lock:
        # The same original may be requested by the preview, DPI scan and popup.
        return self.preview_image_locks[hash(uri) % len(self.preview_image_locks)]

    def _download_preview_file(self, uri: str, path: Path, session: requests.Session,
                               *, defer_requests: bool = True) -> bool:
        # All workers writing this URL share its single resumable .part file.
        with self._preview_image_lock(uri):
            if self.preview_jobs.closed:
                raise RuntimeError("File d’aperçus fermée.")
            try:
                current = path.stat()
            except FileNotFoundError:
                current = None
            if current and self.preview_image_stamps.get(uri) == (current.st_mtime_ns, current.st_size):
                return True
            error = generator.download_image(
                uri, path, session, self.api_logger, purpose="aperçu",
                pacer=self.image_requests, defer_requests=defer_requests,
            )
            if error:
                raise RuntimeError(error)
            validated = path.stat()
            self.preview_image_stamps[uri] = validated.st_mtime_ns, validated.st_size
            return current is not None

    def _preview_worker(self):
        # The first job, not the start-up, loads requests (lazily imported).
        self.preview_jobs.wait_for_work()
        if self.preview_jobs.closed:
            return
        session = requests.Session()
        session.headers.update(generator.HEADERS)
        try:
            self._process_preview_jobs(session)
        finally:
            session.close()

    def _process_preview_jobs(self, session: requests.Session) -> None:
        measured = self.preview_measured_dpis
        while (task := self.preview_jobs.take()) is not None:
            job = task.arguments
            try:
                if job[1] is not self.preview_generation and job[0] not in {
                    "copy_popup_image", "gallery_thumbnail", "copy_list_thumbnail",
                }:
                    continue
                if job[0] == "image":
                    _, generation, kind, grid_index, face_index, uri, path, has_two_faces = job
                    self._download_preview_file(uri, path, session)
                    dpi, standard_thumb, paired_thumb = render_preview_thumbnails(
                        path, has_two_faces
                    )
                    measured[uri] = dpi
                    self.events.put(("preview_ready", (
                        generation, kind, grid_index, face_index, str(path),
                        standard_thumb, paired_thumb, dpi, compact_preview_thumbnail(standard_thumb),
                    )))

                elif job[0] == "copy_popup_image":
                    (_, generation, row_index, purpose, ticket, uris, paths, bounds,
                     stacked) = job
                    if ticket.is_set():
                        continue
                    for uri, path in zip(uris, paths, strict=True):
                        self._download_preview_file(uri, path, session)
                    if not ticket.is_set():
                        if purpose == "preview" and bounds[0] * bounds[1] <= 100_000:
                            files = tuple((path, stat.st_mtime_ns, stat.st_size)
                                          for path in paths for stat in (path.stat(),))
                            thumbnail = _cached_copy_thumbnail(files, bounds, stacked)
                        else:
                            thumbnail = render_copy_popup_thumbnail(paths, bounds, stacked)
                        self.events.put(("copy_popup_preview_ready", (
                            generation, row_index, purpose, ticket, thumbnail, "",
                            image_sizes(paths))))
                elif job[0] in {"gallery_thumbnail", "copy_list_thumbnail"}:
                    _, generation, ticket, index, faces, bounds = job
                    if ticket.is_set():
                        continue
                    paths = []
                    for preview, reduced in faces:
                        path = generator.preview_image_path(PREVIEW_DIR, preview)
                        if path.is_file():
                            # Existing previews must pass the same checks as newly downloaded ones.
                            self._download_preview_file(preview, path, session)
                        else:
                            # Not previewed yet: fetch the reduced image, not the print one.
                            path = generator.preview_image_path(PREVIEW_DIR, reduced)
                            self._download_preview_file(reduced, path, session)
                        paths.append(path)
                    if not ticket.is_set():
                        if job[0] == "copy_list_thumbnail":
                            thumbnail = render_art_crop(paths[0], bounds)
                        else:
                            thumbnail = render_popup_image(tuple(paths), bounds, upscale=False)
                        self.events.put((f"{job[0]}_ready", (
                            generation, ticket, index, faces, bounds, thumbnail)))
                elif job[0] == "edition_hover_image":
                    _, _generation, ticket, uris, paths, bounds = job
                    if ticket.is_set():
                        continue
                    for uri, path in zip(uris, paths, strict=True):
                        self._download_preview_file(uri, path, session)
                    if not ticket.is_set():
                        thumbnail = render_popup_image(paths, bounds)
                        self.events.put(("edition_hover_ready", (ticket, uris, bounds, thumbnail)))
                elif job[0] == "quality_dpi":
                    _, generation, uri = job
                    dpi = self._measure_preview_image(uri, session, measured)
                    self.events.put(("quality_dpi", (generation, uri, dpi)))
                elif job[0] == "format_dpi":
                    _, generation, kind, grid_index, face_mode, card, faces, options = job
                    self._measure_format_fallbacks(generation, kind, grid_index, face_mode,
                                                   card, faces, options, session, measured)
                else:
                    _, generation, kind, grid_index, scan_token, candidate_index, face_index, uri = job
                    dpi = self._measure_preview_image(uri, session, measured)
                    self.events.put(("candidate_dpi", (kind, grid_index, scan_token,
                                                        candidate_index, face_index, dpi)))
            except generator.ImageDownloadDeferred as exc:
                retries = task.retries + int(exc.request_failed)
                if retries < generator.MAX_REQUEST_ATTEMPTS:
                    self.preview_jobs.defer(task, exc.retry_at, retries)
                else:
                    self._report_preview_job_error(job, str(exc))
            except Exception as exc:
                if self.preview_jobs.closed:
                    return
                self._report_preview_job_error(job, str(exc))

    def _report_preview_job_error(self, job: tuple[object, ...], error: str) -> None:
        if job[0] == "image":
            self.events.put(("preview_error", (*job[1:6], error)))
        elif job[0] == "copy_popup_image":
            self.events.put(("copy_popup_preview_ready", (*job[1:5], None, error)))
        elif job[0] == "edition_hover_image":
            self.events.put(("edition_hover_ready", (job[2], job[3], job[5], None, error)))
        elif job[0] in {"gallery_thumbnail", "copy_list_thumbnail"}:
            self.events.put((f"{job[0]}_ready", (*job[1:6], None, error)))
        elif job[0] == "quality_dpi":
            self.events.put(("quality_dpi", (job[1], job[2], None)))
        elif job[0] == "format_dpi":
            self.events.put(("log", f"[QUALITÉ] Format de secours indisponible : {error}"))
        else:
            self.events.put(("candidate_dpi_error", (*job[2:7], error)))

    def _measure_preview_image(self, uri: str, session: requests.Session,
                               measured: dict[str, float]) -> float:
        if uri not in measured:
            path = generator.preview_image_path(PREVIEW_DIR, uri)
            self._download_preview_file(uri, path, session)
            measured[uri] = generator.image_dpi(path)
        return measured[uri]

    def _measure_format_fallbacks(self, generation: object, kind: str, grid_index: int,
                                  face_mode: str, card: dict, faces: list[int],
                                  options: list[tuple[str, ...]], session: requests.Session,
                                  measured: dict[str, float]) -> None:
        unavailable = set()
        for formats in product(*options):
            if generation is not self.preview_generation:
                return
            overrides = dict(zip(map(str, faces), formats, strict=True))
            variant = "-".join(f"{face}{fmt}" for face, fmt in overrides.items())
            alternative = dict(card, id=f"{card['id']}#{variant}",
                               image_format=formats[0] if len(set(formats)) == 1 else "mixed",
                               image_formats_by_face=overrides)
            uris = print_face_uris(alternative, face_mode)
            if None in uris or unavailable.intersection(uris):
                continue
            scores = {}
            for uri in uris:
                try:
                    scores[uri] = self._measure_preview_image(uri, session, measured)
                except generator.ImageDownloadDeferred:
                    raise
                except (OSError, RuntimeError):
                    unavailable.add(uri)
                    break
            else:
                self.events.put(("format_ready", (
                    generation, kind, grid_index, alternative, scores, face_mode
                )))
                return

    def _offer_format_fallback(self, kind: str, grid_index: int,
                               fallback: dict, scores: dict[str, float], face_mode: str) -> None:
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        if any(card.get("id") == fallback["id"] for card in item["candidates"]):
            return
        base_id = fallback["id"].rsplit("#", 1)[0]
        if not any(str(card.get("id")) == base_id for card in item["candidates"]):
            return
        index = len(item["candidates"])
        item["candidates"].append(fallback)
        # The edition menu lists a full-print DPI. The preflight can score one face separately.
        if face_mode == "both" or len(list(generator.image_candidates(fallback))) == 1:
            item.setdefault("candidate_dpis", {})[index] = min(scores.values())
        self.image_dpis.update(scores)
        self._refresh_candidate_labels(item)
        self._schedule_quality_refresh()
        self._append_log(f"[QUALITÉ] {item['name']} : {candidate_label(fallback)} "
                         f"disponible à {min(scores.values()):.1f} DPI. Sélection inchangée.")

    def _show_preview(
        self, kind: str, grid_index: int, face_index: int, path: str,
        standard_thumb: bytes | None = None, paired_thumb: bytes | None = None,
        dpi: float | None = None, compact_thumb: Image.Image | None = None,
    ):
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        current = item.get("selected")
        if not current:
            return
        expected = generator.preview_image_path(PREVIEW_DIR, preview_uri(current, face_index) or "")
        if Path(path) != expected:
            return
        item.setdefault("preview_faces_ready", set()).add(face_index)
        item.setdefault("preview_face_paths", {})[face_index] = path
        thumbnails = item.setdefault("preview_thumbnail_bytes", {})
        if standard_thumb is not None:
            thumbnails[face_index] = (standard_thumb, paired_thumb)
        if compact_thumb is not None:
            item.setdefault("preview_compact_thumbnails", {})[face_index] = compact_thumb
        face_dpi = dpi if dpi is not None else item.get("preview_face_dpi", {}).get(face_index)
        if face_dpi is not None:
            if uri := preview_uri(current, face_index):
                self._record_image_dpi(uri, face_dpi)
            item.setdefault("preview_face_dpi", {})[face_index] = face_dpi
        item.setdefault("preview_requested", set()).discard(face_index)
        selected_index = next(
            (index for index, card in enumerate(item.get("candidates", []))
             if card.get("id") == current.get("id")),
            -1,
        )
        if selected_index >= 0 and face_dpi is not None:
            parts = item.setdefault("candidate_dpi_parts", {}).setdefault(selected_index, {})
            parts[face_index] = face_dpi
            if len(parts) >= len(list(generator.image_candidates(current))):
                score = min(parts.values())
                item.setdefault("candidate_dpis", {})[selected_index] = score
                item.setdefault("candidate_dpi_errors", set()).discard(selected_index)
                self._refresh_candidate_labels(item)
        face_count = len(list(generator.image_candidates(current)))
        self._paint_preview_face(item, face_index)
        if len(item.get("preview_faces_ready", set())) >= face_count:
            face_dpis = item.get("preview_face_dpi", {}).values()
            dpi = min(face_dpis) if face_dpis else None
            if dpi is not None and dpi < generator.LOW_RESOLUTION_DPI:
                provider = printing_provider(current)
                item["resolution_message"] = (
                    f"Résolution {provider} : {dpi:.0f} dpi · recherche de toutes les impressions FR/EN"
                )
                item["show_scryfall_link"] = True
                self._refresh_tile_resolution(item)
                item["virtual_height"] = max(
                    int(item.get("virtual_height", 0)), self._estimated_tile_height(item)
                )
                if not item.get("low_res_followup_started"):
                    item["low_res_followup_started"] = True
                    self._append_log(f"[QUALITÉ] {item['name']} : {dpi:.1f} DPI depuis {provider}.")
            self._refresh_dpi_capsule(item)

    def _paint_preview_face(self, item: dict, face_index: int) -> None:
        """Attach an existing thumbnail to a visible face without reprocessing its DPI."""
        key = (item["kind"], item["grid_index"])
        widgets = self.preview_widgets.get(key, ((), None))[0]
        if face_index >= len(widgets) or not item.get("preview_thumbnail_bytes", {}).get(face_index):
            return
        widget = widgets[face_index]
        if not widget.winfo_manager():
            return
        layout = self.preview_layout.get()
        if layout == "list":
            source = item.get("preview_compact_thumbnails", {}).get(face_index)
        else:
            standard, paired = item["preview_thumbnail_bytes"][face_index]
            if paired is not None and item.get("face_mode", "both") == "both":
                source, layout = paired, "paired"
            else:
                source = standard
        if source is None:
            return
        face_key = (*key, face_index)
        cache_key = (*face_key, layout)
        cached = self.preview_photos.get(cache_key)
        try:
            if cached is not None and cached[0] is source:
                photo = cached[1]
            else:
                photo = (ImageTk.PhotoImage(source, master=self.root) if layout == "list"
                         else ImageTk.PhotoImage(data=source, master=self.root))
                self.preview_photos[cache_key] = source, photo
            self.preview_photos.move_to_end(cache_key)
            if len(self.preview_photos) > PREVIEW_PHOTO_CACHE_SIZE:
                self.preview_photos.popitem(last=False)
            self.photo_refs[face_key] = photo
            widget.configure(image=photo, text="")
        except Exception as exc:
            item.setdefault("preview_errors", {})[face_index] = str(exc)
            widget.configure(image="", text=f"Aperçu illisible : {exc}")

    def _check_scryfall_preview(self, generation: object, kind: str, grid_index: int,
                                card_id: str, oracle_id: str | None, search_name: str,
                                allowed_languages: set[str]):
        session = requests.Session()
        session.headers.update(generator.HEADERS)
        try:
            printings = []
            for language in sorted(allowed_languages):
                printings.extend(generator.scryfall_printings_for_name(
                    search_name, language, CACHE_DIR, session, self.api_logger,
                    oracle_id=oracle_id, tokens_only=kind == "token"))
            self.events.put(("scryfall_printings_ready", (
                generation, kind, grid_index, card_id, printings, allowed_languages
            )))
        except Exception as exc:
            self.events.put(("scryfall_preview_error", (
                generation, kind, grid_index, card_id, str(exc)
            )))

    def _add_scryfall_printings(self, kind: str, grid_index: int, card_id: str,
                                printings: list[dict], allowed_languages: set[str]):
        try:
            item = self._item_for(kind, grid_index)
        except StopIteration:
            return
        if not item.get("selected") or item["selected"].get("id") != card_id:
            return
        known_ids = {card.get("id") for card in item["candidates"]}
        added = []
        for card in printings:
            if (card.get("lang") in allowed_languages and card.get("id") not in known_ids
                    and generator.has_printable_image(card)
                    and (kind != "token" or generator.gatherer_token_matches(card, item))):
                added.append(card)
                known_ids.add(card.get("id"))
        if added:
            selected_id = item["selected"].get("id")
            was_scanned = item.get("dpi_scan_started", False)
            item["candidates"] = gui_candidates(item["candidates"] + added, allowed_languages)
            self._refresh_item_search_cache(item)
            item["candidate_dpis"] = {}
            item["candidate_dpi_errors"] = set()
            choice = item.get("choice_widget")
            if choice is not None:
                choice.configure(values=candidate_labels(item["candidates"], item["candidate_dpis"]))
            selected_index = next((i for i, card in enumerate(item["candidates"])
                                   if card.get("id") == selected_id), -1)
            if selected_index >= 0 and choice is not None:
                choice.current(selected_index)
            self._refresh_tile_printing(item)
            self._refresh_copy_controls(item)
            item["candidate_dpi_parts"] = {}
            item["candidate_face_counts"] = {}
            item["candidate_dpi_pending"] = []
            item["dpi_scan_started"] = False
            item["dpi_scan_token"] = None
            self._apply_dpi_highlights(item)
            counts = {lang.upper(): sum(card.get("lang") == lang for card in added)
                      for lang in sorted(allowed_languages)}
            summary = ", ".join(f"{lang} {count}" for lang, count in counts.items())
            provider = "Scryfall"
            item["resolution_message"] = (
                f"{provider} : {len(added)} impression(s) ajoutée(s) ({summary}) · "
                "Gatherer conservé dans la liste"
            )
            self._refresh_tile_resolution(item)
            self._append_log(f"[Scryfall] {len(added)} impression(s) FR/EN ajoutée(s) pour {item['name']} ({summary}).")
            if was_scanned:
                self.root.after_idle(self._scan_variant_dpis, kind, grid_index)
            self._relayout_preview_if_ready()
        else:
            self._append_log(f"[Scryfall] Aucune impression supplémentaire avec image pour {item['name']} dans les langues sélectionnées.")

    def _search_scryfall(self, kind: str, grid_index: int):
        item = self._item_for(kind, grid_index)
        card = item.get("selected") or {}
        name = card.get("oracleName") or item.get("name", "")
        query = urlencode({"q": f'!"{name}"', "unique": "prints"})
        url = f"https://scryfall.com/search?{query}"
        try:
            opened = webbrowser.open(url, new=2)
            if opened:
                self._append_log(f"[Scryfall] Recherche ouverte pour {name}.")
            else:
                self._append_log(f"[Scryfall] Impossible d’ouvrir la recherche pour {name}.")
        except Exception as exc:
            self._append_log(f"[Scryfall] Erreur d’ouverture de la recherche pour {name} : {exc}")

    def _clear_preview(self):
        self._cancel_preview_wheel()
        self._hide_list_zoom()
        if isinstance(self.open_variant_choice, EditionPicker):
            self.open_variant_choice.dismiss()
        self.checking_preparation = False
        self.waiting_export_checks = False
        self.prepared_catalog = None
        self.preview_generation = object()
        self.preview_jobs.discard_pending()
        self.preparation_loading = False
        if self.preparation_layout_job is not None:
            self.root.after_cancel(self.preparation_layout_job)
            self.preparation_layout_job = None
        self.preview_item_indexes.clear()
        self.quality_enabled = False
        self.image_dpis.clear()
        self.quality_pending.clear()
        self.format_searches.clear()
        for job in self.candidate_label_jobs.values():
            self.root.after_cancel(job)
        self.candidate_label_jobs.clear()
        if self.quality_job is not None:
            self.root.after_cancel(self.quality_job)
            self.quality_job = None
        self._close_quality_details()
        self.quality_status.set("Prépare un deck pour contrôler la résolution.")
        self.edition_activity.set("")
        self.quality_details.grid_remove()
        self.active_preview_types.clear()
        self.preview_review_filters = None
        self.preview_review_items = None
        self.preview_review_all = False
        self._sync_preview_type_tags([])
        self._populate_extensions(self.extension_picker, ())
        self.preview_search_text.set("")
        if self.preview_search_job is not None:
            self.root.after_cancel(self.preview_search_job)
            self.preview_search_job = None
        if self.preview_sync_job is not None:
            self.root.after_cancel(self.preview_sync_job)
            self.preview_sync_job = None
        if self.preview_fit_job is not None:
            self.root.after_cancel(self.preview_fit_job)
            self.preview_fit_job = None
        self.preview_search_result.set("Aucun visuel chargé")
        if self.copy_popup_state:
            self._close_copy_popup(False)
        tiles = set(self.preview_tile_pool) | {
            item["tile"] for item in self.preview_active_tiles.values()
            if item.get("tile") is not None
        }
        for tile in tiles:
            window_id = self.preview_tile_windows.pop(tile, None)
            if window_id is not None:
                self.preview_canvas.delete(window_id)
            self.preview_tile_states.pop(tile, None)
            if tile.winfo_exists():
                tile.destroy()
        self.preview_canvas.delete("preview-section")
        self.preview_tile_pool.clear()
        self.preview_active_tiles.clear()
        self.preview_section_headers.clear()
        self.preview_layout_sections.clear()
        self.preview_positioned.clear()
        self.preview_tops.clear()
        self.preview_bottoms.clear()
        self.preview_content_height = 1
        self.preview_sticky_frame.place_forget()
        self.preview_widgets.clear()
        self.photo_refs.clear()
        self.preview_photos.clear()
        self.card_items.clear()
        self.token_items.clear()

    def _update_pdf_name(self):
        names = [row["input_name"] for row in self.rows
                 if row.get("board", "").lower() in {"commander", "commanders"}]
        slug = "-".join(
            re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", name.casefold()))
            for name in names
        ).strip("-")
        default = f"Deck-{slug[:160]}.pdf" if slug else "deck-a4.pdf"
        if self.pdf_name.get() == self.auto_pdf_name or not self.pdf_name.get().strip():
            self.pdf_name.set(default)
        self.auto_pdf_name = default

    def generate(self):
        if self.waiting_export_checks:
            return
        if self._cache_is_clearing():
            return
        if (not self.prepared or self.adding_cards or not self._has_printable_items()
                or self.progress_phase == "PDF"
                or (self.process and self.process.poll() is None)):
            return
        for item in (*self.card_items, *self.token_items):
            self._commit_preview_quantity(item)
        if not self._has_printable_items():
            return
        active_tokens = [item for item in self.token_items if item["quantity"] > 0]
        out_text = self.output_dir.get().strip()
        if not out_text:
            messagebox.showerror("Dossier manquant", "Choisis un dossier de sortie.", parent=self.root)
            return
        if self.quality_enabled:
            self._refresh_print_quality()
            findings, pending = self._quality_findings()
            if pending:
                if not self.checking_preparation and not self.waiting_export_checks:
                    # Stopping the checks dropped their jobs: measure what is left.
                    for item in (*self.card_items, *self.token_items):
                        if item["quantity"] > 0:
                            self._queue_item_quality(item)
                    self.waiting_export_checks = True
                    self._update_export_buttons()
                    self._start_progress("Mesure des visuels avant export…")
                    self._update_image_check_progress(pending)
                return
            if findings and not messagebox.askyesno(
                "Qualité des visuels", self.quality_status.get() +
                ". Consulte « Voir les visuels à vérifier » pour comparer les éditions.\n\n"
                "Générer avec les éditions actuellement sélectionnées ?", parent=self.root,
            ):
                return
        out = Path(out_text).expanduser().resolve()
        pdf_path = out / safe_pdf_name(self.pdf_name.get(), self.auto_pdf_name)
        prepared_path = CACHE_DIR / "gui_prepared_deck.json"
        printable = printable_card_entries(self.rows, self.card_items)
        active_rows = [row for row, _ in printable]
        active_cards = [item for _, item in printable]
        prepared_tokens = [
            dict(
                name=item.get("search_name") or item["name"], quantity=item["quantity"],
                oracle_id=item.get("oracle_id"), scryfall_id=item.get("scryfall_id"),
                id=item.get("id"), source=item.get("source"), printing=item.get("printing"),
            )
            for item in active_tokens
        ]

        selections = {
            "cards": {str(i): item["selected"]["id"] for i, item in enumerate(active_cards) if item.get("selected")},
            "tokens": {(item.get("oracle_id") or item["selected"].get("oracle_id")): item["selected"]["id"]
                       for item in active_tokens if item.get("selected") and (item.get("oracle_id") or item["selected"].get("oracle_id"))},
            "card_copies": {
                str(i): copy_printing_ids(
                    item.get("copy_printing_ids", []),
                    (item.get("selected") or {}).get("id"),
                    int(item.get("quantity", 1)),
                )
                for i, item in enumerate(active_cards)
                if item.get("selected")
            },
            "token_copies": {
                generator.token_selection_key(item): copy_printing_ids(
                    item.get("copy_printing_ids", []),
                    (item.get("selected") or {}).get("id"),
                    int(item.get("quantity", 1)),
                )
                for item in active_tokens
                if item.get("selected") and generator.token_selection_key(item)
            },
            "token_quantities": {
                generator.token_selection_key(item): int(item.get("quantity", 1))
                for item in active_tokens if generator.token_selection_key(item)
            },
            "faces": {
                str(i): item.get("face_mode", "both")
                for i, item in enumerate(active_cards)
                if item.get("selected")
                and len(list(generator.image_candidates(item["selected"]))) == 2
            },
            "token_faces": {(item.get("oracle_id") or item["selected"].get("oracle_id")): item.get("face_mode", "both")
                            for item in active_tokens if item.get("selected")
                            and len(list(generator.image_candidates(item["selected"]))) == 2
                            and (item.get("oracle_id") or item["selected"].get("oracle_id"))},
        }
        # Preserve the actual Gatherer or Scryfall prints chosen in the GUI,
        # including variants only found by the expanded language search.
        selected_ids = {
            card_id for key in ("card_copies", "token_copies")
            for copies in selections[key].values() for card_id in copies
        }
        selections["printings"] = {
            card["id"]: card
            for item in (*active_cards, *active_tokens)
            for card in item.get("candidates", [])
            if card.get("id") in selected_ids
        }
        selection_path = CACHE_DIR / "gui_selections.json"
        inputs = (
            (prepared_path, json.dumps({"rows": active_rows, "tokens": prepared_tokens},
                                       ensure_ascii=False, indent=2)),
            (selection_path, json.dumps(selections, ensure_ascii=False, indent=2)),
        )
        executable = Path(sys.executable)
        if sys.platform == "win32" and executable.name.casefold() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        # The standalone executable runs the generator itself, in a child process.
        generator_entry = GENERATE_FLAG if FROZEN else str(BASE_DIR / "prototype.py")
        command = [str(executable), generator_entry,
                   "--out", str(WORK_DIR if "cache" in FOLDER_CHOICES else CACHE_DIR.parent), "--cache-dir", str(CACHE_DIR),
                   "--pdf-path", str(pdf_path),
                   "--prepared-deck", str(prepared_path), "--selections", str(selection_path),
                   "--languages", ",".join(sorted(self.prepared_languages))]
        if "images" in FOLDER_CHOICES:
            command.extend(["--images-dir", str(IMAGES_DIR)])
        for key, path in CACHE_OVERRIDES.items():
            command.extend([f"--{key}-dir", str(path)])
        if self.pdf_duplex.get():
            command.append("--duplex")
            if self.custom_back_uri.get():
                try:
                    back = deck_session._local_path(self.custom_back_uri.get())
                    dpi = generator.image_dpi(back)
                except (OSError, ValueError) as exc:
                    messagebox.showerror("Dos indisponible", str(exc), parent=self.root)
                    return
                if dpi < 200 and not messagebox.askyesno(
                    "Qualité du dos", f"Le dos personnalisé est à {dpi:.0f} DPI. Continuer ?",
                    parent=self.root,
                ):
                    return
                command.extend(("--custom-card-back", str(back)))
        if active_tokens or self.prepared_include_tokens:
            command.append("--include-tokens")
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        self.last_pdf = None
        self.open_pdf_button.configure(state="disabled")
        self.open_folder_button.configure(state="disabled")
        self.generate_button.configure(state="disabled")
        self.prepare_button.configure(state="disabled")
        self.add_cards_button.configure(state="disabled")
        self.export_cancel = threading.Event()
        self._start_progress("Export · Enregistrement des sélections…", phase="PDF")
        self.notebook.select(self.pdf_tab)
        self._append_log("Les impressions choisies pendant la préparation seront utilisées pour le PDF.")
        self._append_log("Le PDF sera créé uniquement si toutes les images demandées sont disponibles.")
        # The selected originals already passed preflight. Give the PDF worker
        # the disk and CPU while its input is packaged and compressed.
        self.preview_jobs.pause()
        self.export_pdf_path = pdf_path
        self.worker = threading.Thread(
            target=self._run_process, args=(command, env, inputs),
            kwargs={"output_pdf": pdf_path}, daemon=True,
        )
        self.worker.start()

    def _run_process(self, command: list[str], env: dict[str, str],
                     inputs: tuple[tuple[Path, str], ...] = (), output_pdf: Path | None = None):
        cancel = self.export_cancel
        try:
            for path, contents in inputs:
                if cancel is not None and cancel.is_set():
                    self.events.put(("done", (0, None)))
                    return
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(contents, encoding="utf-8")
            self.events.put(("log", "[EXPORT] Démarrage du générateur…"))
            self.process = subprocess.Popen(
                command, cwd=BASE_DIR, env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if cancel is not None and cancel.is_set() and self.process.poll() is None:
                terminate_process_tree(self.process)
            assert self.process.stdout is not None
            reported_pdf = None
            for line in self.process.stdout:
                message = line.rstrip()
                pdf_path = pdf_path_from_log(message)
                if pdf_path is not None:
                    reported_pdf = pdf_path
                else:
                    self.events.put(("log", message))
            code = self.process.wait()
            if output_pdf is not None and cancel is not None and cancel.is_set():
                remove_partial_pdfs(output_pdf)
            self.events.put(("done", (code, reported_pdf)))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def _update_export_progress(self, line: str) -> None:
        if line.startswith(("[EXPORT] ", "[PDF] ")):
            self.status.set("Export · " + line.split("] ", 1)[1])
            return
        match = re.fullmatch(r"\[(RECHERCHE|CARTE|TOKEN|POST) (\d+)/(\d+)\]\s*(.*)", line)
        if not match:
            return
        phase, step, length, detail = match.groups()
        current, total = int(step), int(length)
        start, end, label = {
            "RECHERCHE": (3, 15, "Recherche Gatherer"),
            "CARTE": (15, 65, "Images des cartes"),
            "TOKEN": (65, 82, "Images des jetons"),
            "POST": (82, 99, ""),
        }[phase]
        # Cards and tokens are announced before the image operation. Reports
        # and pages are announced after that work is complete.
        done = max(0, current - (phase in {"CARTE", "TOKEN"}))
        percent = start + (end - start) * done / max(total, 1)
        message = f"{label} {current}/{total} · {detail}" if label else detail
        self._set_progress(percent, f"Export · {message}")

    def _poll_events(self):
        # Manual polls must not start a second timer alongside the scheduled one.
        if self.poll_job is not None:
            self.root.after_cancel(self.poll_job)
            self.poll_job = None
        processed = 0
        pending_logs = []
        deadline = time.perf_counter() + UI_EVENT_BUDGET_MS / 1000
        try:
            while processed == 0 or time.perf_counter() < deadline:
                kind, value = self.events.get_nowait()
                processed += 1
                if kind == "preparation_event":
                    cancel, (kind, value) = value
                    if cancel is not self.preparation_cancel:
                        continue
                if pending_logs and kind != "log":
                    self._append_log("\n".join(pending_logs))
                    pending_logs.clear()
                if kind == "saved_decks_loaded":
                    self._saved_decks_loaded(*value)
                elif kind == "saved_deck_image":
                    self._saved_deck_image(*value)
                elif kind == "saved_decks_progress":
                    self._update_saved_decks_progress(*value)
                elif kind == "saved_decks_finished":
                    self._finish_saved_decks_load(*value)
                elif kind == "prepared":
                    self._install_preparation(value)
                elif kind == "cards_added":
                    self._install_added_cards(value)
                elif kind == "add_cards_error":
                    self.pending_preparation = None
                    self.adding_cards = False
                    self.preparation_cancel = None
                    self.stop_preparation_button.grid_remove()
                    self.prepare_button.configure(state="normal")
                    self._update_export_buttons()
                    self._end_progress("L’ajout de cartes a échoué.", success=False)
                    messagebox.showerror("Erreur d’ajout de cartes", value, parent=self.root)
                elif kind == "prepared_item":
                    self._append_prepared_item(value)
                elif kind == "prepare_progress":
                    self._set_progress(*value)
                elif kind == "prepare_error":
                    self.pending_preparation = None
                    self.resume_items = None
                    self.preparation_cancel = None
                    self.stop_preparation_button.grid_remove()
                    self._clear_preview()
                    self._end_progress("La préparation a échoué.", success=False)
                    self.prepare_button.configure(state="normal")
                    self._set_settings_expanded(True)
                    self.preview_summary.configure(text="Aucun deck préparé.")
                    messagebox.showerror("Erreur de préparation", value, parent=self.root)
                elif kind == "preview_ready":
                    generation, *preview = value
                    if generation is self.preview_generation:
                        self._show_preview(*preview)
                elif kind == "copy_popup_preview_ready":
                    self._show_copy_popup_preview(*value)
                elif kind == "edition_hover_ready":
                    self._edition_hover_ready(*value)
                elif kind == "gallery_thumbnail_ready":
                    self._gallery_thumbnail_ready(*value)
                elif kind == "copy_list_thumbnail_ready":
                    self._copy_list_thumbnail_ready(*value)
                elif kind == "scryfall_printings_ready":
                    generation, *printings = value
                    if generation is self.preview_generation:
                        self._add_scryfall_printings(*printings)
                elif kind == "placeholder_editions_ready":
                    self._add_placeholder_editions(*value)
                elif kind == "scryfall_preview_error":
                    generation, kind_name, grid_index, card_id, error = value
                    if generation is not self.preview_generation:
                        continue
                    try:
                        item = self._item_for(kind_name, grid_index)
                        if item.get("selected", {}).get("id") == card_id:
                            self._append_log(f"[Scryfall] Vérification ignorée pour {item['name']} : {error}")
                    except (StopIteration, AttributeError):
                        pass
                elif kind == "quality_dpi":
                    generation, uri, dpi = value
                    if generation is self.preview_generation:
                        self._record_image_dpi(uri, dpi)
                elif kind == "format_ready":
                    generation, *entry = value
                    if generation is self.preview_generation:
                        self._offer_format_fallback(*entry)
                elif kind == "candidate_dpi":
                    kind_name, grid_index, scan_token, candidate_index, face_index, dpi = value
                    try:
                        item = self._item_for(kind_name, grid_index)
                    except StopIteration:
                        continue
                    if item.get("dpi_scan_token") is not scan_token:
                        continue
                    uri = preview_uri(item["candidates"][candidate_index], face_index)
                    if uri:
                        self._record_image_dpi(uri, dpi)
                    parts = item.setdefault("candidate_dpi_parts", {}).setdefault(candidate_index, {})
                    parts[face_index] = dpi
                    if len(parts) >= item.get("candidate_face_counts", {}).get(candidate_index, 1):
                        item.setdefault("candidate_dpis", {})[candidate_index] = min(parts.values())
                    self._schedule_candidate_labels(item)
                    self._queue_next_candidate_dpi(item, scan_token)
                elif kind == "candidate_dpi_error":
                    kind_name, grid_index, scan_token, candidate_index, face_index, error = value
                    try:
                        item = self._item_for(kind_name, grid_index)
                    except StopIteration:
                        continue
                    if item.get("dpi_scan_token") is scan_token:
                        uri = preview_uri(item["candidates"][candidate_index], face_index)
                        if uri and uri not in self.image_dpis:
                            self._record_image_dpi(uri, None)
                        item.setdefault("candidate_dpi_errors", set()).add(candidate_index)
                        self._schedule_candidate_labels(item)
                        self._append_log(f"[DPI] Mesure d’une variante impossible pour {item['name']} : {error}")
                        self._queue_next_candidate_dpi(item, scan_token)
                elif kind == "preview_error":
                    generation, kind_name, grid_index, face_index, uri, error = value
                    if generation is not self.preview_generation:
                        continue
                    try:
                        item = self._item_for(kind_name, grid_index)
                    except StopIteration:
                        continue
                    if preview_uri(item.get("selected") or {}, face_index) != uri:
                        continue
                    if uri and uri not in self.image_dpis:
                        self._schedule_quality_refresh()
                    item.setdefault("preview_requested", set()).discard(face_index)
                    item.setdefault("preview_errors", {})[face_index] = error
                    compact = self.preview_layout.get() == "list"
                    if compact:
                        self._refresh_tile_resolution(item)
                    labels = self.preview_widgets.get((kind_name, grid_index), (None, None))[0]
                    if labels and face_index < len(labels):
                        labels[face_index].configure(
                            image="", text="!" if compact else "Aperçu indisponible"
                        )
                elif kind == "cache_cleared":
                    self._cache_cleared(value)
                elif kind == "cache_size":
                    self._cache_size_measured(value)
                elif kind == "log":
                    pending_logs.append(value)
                    if self.export_cancel is None or not self.export_cancel.is_set():
                        self._update_export_progress(value)
                elif kind == "done":
                    self.preview_jobs.resume()
                    self._refresh_cache_size()
                    code, reported_pdf = value
                    cancelled = self.export_cancel is not None and self.export_cancel.is_set()
                    self.export_cancel = None
                    self.stop_preparation_button.state(["!disabled"])
                    self.process = None
                    self.prepare_button.configure(state="normal")
                    self.last_pdf = (
                        reported_pdf if not cancelled and code == 0 and reported_pdf and reported_pdf.is_file() else None
                    )
                    if self.last_pdf:
                        self._append_log(f"[PDF] Fichier prêt : {self.last_pdf}")
                        self._end_progress("PDF prêt. Vérifie les avertissements avant impression.", success=True)
                        self.open_pdf_button.configure(state="normal")
                        self.open_folder_button.configure(state="normal")
                        self._notify_completion_async()
                        self._open_pdf()
                    elif cancelled:
                        self._end_progress("Génération arrêtée.", success=False)
                    else:
                        self._show_log()
                        self._end_progress(
                            "Aucun PDF produit. Consulte le journal." if code == 0 else
                            f"Échec de génération (code {code}). Consulte le journal.", success=False
                        )
                    self._update_export_buttons()
                elif kind == "error":
                    self.export_cancel = None
                    self.stop_preparation_button.state(["!disabled"])
                    self.preview_jobs.resume()
                    self.process = None
                    self.last_pdf = None
                    self.prepare_button.configure(state="normal")
                    self._show_log()
                    self._end_progress("Impossible de lancer le générateur. Consulte le journal.", success=False)
                    self._update_export_buttons()
                    self._append_log("ERREUR : " + value)
        except queue.Empty:
            pass
        finally:
            if pending_logs:
                self._append_log("\n".join(pending_logs))
            self._refresh_progress_clock()
            delay = 10 if not self.events.empty() else 100
            if not self.closed:
                self.poll_job = self.root.after(delay, self._poll_events)

    def _append_log(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        # Hidden (other tab, minimised window), « see » costs tens of ms per call:
        # the <Map> binding scrolls to the end once the journal is shown again.
        if self.log.winfo_ismapped():
            self.log.see("end")
        else:
            self.log_scroll_pending = True
        self.log.configure(state="disabled")

    def _scroll_log_when_shown(self, _event: tk.Event | None = None) -> None:
        # Without new entries, the journal keeps the position the user left.
        if self.log_scroll_pending:
            self.log_scroll_pending = False
            self.log.see("end")

    def _open_pdf(self):
        if self.last_pdf and self.last_pdf.is_file():
            try:
                if sys.platform == "win32":
                    os.startfile(str(self.last_pdf))
                else:
                    webbrowser.open(self.last_pdf.as_uri())
            except OSError as exc:
                self._append_log(f"[PDF] Ouverture impossible : {exc}")

    def _open_folder(self):
        path = self.last_pdf.parent if self.last_pdf else Path(self.output_dir.get()).expanduser().resolve()
        if path.is_dir():
            os.startfile(str(path))

    def _save_session_with_progress(self) -> None:
        """Save off the Tk thread while showing an animated closing indicator."""
        data = self._session_data()
        path = self.session_path
        if path is None:
            return
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("Enregistrement")
        dialog.resizable(False, False)
        if self.root.winfo_viewable():
            dialog.transient(self.root)
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Enregistrement du deck en cours pour la prochaine session…").pack(
            anchor="w", pady=(0, 10))
        progress = ttk.Progressbar(frame, mode="indeterminate", length=300)
        progress.pack(fill="x")
        dialog.protocol("WM_DELETE_WINDOW", lambda: None)
        completed = tk.BooleanVar(master=self.root, value=False)
        results = queue.Queue(maxsize=1)

        def save():
            try:
                deck_session.save_session(path, data)
                results.put(None)
            except Exception as exc:
                results.put(exc)

        def check():
            try:
                result = results.get_nowait()
            except queue.Empty:
                self.root.after(40, check)
                return
            completed.set(True)
            results.put(result)

        self._center_dialog(dialog)
        dialog.deiconify()
        dialog.grab_set()
        progress.start(12)
        threading.Thread(target=save, daemon=True).start()
        self.root.after(40, check)
        try:
            self.root.wait_variable(completed)
        finally:
            progress.stop()
            dialog.grab_release()
            dialog.destroy()
        result = results.get_nowait()
        if result is not None:
            raise result

    def close(self):
        if self.closed or getattr(self, "_saving_on_close", False):
            return
        self._cancel_preview_wheel()
        self._hide_list_zoom()
        running = self.process if self.process and self.process.poll() is None else None
        if running is not None and not messagebox.askyesno(
            "Génération en cours", "Arrêter la génération et fermer l’application ?",
            parent=self.root,
        ):
            return
        # While the resume prompt is open, the saved deck is still the one offered.
        if self.session_path is not None and not self.resume_dialog_buttons:
            try:
                self._saving_on_close = True
                self._save_session_with_progress()
            except Exception as exc:
                if not messagebox.askyesno(
                    "Sauvegarde impossible",
                    f"Le deck en cours n’a pas pu être sauvegardé : {exc}\n\nFermer quand même ?",
                    parent=self.root,
                ):
                    return
            finally:
                self._saving_on_close = False
        # Stop the export only once closing is certain.
        if self.export_cancel is not None:
            self.export_cancel.set()
        if running is not None:
            terminate_process_tree(running)
            # The export thread is a daemon that exits with the application:
            # clean the partial PDF here.
            try:
                running.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            if self.export_pdf_path is not None:
                remove_partial_pdfs(self.export_pdf_path)
        if self.preparation_cancel is not None:
            self.preparation_cancel.set()
        self.closed = True
        if self.poll_job is not None:
            self.root.after_cancel(self.poll_job)
            self.poll_job = None
        self._hide_action_hint()
        if self.toolbar_layout_job is not None:
            self.root.after_cancel(self.toolbar_layout_job)
            self.toolbar_layout_job = None
        self.preview_jobs.close()
        # Queued edition searches would delay the workers' exit: drop them.
        self.preview_generation = object()
        while True:
            try:
                self.edition_jobs.get_nowait()
            except queue.Empty:
                break
        for _ in range(2):
            self.edition_jobs.put(None)
        self.root.destroy()


def main():
    if sys.platform == "win32":
        windows_shell.set_process_identity()
    # Prime the small, read-only catalog before Tk starts servicing events.
    generator.token_artwork_index()
    root = tk.Tk()
    if SETTINGS_ERROR:
        messagebox.showwarning("Dossiers par défaut", f"Réglages illisibles. {SETTINGS_ERROR}", parent=root)
    DeckPrintApp(root, session_path=FOLDERS["session"] / "last-deck.json")
    root.mainloop()


if __name__ == "__main__":
    main()
