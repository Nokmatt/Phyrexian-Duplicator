"""Gatherer-backed card search, image cache, and print-ready deck PDF generator.

Gatherer has no documented public API. This module reads public Gatherer pages and
their embedded page data, then downloads images from Gatherer's own image host.
"""
from __future__ import annotations

# Python 3.15+ loads these on first use (PEP 810), which keeps them off the
# application's startup path; older versions ignore the list.
__lazy_modules__ = [
    "concurrent.futures", "requests", "reportlab", "reportlab.lib.pagesizes",
    "reportlab.lib.utils", "reportlab.pdfbase", "reportlab.pdfgen",
]

import argparse
import csv
import filecmp
import functools
import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlparse
from urllib.request import url2pathname

import requests
from PIL import Image
from reportlab import rl_config
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import _digester as _rl_digester
from reportlab.pdfbase import pdfdoc
from reportlab.pdfgen import canvas

from src.app.core.print_surfaces import shares_printed_side
from src.app.core.token_art import matching_artwork
from src.app.infra.wizards_tokens import artwork_index

BASE = "https://gatherer.wizards.com"
STATIC = "https://gatherer-static.wizards.com"
HEADERS = {"User-Agent": "MTGDeckPrint/1.0 (local deck PDF generator)", "Accept": "text/html,application/json"}
TIMEOUT = (15, 90)
REQUEST_DELAY = 0.25
GATHERER_LOOKUP_WORKERS = 5
MAX_REQUEST_ATTEMPTS = 5
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_IMAGE_RETRY_WAIT = 60
CARD_W, CARD_H = 180.0, 252.0
CARD_GAP = 0.02 * 72.0
CACHE_DAYS = 30
LOW_RESOLUTION_DPI = 200
TOKEN_BOARDS = {"token", "tokens"}
TOKEN_LAYOUTS = {"token", "double_faced_token", "emblem", "dungeon"}
SCRYFALL_API = "https://api.scryfall.com"
SCRYFALL_HEADERS = {
    "User-Agent": "MTGDeckPrint/1.0 (local deck PDF generator)",
    "Accept": "application/json;q=0.9,*/*;q=0.8",
}
SCRYFALL_REQUEST_LOCK = threading.Lock()
SCRYFALL_LAST_REQUEST = 0.0
SCRYFALL_BLOCKED_UNTIL = 0.0
SCRYFALL_MIN_INTERVAL = 0.5
SCRYFALL_IN_FLIGHT = threading.BoundedSemaphore(4)
METADATA_CACHE_LOCKS = tuple(threading.Lock() for _ in range(128))
SCRYFALL_MAX_ATTEMPTS = 5


def _reserve_scryfall_start() -> float:
    global SCRYFALL_LAST_REQUEST
    while True:
        with SCRYFALL_REQUEST_LOCK:
            now = time.monotonic()
            delay = max(SCRYFALL_LAST_REQUEST + SCRYFALL_MIN_INTERVAL,
                        SCRYFALL_BLOCKED_UNTIL) - now
            if delay <= 0:
                SCRYFALL_LAST_REQUEST = now
                return now
            if delay > MAX_IMAGE_RETRY_WAIT:
                raise requests.RequestException("Scryfall a demandé un délai de reprise prolongé.")
        time.sleep(delay)


def _scryfall_api_get(session: requests.Session, url: str, logger: ApiLogger | None = None):
    """Limit starts and in-flight HTTP separately, sharing retry deadlines."""
    global SCRYFALL_BLOCKED_UNTIL
    for attempt in range(1, SCRYFALL_MAX_ATTEMPTS + 1):
        with SCRYFALL_IN_FLIGHT:
            started = _reserve_scryfall_start()
            response = session.get(url, headers=SCRYFALL_HEADERS, timeout=TIMEOUT)
            if response.status_code not in RETRYABLE_STATUS_CODES:
                return response
            wait = image_retry_delay(response.headers.get("Retry-After"), attempt - 1)
            with SCRYFALL_REQUEST_LOCK:
                SCRYFALL_BLOCKED_UNTIL = max(SCRYFALL_BLOCKED_UNTIL, time.monotonic() + wait)
            if attempt == SCRYFALL_MAX_ATTEMPTS or wait > MAX_IMAGE_RETRY_WAIT:
                return response
        if logger:
            logger.request("Scryfall API", "GET", url, response.status_code,
                           time.monotonic() - started, len(response.content),
                           detail=f"tentative {attempt}/{SCRYFALL_MAX_ATTEMPTS}; nouvelle tentative dans {wait:g}s")
        response.close()
    raise RuntimeError("La recherche Scryfall a dépassé le nombre maximal de tentatives.")


def _metadata_lock(path: Path) -> threading.Lock:
    index = hash(os.path.normcase(str(path.absolute()))) % len(METADATA_CACHE_LOCKS)
    return METADATA_CACHE_LOCKS[index]


def _write_metadata_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".part", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(payload, ensure_ascii=False))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ApiLogger:
    """Emit readable API activity and keep a durable log for each run."""
    def __init__(self, path: Path | None = None, callback=None):
        self.path = path
        self.callback = callback
        self.lock = threading.Lock()

    def write(self, message: str):
        timestamp = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        line = f"{timestamp} {message}"
        with self.lock:
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as stream:
                    stream.write(line + "\n")
        if self.callback:
            self.callback(line)
        else:
            encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
            safe_line = line.encode(encoding, errors="replace").decode(encoding, errors="replace")
            print(safe_line, flush=True)

    def request(self, provider: str, method: str, url: str, status, elapsed: float,
                byte_count: int = 0, detail: str = ""):
        try:
            parsed = urlparse(url)
            safe_url = f"{parsed.netloc}{parsed.path}"
            if parsed.query:
                safe_url += "?" + parsed.query
        except Exception:
            safe_url = url
        result = f"{status}" if status is not None else "ERREUR"
        size = f"{byte_count:,} octets" if byte_count else "taille inconnue"
        suffix = f" · {detail}" if detail else ""
        self.write(f"[API] {provider} {method} {safe_url} -> HTTP {result} | {elapsed:.2f}s | {size}{suffix}")

    def cache(self, provider: str, kind: str, detail: str):
        self.write(f"[CACHE] {provider} {kind} · {detail}")


def norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", str(text).casefold(), flags=re.UNICODE).split())


def token_selection_key(token: dict) -> str:
    """Return the stable key shared by GUI token controls and PDF selections."""
    for field in ("oracle_id", "scryfall_id", "id", "name"):
        value = token.get(field)
        if value:
            return str(value) if field != "name" else norm(str(value))
    return ""


def split_token_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separate deck cards from the explicit token board of either input format."""
    cards, tokens = [], []
    for row in rows:
        if row.get("board") in TOKEN_BOARDS:
            name = row["input_name"]
            tokens.append({
                "name": name, "oracle_id": norm(name),
                "scryfall_id": row.get("scryfall_id", ""),
                "quantity": row["quantity"], "source": row.get("source"),
            })
        else:
            cards.append(row)
    return cards, tokens


def resolve_token_refs(refs: list[dict], lookup: Callable[[str], dict | None]) -> list[dict]:
    """Merge printings of one token while retaining different tokens with the same name."""
    unique = {}
    for ref in refs:
        key = (norm(ref["name"]), ref.get("scryfall_id") or ref.get("id") or "")
        if key not in unique:
            unique[key] = dict(ref)
        else:
            unique[key]["quantity"] = max(
                unique[key].get("quantity", 1), ref.get("quantity", 1))
    identified, by_name = {}, {}
    unresolved = []
    for ref in unique.values():
        card_id = ref.get("scryfall_id")
        printing = lookup(card_id) if card_id else None
        if printing and not is_scryfall_token_printing(printing):
            if ref.get("helper"):
                continue
            printing = None
        oracle = (printing or {}).get("oracle_id")
        if not oracle:
            unresolved.append(ref)
            continue
        name = norm(ref["name"])
        by_name.setdefault(name, set()).add(oracle)
        if oracle not in identified:
            identified[oracle] = {
                **ref, "oracle_id": oracle, "printing": printing,
            }
        else:
            current = identified[oracle]
            current["quantity"] = max(current.get("quantity", 1), ref.get("quantity", 1))
            if not current.get("id") and ref.get("id"):
                current["id"] = ref["id"]
    by_unresolved_name = {}
    for ref in unresolved:
        name = norm(ref["name"])
        matches = by_name.get(name, set())
        if len(matches) == 1:
            current = identified[next(iter(matches))]
            current["quantity"] = max(current.get("quantity", 1), ref.get("quantity", 1))
            if not current.get("id") and ref.get("id"):
                current["id"] = ref["id"]
        elif not matches and name not in by_unresolved_name:
            by_unresolved_name[name] = ref
    return [*identified.values(), *by_unresolved_name.values()]


def _unwrap_front_alias(name: str, lines: list[str], number: int,
                        sections: dict[str, str]) -> tuple[str, int]:
    """Accept 'front // back ou front' only when the repeated name agrees."""
    front, separator, back = name.partition("//")
    if not separator or not front.strip():
        return name, number

    # A copied description may wrap once on each side of "ou". Never join
    # unrelated rows on the strength of a line break or a shared prefix alone.
    expected = norm(front)
    for end in range(number, min(number + 2, len(lines)) + 1):
        if end > number:
            continuation = lines[end - 1]
            if (not continuation or continuation.startswith("#")
                    or "//" in continuation or norm(continuation) in sections
                    or re.match(r"^(?:\d+\s*x?\s+|commander\s*:)", continuation, re.I)):
                break
            if end == number + 1 and not re.search(r"\bou\b", back + " " + continuation, re.I):
                break
            back += " " + continuation
        parts = re.split(r"\s+ou\s+", back, maxsplit=1, flags=re.I)
        if len(parts) == 2 and parts[0].strip() and expected and norm(parts[1]) == expected:
            _validate_deck_entry(name, number)
            return front.strip(), end
    return name, number


def parse_list_text(text: str, *, allow_bare_names: bool = False) -> list[dict]:
    rows, section = [], "mainboard"
    section_headers = {
        "mainboard": "mainboard",
        "deck": "mainboard",
        "sideboard": "sideboard",
        "maybeboard": "maybeboard",
        "commander": "commander",
        "commanders": "commanders",
        "companion": "companion",
        "companions": "companions",
        "token": "tokens",
        "tokens": "tokens",
    }
    # Keep visible accents, but remove invisible clipboard formatting before
    # comparing names and computing the keys used by both providers.
    invisible = str.maketrans("", "", "\ufeff\u200b\u2060\u00ad")
    cleaned = unicodedata.normalize("NFC", text.translate(invisible))
    lines = [line.strip() for line in cleaned.splitlines()]
    consumed = 0
    for n, line in enumerate(lines, 1):
        if n <= consumed or not line or line.startswith("#"):
            continue

        # Support both Moxfield-style // section markers and conventional labels.
        marker = line[2:].strip() if line.startswith("//") else line
        marker_name = norm(marker[:-1].strip() if marker.endswith(":") else marker)
        if marker_name in section_headers:
            section = section_headers[marker_name]
            continue
        if line.startswith("//"):
            continue

        # Inline commander declarations have no quantity and may quote the name.
        commander_match = re.match(r"^commander\s*:\s*(.+?)\s*$", line, re.I)
        if commander_match:
            name = commander_match.group(1).strip()
            if len(name) >= 2 and name[0] == name[-1] and name[0] in {"\"", "'"}:
                name = name[1:-1].strip()
            name, consumed = _unwrap_front_alias(name, lines, n, section_headers)
            name = _strip_printing_suffix(name)
            _validate_deck_entry(name, n)
            if name:
                rows.append(
                    {"quantity": 1, "input_name": name, "line": n, "board": "commander"}
                )
            continue

        m = re.match(r"^(\d+)\s*[xX]?\s+(.+?)\s*$", line)
        if m:
            quantity, raw_name = int(m.group(1)), m.group(2)
        elif allow_bare_names:
            quantity, raw_name = 1, line
        else:
            print(f"[AVERTISSEMENT] Ligne {n} ignorée : {line}", file=sys.stderr)
            continue
        name, consumed = _unwrap_front_alias(raw_name, lines, n, section_headers)
        name = _strip_printing_suffix(name)
        _validate_deck_entry(name, n)
        rows.append({"quantity": quantity, "input_name": name, "line": n, "board": section})
    return rows



def _validate_deck_entry(name: str, line: int) -> None:
    # Preserve names beginning with a number, such as « 1996 World Champion ».
    if re.search(r"\S\s+(?:[;,]\s*)?\d+\s*[xX]?\s+[A-ZÀ-ÖØ-Þ]", name):
        raise ValueError(f"Ligne {line} : plusieurs cartes semblent présentes sur la même ligne. "
                         "Place chaque carte sur une ligne séparée.")


def _detail_cache_key(resource_id: str) -> str:
    """Cache name of a card page; a remote identifier never becomes a path."""
    if re.fullmatch(r"[A-Za-z0-9-]{1,64}", resource_id):
        return "detail-" + resource_id
    return "detail-" + hashlib.sha256(resource_id.encode("utf-8")).hexdigest()


def _strip_printing_suffix(name: str) -> str:
    """Remove printing, finish and category suffixes from common deck exports."""
    name = re.sub(r"(?:\s+\^[^^\r\n]+\^)+\s*$", "", name)
    name = re.sub(r"\s+\[[^\]\r\n]*\]\s*$", "", name)
    name = re.sub(r"\s+(?:\*[A-Za-z]+\*|\+FOIL|[FE])\s*$", "", name, flags=re.I)
    return re.sub(
        r"\s+\([A-Za-z0-9]+\)(?:\s+\S+)?\s*$", "", name
    ).strip()



def printable_rows(rows: list[dict]) -> list[dict]:
    """« 0 Island » keeps a line in the list but prints nothing."""
    return [row for row in rows if int(row.get("quantity", 1)) > 0]


def parse_list(path: Path) -> list[dict]:
    return parse_list_text(path.read_text(encoding="utf-8-sig"))


def parse_moxfield(url: str, session: requests.Session, logger: ApiLogger | None = None) -> list[dict]:
    parsed = urlparse(url)
    if parsed.hostname not in {"moxfield.com", "www.moxfield.com"}:
        raise ValueError("L'URL doit être une URL de deck Moxfield publique.")
    match = re.search(r"/decks/([^/?#]+)", parsed.path)
    if not match:
        raise ValueError("Impossible de lire l'identifiant du deck dans l'URL Moxfield.")
    api_url = f"https://api2.moxfield.com/v3/decks/all/{match.group(1)}"
    started = time.monotonic()
    try:
        response = session.get(api_url, headers={"x-moxfield-version": "2026.03.10.1"}, timeout=TIMEOUT)
        response.raise_for_status()
        if logger:
            logger.request("Moxfield", "GET", api_url, response.status_code,
                           time.monotonic() - started, len(response.content))
    except requests.RequestException as exc:
        if logger:
            logger.request("Moxfield", "GET", api_url, getattr(getattr(exc, "response", None), "status_code", None),
                           time.monotonic() - started, detail=str(exc))
        raise
    rows, skipped = [], []
    payload = response.json()
    boards = payload.get("boards") or {}
    allowed = {"mainboard", "commander", "commanders"} | TOKEN_BOARDS
    for board, detail in boards.items():
        cards = (detail or {}).get("cards") or {}
        entries = list(cards.values()) if isinstance(cards, dict) else list(cards)
        key = norm(str(board))
        if key not in allowed:
            if entries:
                skipped.append(f"{board} ({len(entries)} entrées)")
            continue
        for entry in entries:
            entry = entry if isinstance(entry, dict) else {}
            card = entry.get("card", entry)
            if not isinstance(card, dict):
                continue
            if key in TOKEN_BOARDS and card.get("layout") and not is_scryfall_token_printing(card):
                continue
            name = card.get("name") or card.get("displayName")
            if name:
                rows.append({"quantity": int(entry.get("quantity") or card.get("quantity") or 1),
                             "input_name": name, "line": 0, "board": key})
                if key in TOKEN_BOARDS and card.get("scryfall_id"):
                    rows[-1].update(scryfall_id=card["scryfall_id"], source="Moxfield")
    known_prints = {row.get("scryfall_id") for row in rows if row["board"] in TOKEN_BOARDS}
    # Current Moxfield responses put generated tokens beside "boards".
    # This list may also contain ordinary combo pieces and conjured cards.
    mapping = payload.get("tokenMappings") or {}
    for card in (*(payload.get("tokens") or []), *mapping.values()):
        if not isinstance(card, dict) or not is_scryfall_token_printing(card):
            continue
        name, printing = card.get("name"), card.get("scryfall_id")
        if name and printing and printing not in known_prints:
            rows.append({"quantity": 1, "input_name": name, "line": 0, "board": "tokens",
                         "scryfall_id": printing, "source": "Moxfield"})
            known_prints.add(printing)
    if skipped:
        print("[MOXFIELD] Sections hors deck ignorées : " + ", ".join(skipped), flush=True)
    print(f"[MOXFIELD] Importé : {sum(r['quantity'] for r in rows if r['board']=='mainboard')} cartes mainboard, "
          f"{sum(r['quantity'] for r in rows if r['board'] in {'commander','commanders'})} commandant(s), "
          f"{sum(r['quantity'] for r in rows if r['board'] in {'token','tokens'})} token(s) Moxfield.", flush=True)
    if not rows:
        raise ValueError("Aucune carte lisible dans la réponse Moxfield; exporte le deck en texte et réessaie.")
    return rows


def parse_deck_url(url: str, session: requests.Session, logger: ApiLogger | None = None) -> list[dict]:
    from src.app.infra import deck_sources

    provider, endpoint = deck_sources.deck_endpoint(url)
    if provider == "Moxfield":
        return parse_moxfield(endpoint, session, logger)
    started = time.monotonic()
    response = session.get(endpoint, timeout=TIMEOUT)
    if logger:
        logger.request(provider, "GET", endpoint, response.status_code,
                       time.monotonic() - started, len(response.content))
    response.raise_for_status()
    if provider == "Archidekt":
        rows = deck_sources.archidekt_rows(response.json())
    elif endpoint.endswith(".json"):
        rows = deck_sources.average_rows(response.json())
    else:
        try:
            snapshot = deck_sources.preview_rows(_rsc_text(response.text))
        except ValueError:
            snapshot = []
        for original in deck_sources.preview_links(response.text):
            try:
                original_rows = parse_deck_url(original, session, logger)
                if not snapshot or deck_sources.deck_counts(original_rows) == deck_sources.deck_counts(snapshot):
                    return original_rows
                if logger:
                    logger.write("[EDHREC] Le deck source a changé. Utilisation de la liste publiée.")
            except (ValueError, requests.RequestException) as exc:
                if logger:
                    logger.write(f"[EDHREC] Source inaccessible ({exc}). Lecture du deck publié.")
        rows = snapshot
    if not rows:
        raise ValueError(f"Aucune carte dans le deck {provider}.")
    return rows


def _rsc_text(html: str) -> str:
    pattern = re.compile(r'self\.__next_f\.push\(\[1,("(?:\\.|[^"\\])*")\]\)', re.S)
    parts = []
    for match in pattern.finditer(html):
        try:
            parts.append(json.loads(match.group(1)))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def _card_objects(html: str) -> list[dict]:
    text, decoder, cards, pos = _rsc_text(html), json.JSONDecoder(), [], 0
    while True:
        start = text.find('{"resourceId":', pos)
        if start < 0:
            break
        try:
            obj, end = decoder.raw_decode(text, start)
            if isinstance(obj, dict) and obj.get("resourceId"):
                cards.append(obj)
            pos = end
        except json.JSONDecodeError:
            pos = start + 1
    unique = {}
    for card in cards:
        unique[card["resourceId"]] = card
    return list(unique.values())


def _normalise_card(card: dict) -> dict:
    def face_image_uris(face: dict) -> dict[str, str]:
        existing = face.get("image_uris")
        if isinstance(existing, dict):
            return {key: value for key, value in existing.items() if value}
        urls = face.get("imageUrls") or {}
        return {
            key: value
            for key, value in {
                "png": urls.get("default") or urls.get("medium"),
                "large": urls.get("medium") or urls.get("default"),
                "normal": urls.get("small") or urls.get("medium") or urls.get("default"),
            }.items()
            if value
        }

    image_uris = face_image_uris(card)
    faces = card.get("card_faces")
    composite = card.get("compositeCard")
    # Old cache records may already contain a fabricated reverse.
    if shares_printed_side(card):
        card.pop("card_faces", None)
        composite = None
    # Gatherer stores the reverse face in compositeCard instead of Scryfall's
    # card_faces array. Normalize that shape once so preview and PDF use the
    # same generic multiface path for both providers.
    if not (isinstance(faces, list) and len(faces) > 1) and isinstance(composite, dict):
        composite_uris = face_image_uris(composite)
        if image_uris and composite_uris:
            card["card_faces"] = [
                {
                    "name": card.get("instanceName") or card.get("oracleName") or "Face 1",
                    "type_line": card.get("instanceTypeLine") or card.get("oracleTypeLine") or "",
                    "instanceManaText": card.get("instanceManaText"),
                    "oracleManaText": card.get("oracleManaText"),
                    "image_uris": image_uris,
                },
                {
                    "name": composite.get("instanceName") or composite.get("oracleName") or "Face 2",
                    "type_line": composite.get("instanceTypeLine") or composite.get("oracleTypeLine") or "",
                    "instanceManaText": composite.get("instanceManaText"),
                    "oracleManaText": composite.get("oracleManaText"),
                    "image_uris": composite_uris,
                },
            ]
    lang = (card.get("languageCode") or (card.get("language") or {}).get("isoLanguageCode") or "").lower()
    set_code = card.get("setCode") or ""
    number = str(card.get("cardNumber") or "")
    language = (card.get("language") or {}).get("code") or ({"fr": "fr-fr", "en": "en-us"}.get(lang, "en-us"))
    slug = card.get("nameKebab") or quote(card.get("instanceName") or "", safe="-")
    card.update({
        "id": card.get("resourceId") or card.get("id"),
        "oracle_id": norm(card.get("oracleName") or card.get("instanceName") or ""),
        "name": card.get("instanceName") or card.get("oracleName") or "",
        "printed_name": card.get("instanceName") or "",
        "lang": lang,
        "set": set_code,
        "set_name": card.get("setName") or set_code,
        "collector_number": number,
        "released_at": card.get("setReleaseDate") or "",
        "image_uris": image_uris,
        "image_status": "gatherer",
        "highres_image": bool(image_uris),
        "gatherer_uri": f"{BASE}/{set_code}/{language}/{quote(number, safe='')}/{slug}",
    })
    return card


def _gatherer_matches_name(card: dict, wanted: str) -> bool:
    front = card.get("oracleName") or card.get("instanceName") or card.get("name") or ""
    if wanted in {norm(front), norm(card.get("instanceName") or card.get("name") or "")}:
        return True
    reverse = card.get("compositeCard") or {}
    back = reverse.get("oracleName") or reverse.get("instanceName") or ""
    return bool(back and norm(f"{front} // {back}") == wanted)


_cache_locations: dict[Path, dict[str, Path]] = {}


def configure_cache(root: Path, overrides: dict[str, Path]) -> None:
    """Register the GUI's cache layout before starting any download workers."""
    _cache_locations[root] = overrides.copy()


def cache_folder(root: Path, name: str) -> Path:
    return _cache_locations.get(root, {}).get(name, root / name)


class GathererCatalog:
    """Cached reader for the public card pages on Gatherer's current website."""
    def __init__(self, cache: Path, logger: ApiLogger | None = None):
        self.cache_root = cache
        self.cache = cache_folder(cache, "gatherer")
        self.cache.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.logger = logger or ApiLogger()
        self.last_request = 0.0
        self._owner_thread_id = threading.get_ident()
        self._thread_sessions = threading.local()
        self._request_gate = threading.Lock()
        self._in_flight = threading.BoundedSemaphore(GATHERER_LOOKUP_WORKERS)
        self._next_request_at = 0.0
        self._requests_blocked_until = 0.0
        self._lookup_locks_guard = threading.Lock()
        self._lookup_locks: dict[str, threading.Lock] = {}
        self._index_lock = threading.Lock()
        self.by_id: dict[str, dict] = {}
        self.by_oracle: dict[str, list[dict]] = {}

    def _request_session(self) -> requests.Session:
        """Give each lookup worker its own HTTP session and connection pool."""
        if threading.get_ident() == self._owner_thread_id:
            return self.session
        session = getattr(self._thread_sessions, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(HEADERS)
            self._thread_sessions.session = session
        return session

    def reserve_request_slot(self) -> float:
        """Space request starts without holding the gate while waiting."""
        while True:
            with self._request_gate:
                now = time.monotonic()
                delay = max(self._next_request_at, self._requests_blocked_until) - now
                if delay <= 0:
                    self.last_request = now
                    self._next_request_at = now + REQUEST_DELAY
                    return now
            time.sleep(delay)

    def prefetch_printings(
        self,
        names: Iterable[str],
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> tuple[dict[str, list[dict[str, object]]], dict[str, requests.RequestException]]:
        """Fetch independent card printing catalogs with bounded concurrency.

        Search detail pages remain part of each lookup because they contain the
        full printing lists. Requests still share one start-rate limit, and
        duplicate names are queried once per preparation.
        """
        names = list(names)  # Iterated twice below.
        results: dict[str, list[dict[str, object]]] = {}
        errors: dict[str, requests.RequestException] = {}
        unique_names = dict.fromkeys(norm(name) for name in names)
        for done, (name, printings, error) in enumerate(self.iter_printings(names), 1):
            key = norm(name)
            if error is None:
                results[key] = printings
            else:
                errors[key] = error
            if progress_callback:
                progress_callback(done, len(unique_names), name)
        return results, errors

    def iter_printings(self, names: list[str], *, cancel: threading.Event | None = None):
        """Yield completed lookups while other Gatherer requests are still running."""
        unique_names: dict[str, str] = {}
        for name in names:
            unique_names.setdefault(norm(name), name)
        if not unique_names:
            return
        workers = min(GATHERER_LOOKUP_WORKERS, len(unique_names))
        def lookup(name):
            if cancel is not None and cancel.is_set():
                return []
            return self.printings_for_name(name)

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gatherer") as pool:
            futures = {
                pool.submit(lookup, name): name
                for name in unique_names.values()
            }
            for future in as_completed(futures):
                name = futures[future]
                try:
                    printings = future.result()
                except requests.RequestException as exc:
                    yield name, [], exc
                else:
                    yield name, printings, None

    def _get(self, url: str) -> str:
        for attempt in range(1, MAX_REQUEST_ATTEMPTS + 1):
            response = None
            give_up = False
            started = time.monotonic()
            try:
                with self._in_flight:
                    started = self.reserve_request_slot()
                    response = self._request_session().get(url, timeout=TIMEOUT)
                if response.status_code in RETRYABLE_STATUS_CODES:
                    # Honour the delay the server asks for, in seconds or as a date;
                    # give up rather than retry before it is over.
                    wait = image_retry_delay(response.headers.get("Retry-After"), attempt - 1)
                    final_attempt = (
                        attempt == MAX_REQUEST_ATTEMPTS or wait > MAX_IMAGE_RETRY_WAIT
                    )
                    self.logger.request(
                        "Gatherer", "GET", url, response.status_code,
                        time.monotonic() - started, len(response.content),
                        detail=(f"tentative {attempt}/{MAX_REQUEST_ATTEMPTS}; "
                                + ("abandon après cette tentative" if final_attempt else f"nouvelle tentative dans {wait:g}s")),
                    )
                    with self._request_gate:
                        # Capped: the other lookups must not freeze for an hour.
                        self._requests_blocked_until = max(
                            self._requests_blocked_until,
                            time.monotonic() + min(wait, MAX_IMAGE_RETRY_WAIT),
                        )
                    if final_attempt:
                        give_up = True
                        response.raise_for_status()
                    response.close()
                    time.sleep(wait)
                    continue
                response.raise_for_status()
                body = response.content
                self.logger.request("Gatherer", "GET", url, response.status_code,
                                    time.monotonic() - started, len(body),
                                    detail=f"tentative {attempt}/{MAX_REQUEST_ATTEMPTS}")
                return response.text
            except requests.RequestException as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # The retryable HTTP status was already recorded above.
                logged_retryable = response is not None and response.status_code in RETRYABLE_STATUS_CODES
                if not logged_retryable:
                    self.logger.request("Gatherer", "GET", url, status,
                                        time.monotonic() - started, detail=str(exc))
                if response is not None and status not in RETRYABLE_STATUS_CODES:
                    raise
                if attempt == MAX_REQUEST_ATTEMPTS or give_up:
                    raise
                wait = min(2 ** (attempt - 1), 16)
                self.logger.write(f"[API] Gatherer nouvelle tentative {attempt + 1}/{MAX_REQUEST_ATTEMPTS} dans {wait}s après erreur réseau.")
                if response is not None:
                    response.close()
                time.sleep(wait)
        raise RuntimeError("La recherche Gatherer a dépassé le nombre maximal de tentatives.")

    def _cache_read(self, key: str):
        path = self.cache / f"{key}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            age = time.time() - path.stat().st_mtime
            if age < CACHE_DAYS * 86400:
                return payload
        except (OSError, ValueError):
            pass
        return None

    def _cache_write(self, key: str, data):
        path = self.cache / f"{key}.json"
        _write_metadata_json(path, data)

    def _paged_cards(self, url: str) -> tuple[list[dict], bool]:
        """Follow the page count emitted by Gatherer on both listing routes."""
        html = self._get(url)
        cards = _card_objects(html)
        page_match = re.search(r'"totalPages":\s*(\d+)', _rsc_text(html))
        if page_match:
            separator = "&" if "?" in url else "?"
            for page in range(2, int(page_match.group(1)) + 1):
                try:
                    cards.extend(_card_objects(self._get(f"{url}{separator}page={page}")))
                except requests.RequestException as exc:
                    self.logger.write(
                        f"[AVERTISSEMENT] Gatherer : page {page} indisponible pour {url} : {exc}"
                    )
                    return cards, False
        return cards, True

    def _language_prints(self, slug: str, language: str) -> tuple[list[dict], bool]:
        route_language = {"fr": "fr-fr", "en": "en-us"}[language]
        key = hashlib.sha256(slug.casefold().encode("utf-8")).hexdigest()
        # Old cache files may contain only the first results page.
        prints_key = f"prints-v2-{language}-{key}"
        cached = self._cache_read(prints_key)
        if cached is not None:
            self.logger.cache(
                "Gatherer", "HIT", f"impressions {language.upper()} de {slug} (aucun appel HTTP)"
            )
            return cached, True
        slug = quote(slug, safe="-")
        raw_cards, complete = self._paged_cards(f"{BASE}/prints/{slug}/{route_language}")
        cards = [
            card for card in raw_cards
            if str(card.get("languageCode") or (card.get("language") or {}).get("isoLanguageCode")
                   or "").lower() == language
        ]
        # An empty page may be a maintenance page: the search is not complete.
        complete = complete and bool(raw_cards)
        if complete:
            self._cache_write(prints_key, cards)
        return cards, complete

    def _search(self, name: str) -> list[dict[str, object]]:
        wanted = norm(name)
        # Gatherer indexes double-faced cards under their front face.
        front = name.split(" // ", 1)[0].strip()
        simplified = " ".join(re.sub(r"[^\w\s]", " ", front).split())
        terms = (front, simplified) if simplified and front != simplified else (front,)
        key = hashlib.sha256(wanted.encode()).hexdigest()
        # Earlier cached searches for punctuated names did not try both forms.
        search_version = "v4" if len(terms) > 1 else "v3"
        search_cache_key = f"search-{search_version}-{key}"
        cached = self._cache_read(search_cache_key)
        if cached is not None:
            self.logger.cache("Gatherer", "HIT", f"recherche « {name} » (aucun appel HTTP)")
            return [_normalise_card(card) for card in cached]
        self.logger.cache("Gatherer", "MISS", f"recherche « {name} »")
        for index, term in enumerate(terms):
            params = urlencode({"searchTerm": term, "cardPrints": "true"})
            try:
                raw_cards, complete = self._paged_cards(f"{BASE}/search?{params}")
            except requests.HTTPError as exc:
                if index + 1 == len(terms) or getattr(exc.response, "status_code", None) != 404:
                    raise
                continue
            # Verify the original full name, including both faces where given.
            exact_raw = [card for card in raw_cards if _gatherer_matches_name(card, wanted)]
            if exact_raw:
                break
        enriched = {card["resourceId"]: card for card in exact_raw if card.get("resourceId")}
        for card in list(enriched.values()):
            detail_key = _detail_cache_key(str(card.get("resourceId")))
            detail = self._cache_read(detail_key)
            if detail is None:
                language = (card.get("language") or {}).get("code") or "en-us"
                number = quote(str(card.get("cardNumber") or ""), safe="")
                route = f"{BASE}/{card.get('setCode','')}/{language}/{number}/{card.get('nameKebab','')}"
                cache_detail = True
                try:
                    detail = _card_objects(self._get(route))
                    # An empty page (maintenance, challenge) is not a final answer.
                    cache_detail = bool(detail)
                    complete = complete and cache_detail
                except requests.HTTPError as exc:
                    # Search results can contain a printing whose detail route
                    # returns 404. The result itself is still usable; skip only
                    # this enrichment page and continue collecting the deck.
                    if getattr(getattr(exc, "response", None), "status_code", None) != 404:
                        raise
                    self.logger.write(f"[AVERTISSEMENT] Page Gatherer absente (404) pour « {card.get('instanceName') or name} »; impression de recherche conservée.")
                    detail = []
                if cache_detail:
                    self._cache_write(detail_key, detail)
            else:
                self.logger.cache("Gatherer", "HIT", f"page de carte {card.get('resourceId')} (aucun appel HTTP)")
            for variant in detail:
                if variant.get("resourceId"):
                    enriched[variant["resourceId"]] = variant

        # Searching by an English deck-list name finds English print records. The
        # corresponding /prints page is language-specific and exposes every FR
        # printing, including translated names which cannot match that search term.
        slugs = sorted({
            str(card["nameKebab"]) for card in exact_raw if card.get("nameKebab")
        })
        for slug in slugs:
            try:
                french_prints, complete_french = self._language_prints(slug, "fr")
            except requests.RequestException as exc:
                self.logger.write(
                    f"[AVERTISSEMENT] Gatherer page d’impressions FR indisponible pour « {name} » : {exc}"
                )
                complete = False
                continue
            complete = complete and complete_french
            for card in french_prints:
                if card.get("resourceId"):
                    enriched.setdefault(card["resourceId"], card)

        normalised = [_normalise_card(card) for card in enriched.values()]
        # An empty result may be a maintenance page: ask again next time
        # instead of hiding the card for the whole cache lifetime.
        if complete and normalised:
            self._cache_write(search_cache_key, normalised)
        return normalised

    def printings_for_name(self, name: str) -> list[dict[str, object]]:
        key = norm(name)
        with self._lookup_locks_guard:
            lookup_lock = self._lookup_locks.setdefault(key, threading.Lock())
        # Concurrent duplicate entries must share the cache miss instead of
        # racing into duplicate search and detail requests.
        with lookup_lock:
            cards = self._search(name)
        wanted = norm(name)
        exact = [card for card in cards if _gatherer_matches_name(card, wanted)]
        # Do not silently offer a fuzzy, unrelated card when Gatherer has no exact match.
        result = exact
        for card in result:
            self._remember(card)
        return [card for card in result if has_image(card)]

    def printings_for_language(self, name: str, language: str) -> list[dict[str, object]]:
        """Fetch every exact-name printing from one Gatherer language page."""
        language = str(language).lower()
        if language not in {"fr", "en"}:
            return []

        wanted = norm(name)
        with self._lookup_locks_guard:
            lookup_lock = self._lookup_locks.setdefault(wanted, threading.Lock())
        with lookup_lock:
            exact_cards = [
                card for card in self._search(name) if _gatherer_matches_name(card, wanted)
            ]
            # The search term can be French. Collect all known canonical names
            # from the exact entry before filtering its other-language editions.
            identities = {wanted} | {
                norm(card["oracleName"]) for card in exact_cards if card.get("oracleName")
            }
            english_slugs = {
                str(card["nameKebab"]) for card in exact_cards
                if card.get("lang") == "en" and card.get("nameKebab")
            }
            slugs = english_slugs or {
                str(card["nameKebab"]) for card in exact_cards if card.get("nameKebab")
            }
            by_id = {
                str(card["id"]): card for card in exact_cards
                if card.get("lang") == language and card.get("id")
            }
            for slug in sorted(slugs):
                try:
                    language_prints, _ = self._language_prints(slug, language)
                except requests.RequestException as exc:
                    self.logger.write(
                        f"[AVERTISSEMENT] Gatherer page d’impressions {language.upper()} "
                        f"indisponible pour « {name} » : {exc}"
                    )
                    continue
                for raw_card in language_prints:
                    if any(_gatherer_matches_name(raw_card, identity) for identity in identities):
                        card = _normalise_card(raw_card)
                        card_id = card.get("id")
                        if card_id and str(card_id) not in by_id:
                            by_id[str(card_id)] = card
                            self._remember(card)

            return [card for card in by_id.values() if has_image(card)]

    def printings_for_oracle(self, oracle_id: str) -> list[dict]:
        # Entries are already indexed by _remember. Reading must not grow the index.
        with self._index_lock:
            cards = tuple(self.by_oracle.get(oracle_id, []))
        return [card for card in cards if has_image(card)]

    def _remember(self, card: dict):
        with self._index_lock:
            if card.get("id"):
                self.by_id[card["id"]] = card
            self.by_oracle.setdefault(card.get("oracle_id", ""), []).append(card)

    def print_by_id(self, card_id: str):
        with self._index_lock:
            return self.by_id.get(card_id)

    def related_token_refs(self, card: dict, candidates: Iterable[dict] = ()) -> dict:
        """Collect structured token relationships across providers and editions."""
        refs = {}
        printings = [card, *candidates]
        source_names = {
            norm(printing.get(field) or "")
            for printing in printings
            for field in ("name", "instanceName", "oracleName", "oracle_name")
        }

        def token_part(part: dict, allow_helper: bool) -> bool:
            component = part.get("component")
            if part.get("isToken") or component == "token":
                return True
            if component != "combo_piece" or norm(part.get("name") or "") in source_names:
                return False
            # Scryfall marks reminder cards as combo pieces, alongside ordinary
            # cards. The target's layout is checked again when resolving its ID.
            type_line = norm(part.get("type_line") or "")
            return type_line in {"card", "emblem", "dungeon"} or type_line.startswith("token ") or (
                allow_helper and not type_line)

        def add_token_parts(parts, source: str, allow_helper: bool = False) -> None:
            for part in parts or []:
                if not isinstance(part, dict) or not token_part(part, allow_helper):
                    continue
                name = part.get("instanceName") or part.get("name")
                if not name:
                    continue
                key = norm(name)
                printing = part.get("id") or ""
                previous = refs.get(key)
                if previous and previous.get("scryfall_id") and printing and previous["scryfall_id"] != printing:
                    key = (key, printing)
                ref = refs.setdefault(key, {
                    "oracle_id": norm(part.get("oracleName") or name),
                    "id": part.get("resourceId") or "",
                    "name": name,
                    "scryfall_id": printing,
                    "source": source,
                    "helper": part.get("component") == "combo_piece",
                })
                if printing and not ref.get("scryfall_id"):
                    ref["scryfall_id"] = printing

        text_parts = [card.get(field) for field in ("oracleText", "oracle_text", "instanceText", "printed_text")]
        text_parts.extend(face.get("oracle_text") or face.get("oracleText") or face.get("printed_text")
                          for face in card.get("card_faces") or [] if isinstance(face, dict))
        oracle_text = " ".join(str(part or "") for part in text_parts)
        helper_pattern = r"\b(?:manifest\w*|foretell\w*|foretold|prédict\w*)\b"
        needs_helper = bool(re.search(helper_pattern, oracle_text, re.I))
        creates_token = needs_helper or re.search(
            r"\b(?:tokens?|jetons?|amass|amassez|incubat\w*|living weapon)\b", oracle_text, re.I)
        def collect(printings) -> bool:
            found = False
            for printing in printings:
                add_token_parts(printing.get("relatedCardInstances"), "Gatherer")
                parts = printing.get("all_parts") or []
                add_token_parts(parts, "Scryfall", needs_helper)
                found |= any(
                    isinstance(part, dict) and token_part(part, needs_helper)
                    and (not needs_helper or part.get("component") == "combo_piece")
                    for part in parts
                )
            return found

        found = collect(printings)
        scryfall_candidates = [printing for printing in printings if printing.get("scryfall_uri")]
        has_english_metadata = any(printing.get("lang") == "en" for printing in scryfall_candidates)
        if has_english_metadata:
            return refs
        if creates_token and not found and not scryfall_candidates:
            exact = scryfall_print_for(card, self.cache_root, self._request_session(), self.logger)
            if exact and collect([exact]) and exact.get("lang") != "fr":
                return refs

        # Localized objects may omit all_parts entirely. Resolve the English
        # metadata even when the rules text has no token keyword.
        search_names = dict.fromkeys(filter(None, (
            card.get("oracleName"), card.get("oracle_name"),
            *(printing.get("name") for printing in scryfall_candidates),
            card.get("name"), card.get("instanceName"))))
        oracle_id = next((
            printing["oracle_id"] for printing in scryfall_candidates
            if re.fullmatch(r"[0-9a-fA-F-]{36}", printing.get("oracle_id") or "")
        ), None)
        for search_name in search_names:
            english = scryfall_printings_for_name(
                search_name, "en", self.cache_root, self._request_session(), self.logger)
            matches = [
                candidate for candidate in english
                if not oracle_id or candidate.get("oracle_id") == oracle_id
            ]
            if matches:
                collect(matches)
                return refs
        if oracle_id:
            # Search by identity if the name-based listing was ambiguous.
            collect(scryfall_printings_for_name(
                next(iter(search_names), ""), "en", self.cache_root,
                self._request_session(), self.logger, oracle_id=oracle_id))
        return refs



def is_localized_placeholder(card: dict) -> bool:
    """Identify the French Scryfall placeholder that carries the missing-image watermark."""
    return (str(card.get("lang", "")).lower() == "fr"
            and str(card.get("image_status", "")).lower() == "placeholder")


def image_candidates(card: dict):
    faces = card.get("card_faces") or []
    # Saved decks can bypass Gatherer normalization.
    if shares_printed_side(card):
        front = card.get("image_uris")
        if not front and isinstance(faces, list) and faces and isinstance(faces[0], dict):
            front = faces[0].get("image_uris")
        if front:
            yield front
        return
    face_uris = [
        face["image_uris"]
        for face in faces
        if isinstance(face, dict) and face.get("image_uris")
    ]
    if len(face_uris) > 1:
        yield from face_uris
        return
    if card.get("image_uris"):
        yield card["image_uris"]
        return
    yield from face_uris


def image_dpi(path: Path) -> float:
    with Image.open(path) as image:
        return min(image.width / (63.5 / 25.4), image.height / (88.9 / 25.4))


def scryfall_print_for(card: dict, cache_dir: Path, session: requests.Session,
                       logger: ApiLogger | None = None) -> dict | None:
    """Look up the exact Gatherer set/number/language on Scryfall, using a local TTL cache."""
    set_code = str(card.get("set") or card.get("setCode") or "").lower()
    number = str(card.get("collector_number") or card.get("cardNumber") or "")
    lang = str(card.get("lang") or "").lower()
    if not set_code or not number or lang not in {"fr", "en"}:
        return None

    key = hashlib.sha256(f"{set_code}/{number}/{lang}".encode("utf-8")).hexdigest()
    cache_file = cache_folder(cache_dir, "scryfall") / f"print-{key}.json"
    with _metadata_lock(cache_file):
        return _fetch_scryfall_print(set_code, number, lang, session, logger, cache_file)


def _fetch_scryfall_print(set_code: str, number: str, lang: str,
                          session: requests.Session, logger: ApiLogger | None,
                          cache_file: Path) -> dict | None:
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if time.time() - cache_file.stat().st_mtime < CACHE_DAYS * 86400:
            if cached.get("not_found"):
                if logger:
                    logger.cache("Scryfall", "HIT", f"aucune impression {set_code.upper()} #{number} {lang.upper()}")
                return None
            if logger:
                logger.cache("Scryfall", "HIT", f"impression {set_code.upper()} #{number} {lang.upper()}")
            return cached.get("card")
    except (OSError, ValueError, AttributeError):
        pass

    url = (f"{SCRYFALL_API}/cards/{quote(set_code, safe='')}/"
           f"{quote(number, safe='')}/{quote(lang, safe='')}")
    started = time.monotonic()
    try:
        response = (_scryfall_api_get(session, url, logger) if logger
                    else _scryfall_api_get(session, url))
        elapsed = time.monotonic() - started
        if response.status_code == 404:
            if logger:
                logger.request("Scryfall API", "GET", url, response.status_code, elapsed, len(response.content),
                               detail="impression précise absente; Gatherer conservé")
            _write_metadata_json(cache_file, {"not_found": True})
            return None
        response.raise_for_status()
        result = response.json()
        if logger:
            logger.request("Scryfall API", "GET", url, response.status_code, elapsed, len(response.content))
    except (requests.RequestException, ValueError) as exc:
        if logger:
            logger.request("Scryfall API", "GET", url,
                           getattr(getattr(exc, "response", None), "status_code", None),
                           time.monotonic() - started, detail=f"fallback ignoré : {exc}")
        return None

    # Do not substitute a nearby print: all three identity fields must match.
    if (str(result.get("set", "")).lower() != set_code
            or str(result.get("collector_number", "")).casefold() != number.casefold()
            or str(result.get("lang", "")).lower() != lang):
        if logger:
            logger.write(f"[Scryfall] Identité différente pour {set_code.upper()} #{number} {lang.upper()}; Gatherer conservé.")
        return None
    _write_metadata_json(cache_file, {"card": result})
    return result


def scryfall_card_by_id(card_id: str, cache_dir: Path, session: requests.Session,
                        logger: ApiLogger | None = None) -> dict | None:
    """Fetch a related token card from Scryfall, with a local TTL cache."""
    if not card_id:
        return None
    cache_file = cache_folder(cache_dir, "scryfall") / f"card-{hashlib.sha256(card_id.encode('utf-8')).hexdigest()}.json"
    with _metadata_lock(cache_file):
        return _fetch_scryfall_card_by_id(card_id, session, logger, cache_file)


def _fetch_scryfall_card_by_id(card_id: str, session: requests.Session,
                              logger: ApiLogger | None, cache_file: Path) -> dict | None:
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if time.time() - cache_file.stat().st_mtime < CACHE_DAYS * 86400:
            if cached.get("not_found"):
                if logger:
                    logger.cache("Scryfall", "HIT", f"carte liée {card_id} absente")
                return None
            if logger:
                logger.cache("Scryfall", "HIT", f"carte liée {card_id}")
            return cached.get("card")
    except (OSError, ValueError, AttributeError):
        pass

    url = f"{SCRYFALL_API}/cards/{quote(card_id, safe='')}"
    started = time.monotonic()
    try:
        response = (_scryfall_api_get(session, url, logger) if logger
                    else _scryfall_api_get(session, url))
        elapsed = time.monotonic() - started
        if response.status_code == 404:
            if logger:
                logger.request("Scryfall API", "GET", url, 404, elapsed, len(response.content),
                               detail="carte liée absente")
            _write_metadata_json(cache_file, {"not_found": True})
            return None
        response.raise_for_status()
        result = response.json()
        if logger:
            logger.request("Scryfall API", "GET", url, response.status_code, elapsed, len(response.content))
    except (requests.RequestException, ValueError) as exc:
        if logger:
            logger.request("Scryfall API", "GET", url,
                           getattr(getattr(exc, "response", None), "status_code", None),
                           time.monotonic() - started, detail=f"carte liée ignorée : {exc}")
        return None
    _write_metadata_json(cache_file, {"card": result})
    return result


def is_scryfall_token_printing(card: dict, oracle_id: str | None = None) -> bool:
    """Return whether a Scryfall result is a printing of the requested token."""
    layout = str(card.get("layout", "")).lower()
    # Some printable game aids have a normal layout even in a token set.
    in_token_set = layout in {"normal", "flip"} and card.get("set_type") == "token"
    if layout not in TOKEN_LAYOUTS and not in_token_set:
        return False
    return not oracle_id or str(card.get("oracle_id", "")).lower() == oracle_id.lower()


def token_artwork_index(logger: ApiLogger | None = None):
    try:
        return artwork_index()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if logger:
            logger.write(f"[AVERTISSEMENT TOKEN] Catalogue Wizards indisponible : {exc}")
        return {}


def wizards_printings(ref: dict, candidates: list[dict], logger: ApiLogger | None) -> list[dict]:
    """Resolve both languages locally, without probing a single image URL."""
    exact = ref.get("printing") or {}
    identity = exact if exact.get("oracle_id") else ref
    art = matching_artwork(token_artwork_index(logger), identity, candidates)
    return [entry.printing(lang) for entry in art for lang in ("fr", "en")]


def choose_token_printing(cards):
    # A gallery thumbnail below print quality remains selectable. Never let
    # it displace a print-ready alternative in the requested languages.
    usable = [card for card in cards if has_printable_image(card)]
    sharp = [card for card in usable if card.get("native_dpi", LOW_RESOLUTION_DPI) >= LOW_RESOLUTION_DPI]
    pool = sharp or usable
    # Keep existing provider choices when they already cover the same language.
    existing = {card["lang"] for card in pool if card.get("source") != "Wizards"}
    choices = [card for card in pool if card.get("source") != "Wizards" or card["lang"] not in existing]
    chosen, warning = choose_from_printings(choices)
    if chosen and any(card.get("lang") == "fr" for card in usable) and chosen.get("lang") != "fr":
        warning = "Visuel français sous 200 DPI disponible. Visuel anglais plus net proposé."
    return chosen, warning


def gatherer_token_matches(card: dict, ref: dict) -> bool:
    if card.get("layout"):
        oracle_id = (ref.get("printing") or {}).get("oracle_id")
        if not oracle_id and re.fullmatch(r"[0-9a-fA-F-]{36}", ref.get("oracle_id") or ""):
            oracle_id = ref["oracle_id"]
        return is_scryfall_token_printing(card, oracle_id)
    if card.get("isToken") is False:
        return False
    reference = ref.get("printing")
    if not reference or not card.get("gatherer_uri"):
        return True
    if (str(card.get("set", "")).lower() == reference.get("set")
            and card.get("collector_number") == reference.get("collector_number")):
        return True
    # A same-name Gatherer result cannot identify a different Scryfall token.
    # Require enough matching attributes to distinguish e.g. white and blue Bird.
    return (card.get("isToken") is True and
            all(card.get(key) == reference.get(key) for key in ("power", "toughness", "colors"))
            and norm(card.get("oracleText", "")) == norm(reference.get("oracle_text", ""))
            and norm(card.get("oracleTypeLine", "")) == norm(reference.get("type_line", "")))


def _scryfall_card_matches_search(card: dict, name: str, language: str,
                                  oracle_id: str | None, use_oracle_id: bool) -> bool:
    """Allow the front of a double-faced card without accepting unrelated reverse faces."""
    if str(card.get("lang", "")).lower() != language:
        return False
    if use_oracle_id:
        return str(card.get("oracle_id", "")).lower() == str(oracle_id).lower()
    wanted = norm(name)
    if any(norm(card.get(field, "")) == wanted for field in ("name", "printed_name")):
        return True
    if card.get("layout") in {"transform", "modal_dfc", "double_faced_token", "reversible_card"}:
        faces = card.get("card_faces") or []
        if faces:
            return any(norm(faces[0].get(field, "")) == wanted for field in ("name", "printed_name"))
    return False


def _scryfall_printings_cache(cache_dir: Path, identity: str, language: str, tokens_only: bool = False) -> Path:
    scope = "/tokens-with-extras-v2" if tokens_only else "/all-print-variants-v2"
    key = hashlib.sha256(f"{identity}/{language}{scope}".encode("utf-8")).hexdigest()
    return cache_folder(cache_dir, "scryfall") / f"search-{key}.json"


def _read_scryfall_listing(path: Path) -> list[dict] | None:
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - path.stat().st_mtime < CACHE_DAYS * 86400:
            return cached.get("cards")
    except (OSError, ValueError, AttributeError):
        return None
    return None


def prefetch_scryfall_french(names: Iterable[str], cache_dir: Path, session: requests.Session,
                             logger: ApiLogger | None = None) -> None:
    """Keep the French-only entry point for existing call sites."""
    prefetch_scryfall_printings(names, cache_dir, session, logger, languages={"fr"})


def prefetch_scryfall_printings(names: Iterable[str], cache_dir: Path, session: requests.Session,
                                logger: ApiLogger | None = None, *, languages: set[str]) -> None:
    """Fill positive exact-name caches from a complete, paginated union."""
    paths = {}
    terms = {}
    for name in names:
        if not name or any(character in name for character in ('"', "\\")):
            continue
        key = norm(name)
        for language in sorted(languages & {"fr", "en"}):
            path = _scryfall_printings_cache(cache_dir, f"name:{key}", language)
            if _read_scryfall_listing(path) is None:
                paths[key, language] = path
                terms[key] = name
    if len(terms) < 2:
        return
    requested = sorted({language for _, language in paths})
    language_term = " or ".join(f"lang:{language}" for language in requested)
    if len(requested) > 1:
        language_term = f"({language_term})"
    query = "(" + " or ".join(f'!"{name}"' for name in terms.values()) + ") " + language_term
    params = urlencode({"q": query, "unique": "prints", "include_variations": "true",
                        "include_extras": "true"})
    url = f"{SCRYFALL_API}/cards/search?{params}"
    listings: dict[tuple[str, str], dict[str, dict]] = {key: {} for key in paths}
    visited = set()
    while url:
        if url in visited:
            return  # A repeated or incomplete page must not fill the local caches.
        visited.add(url)
        started = time.monotonic()
        try:
            response = _scryfall_api_get(session, url, logger)
            if logger:
                logger.request("Scryfall API", "GET", url, response.status_code,
                               time.monotonic() - started, len(response.content),
                               detail=f"impressions groupées · {len(terms)} noms exacts · {', '.join(requested).upper()}")
            if response.status_code != 200:
                return  # The individual queries still run for these names.
            payload = response.json()
            cards = payload["data"]
            if not isinstance(cards, list):
                return
            for card in cards:
                language = card.get("lang")
                if language not in requested or not card.get("id") or card.get("layout") == "art_series":
                    continue
                for key, name in terms.items():
                    if ((key, language) in listings
                            and _scryfall_card_matches_search(card, name, language, None, False)):
                        listings[key, language].setdefault(card["id"], card)
            if payload.get("has_more"):
                url = payload.get("next_page")
                if not url:
                    return
            else:
                url = None
        except (requests.RequestException, AttributeError, KeyError, ValueError) as exc:
            if logger:
                logger.write(f"[AVERTISSEMENT] Prélecture Scryfall écartée : {exc}")
            return
    for name, cards in listings.items():
        # Absence in a union is always confirmed by the original exact lookup.
        if cards:
            path = paths[name]
            with _metadata_lock(path):
                if _read_scryfall_listing(path) is None:
                    _write_metadata_json(path, {"cards": list(cards.values())})


def scryfall_alternate_name(
    name: str,
    cache_dir: Path,
    session: requests.Session,
    logger: ApiLogger | None = None,
) -> str | None:
    """Resolve an exact printed alternate name using Scryfall's complete index."""
    path = cache_folder(cache_dir, "scryfall") / "alternate-names-v1.json"
    with _metadata_lock(path):
        cards = _read_scryfall_listing(path)
        if cards is None:
            cards = []
            url = f"{SCRYFALL_API}/cards/search?" + urlencode(
                {"q": "is:flavorname", "unique": "prints", "include_extras": "true"}
            )
            visited = set()
            while url:
                if url in visited:
                    raise requests.RequestException("Pagination Scryfall répétée")
                visited.add(url)
                started = time.monotonic()
                response = _scryfall_api_get(session, url, logger)
                if logger:
                    logger.request(
                        "Scryfall API",
                        "GET",
                        url,
                        response.status_code,
                        time.monotonic() - started,
                        len(response.content),
                        detail="index des noms alternatifs",
                    )
                response.raise_for_status()
                payload = response.json()
                data = payload.get("data")
                if not isinstance(data, list):
                    raise requests.RequestException("Index Scryfall invalide")
                cards.extend(data)
                if payload.get("has_more"):
                    url = payload.get("next_page")
                    if not url:
                        raise requests.RequestException(
                            "Pagination Scryfall incomplète"
                        )
                else:
                    url = None
            _write_metadata_json(path, {"cards": cards})
        matches = {
            card.get("name")
            for card in cards
            if card.get("flavor_name")
            and norm(card["flavor_name"]) == norm(name)
            and card.get("name")
        }
        return next(iter(matches)) if len(matches) == 1 else None


def scryfall_printings_for_name(name: str, language: str, cache_dir: Path,
                                session: requests.Session,
                                logger: ApiLogger | None = None,
                                oracle_id: str | None = None,
                                *, tokens_only: bool = False) -> list[dict]:
    """Search all Scryfall printings by exact name or Scryfall oracle id."""
    language = str(language).lower()
    if language not in {"fr", "en"} or (not name and not oracle_id):
        return []
    use_oracle_id = bool(oracle_id and re.fullmatch(r"[0-9a-fA-F-]{36}", oracle_id))
    search_identity = f"oracle:{oracle_id}" if use_oracle_id else f"name:{norm(name)}"
    cache_file = _scryfall_printings_cache(cache_dir, search_identity, language, tokens_only)
    with _metadata_lock(cache_file):
        return _fetch_scryfall_printings(name, language, session, logger, oracle_id,
                                         use_oracle_id, tokens_only, search_identity, cache_file)


def _fetch_scryfall_printings(name: str, language: str, session: requests.Session,
                             logger: ApiLogger | None, oracle_id: str | None,
                             use_oracle_id: bool, tokens_only: bool, search_identity: str,
                             cache_file: Path) -> list[dict]:
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if time.time() - cache_file.stat().st_mtime < CACHE_DAYS * 86400:
            cached_cards = cached.get("cards", [])
            matching_cards = [card for card in cached_cards
                              if _scryfall_card_matches_search(
                                  card, name, language, oracle_id, use_oracle_id)
                              and (not tokens_only or is_scryfall_token_printing(card))]
            if logger:
                filtered = len(cached_cards) - len(matching_cards)
                detail = f"impressions {search_identity} {language.upper()}"
                if filtered:
                    detail += f" · {filtered} résultat(s) hors nom exact ignoré(s)"
                logger.cache("Scryfall API", "HIT", detail)
            return matching_cards
    except (OSError, ValueError, AttributeError):
        pass

    search_term = f"oracleid:{oracle_id}" if use_oracle_id else f'!"{name}"'
    extras = " include:extras" if tokens_only else ""
    params = {"q": f"{search_term} lang:{language}{extras}", "unique": "prints",
              "include_variations": "true", "include_extras": "true"}
    query = urlencode(params)
    url = f"{SCRYFALL_API}/cards/search?{query}"
    cards, seen = [], set()
    first_page = url
    visited = set()
    while url:
        if url in visited:
            return cards
        visited.add(url)
        started = time.monotonic()
        try:
            response = (_scryfall_api_get(session, url, logger) if logger
                        else _scryfall_api_get(session, url))
            elapsed = time.monotonic() - started
            if response.status_code == 404:
                if logger:
                    logger.request("Scryfall API", "GET", url, 404, elapsed, len(response.content),
                                   detail=f"aucune impression {language.upper()} pour {search_identity}")
                # A disappeared later page leaves the earlier results usable,
                # but the partial listing must not be recorded as complete.
                if url != first_page:
                    return cards
                break
            response.raise_for_status()
            payload = response.json()
            if logger:
                logger.request("Scryfall API", "GET", url, response.status_code, elapsed,
                               len(response.content), detail=f"impressions {search_identity} {language.upper()}")
        except (requests.RequestException, ValueError) as exc:
            if logger:
                logger.request("Scryfall API", "GET", url,
                               getattr(getattr(exc, "response", None), "status_code", None),
                               time.monotonic() - started, detail=f"recherche ignorée : {exc}")
            return cards
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            return cards
        for card in data:
            if (card.get("id") and card["id"] not in seen and card.get("layout") != "art_series"
                    and _scryfall_card_matches_search(card, name, language, oracle_id, use_oracle_id)
                    and (not tokens_only or is_scryfall_token_printing(card))):
                cards.append(card)
                seen.add(card.get("id"))
        if payload.get("has_more"):
            url = payload.get("next_page")
            if not url:
                return cards
        else:
            url = None

    _write_metadata_json(cache_file, {"cards": cards})
    return cards


def has_image(card: dict) -> bool:
    return any(uri for urls in image_candidates(card) for uri in urls.values())


def has_printable_image(card: dict) -> bool:
    """Distinguish printable faces from placeholders and crop-only images."""
    if str(card.get("image_status", "")).lower() in {"placeholder", "missing"}:
        return False
    faces = list(image_candidates(card))
    return bool(faces) and all(any(uris.get(key) for key in ("png", "large", "normal"))
                               for uris in faces)


def quality(card: dict):
    return (1 if card.get("lang") == "fr" else 0, card.get("released_at", ""))


def choose_from_printings(cards):
    cards = [card for card in cards if has_printable_image(card)]
    if not cards:
        return None, "Aucune impression avec image Gatherer exploitable trouvée."
    french = [card for card in cards if card.get("lang") == "fr"]
    english = [card for card in cards if card.get("lang") == "en"]
    chosen = max(french or english or cards, key=lambda card: card.get("released_at", ""))
    warning = "" if chosen.get("lang") == "fr" else "Aucune impression française trouvée dans Gatherer; impression anglaise ou autre langue choisie."
    return chosen, warning


def metadata_session(catalog) -> requests.Session:
    return catalog._request_session()


def printings_for_name(catalog, name):
    return catalog.printings_for_name(name)


def printings_for_language(catalog, name, language):
    return catalog.printings_for_language(name, language)


def printings_for_oracle(catalog, oracle_id):
    return catalog.printings_for_oracle(oracle_id)


def print_by_id(catalog, card_id):
    return catalog.print_by_id(card_id)


def choose_print(catalog, name):
    cards = printings_for_name(catalog, name)
    if not cards:
        return None, "Nom introuvable dans Gatherer ou image indisponible."
    return choose_from_printings(cards)


def choose_print_for_oracle(catalog, oracle_id):
    return choose_from_printings(printings_for_oracle(catalog, oracle_id))


def related_token_refs(catalog, card, candidates=()):
    return catalog.related_token_refs(card, candidates)


def image_provider(uri: str) -> str:
    host = urlparse(uri).hostname or ""
    if host == "media.wizards.com":
        return "Wizards"
    if uri.startswith("file:"):
        return "Personnalisée"
    return "Scryfall" if host == "scryfall.io" or host.endswith(".scryfall.io") else "Gatherer"


def image_formats(uris: dict) -> dict[str, str]:
    """Return distinct whole-card URLs, highest quality first."""
    formats: dict[str, str] = {}
    for name in ("png", "large", "normal"):
        uri = uris.get(name)
        if uri and uri not in formats.values():
            formats[name] = uri
    return formats


def printing_image_uri(card: dict, face_index: int) -> str | None:
    for index, uris in enumerate(image_candidates(card)):
        if index == face_index:
            overrides = card.get("image_formats_by_face")
            name = overrides.get(str(face_index)) if overrides is not None else card.get("image_format")
            if name:
                return uris.get(name)
            return next(iter(image_formats(uris).values()), None)
    return None


def preview_image_path(cache_dir: Path, uri: str) -> Path:
    return cache_dir / (hashlib.sha256(uri.encode("utf-8")).hexdigest() + ".img")


def _verify_image_file(path: Path) -> None:
    try:
        with Image.open(path) as image:
            # Pillow verifies the JPEG header without checking for truncated image data.
            if image.format == "JPEG":
                image.load()
            else:
                image.verify()
    except (SyntaxError, struct.error) as exc:
        # Pillow reports a corrupt PNG chunk (bad CRC) as a SyntaxError.
        raise ValueError(f"Image corrompue : {exc}") from exc


class UniformCardImageError(ValueError):
    """An otherwise readable remote image has no visible card artwork."""


def _verify_remote_card_image(path: Path) -> None:
    """Reject valid image files containing no artwork before caching or printing."""
    _verify_image_file(path)
    with Image.open(path) as image:
        if "transparency" in image.info or image.mode in {"RGBA", "LA"}:
            with image.convert("RGBA") as rgba:
                rgb = Image.new("RGB", rgba.size, "white")
                with rgba.getchannel("A") as alpha:
                    rgb.paste(rgba, mask=alpha)
        else:
            rgb = image.convert("RGB")
        try:
            if all(low == high for low, high in rgb.getextrema()):
                raise UniformCardImageError(
                    "Image de carte unie sans visuel : téléchargement à reprendre."
                )
        finally:
            rgb.close()


def _reuse_preview(uri: str, dest: Path, cache_dir: Path, logger: ApiLogger | None) -> bool:
    preview = preview_image_path(cache_folder(cache_dir, "previews"), uri)
    if not preview.is_file():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        # Export the same bytes measured in preparation, even after an older export.
        (_verify_image_file if uri.startswith("file:///") else _verify_remote_card_image)(preview)
        if dest.is_file() and filecmp.cmp(preview, dest, shallow=False):
            return True
        # This cache contains the original bytes of the selected format.
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
            temporary = Path(stream.name)
            with preview.open("rb") as source:
                shutil.copyfileobj(source, stream)
        temporary.replace(dest)
        if logger:
            logger.cache(f"{image_provider(uri)} images", "HIT", f"{dest.name} (cache des aperçus)")
        return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False  # The normal download remains available.
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def image_retry_delay(header: str | None, attempt: int) -> float:
    fallback = min(2 ** attempt, MAX_IMAGE_RETRY_WAIT)
    if not header:
        return fallback
    try:
        delay = float(header)
    except ValueError:
        try:
            deadline = parsedate_to_datetime(header)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            delay = deadline.timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return fallback
    return max(0.0, delay) if math.isfinite(delay) else fallback


class ImageDownloadDeferred(RuntimeError):
    def __init__(self, uri: str, retry_at: float, *, request_failed: bool = False) -> None:
        self.uri = uri
        self.retry_at = retry_at
        self.request_failed = request_failed
        super().__init__(f"{image_provider(uri)} : délai de reprise demandé par le serveur.")


class ImageRequestPacer:
    """Space image requests and let a worker skip hosts in cooldown."""
    def __init__(self, interval: float = 0.025) -> None:
        self.interval = interval
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self._blocked_until: dict[str, float] = {}

    def wait(self, uri: str, *, defer_requests: bool = True) -> None:
        host = urlparse(uri).hostname or ""
        while True:
            with self._lock:
                now = time.monotonic()
                blocked = self._blocked_until.get(host, 0)
                if blocked > now and (defer_requests or blocked - now > MAX_IMAGE_RETRY_WAIT):
                    raise ImageDownloadDeferred(uri, blocked)
                remaining = max(blocked, self._next.get(host, 0)) - now
                if remaining <= 0:
                    self._next[host] = now + self.interval
                    return
            time.sleep(remaining)

    def defer(self, uri: str, seconds: float) -> float:
        host = urlparse(uri).hostname or ""
        with self._lock:
            deadline = max(self._blocked_until.get(host, 0), time.monotonic() + seconds)
            self._blocked_until[host] = deadline
            return deadline


def download_image(uri: str, dest: Path, session: requests.Session, logger: ApiLogger | None = None,
                   *, purpose: str = "images", pacer: ImageRequestPacer | None = None,
                   defer_requests: bool = True):
    provider = f"{image_provider(uri)} {purpose}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if uri.startswith("file:///"):
        source = Path(url2pathname(unquote(urlparse(uri).path)))
        try:
            _verify_image_file(source)
            if not dest.exists() or not filecmp.cmp(source, dest, shallow=False):
                with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    with source.open("rb") as image:
                        shutil.copyfileobj(image, stream)
                try:
                    temporary.replace(dest)
                finally:
                    temporary.unlink(missing_ok=True)
            return None
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            return f"Image personnalisée indisponible : {exc}"
    if dest.exists():
        try:
            _verify_remote_card_image(dest)
            if logger:
                logger.cache(provider, "HIT", f"{dest.name} (aucun appel HTTP)")
            return None
        except Exception:
            dest.unlink(missing_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    if part.is_file():
        try:
            _verify_remote_card_image(part)
        except UniformCardImageError:
            # A complete monochrome image cannot be repaired with an HTTP range.
            part.unlink(missing_ok=True)
        except (OSError, ValueError, Image.DecompressionBombError):
            pass  # An incomplete download can still be resumed.
        else:
            try:
                part.replace(dest)
            except OSError as exc:
                return str(exc)
            if logger:
                logger.cache(provider, "HIT", f"{dest.name} (téléchargement déjà terminé)")
            return None

    for attempt in range(5):
        offset = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        if pacer is not None:
            try:
                pacer.wait(uri, defer_requests=defer_requests)
            except ImageDownloadDeferred as exc:
                if defer_requests:
                    raise
                return str(exc)
        started = time.monotonic()
        response = None
        try:
            response = session.get(uri, headers=headers, stream=True, timeout=TIMEOUT)
            if logger:
                logger.write(f"[API] {provider} GET {urlparse(uri).netloc}{urlparse(uri).path}"
                             f" · tentative {attempt + 1}/5" + (f" · reprise à {offset} octets" if offset else ""))
            if response.status_code == 416 and offset:
                # The local partial no longer fits the remote representation.
                part.unlink(missing_ok=True)
                if attempt < 4:
                    continue
            if response.status_code in (429, 500, 502, 503, 504):
                delay = image_retry_delay(response.headers.get("Retry-After"), attempt)
                if logger:
                    logger.request(provider, "GET", uri, response.status_code,
                                   time.monotonic() - started, detail=f"reprise différée de {delay:g}s")
                if response.status_code in {429, 503} and pacer is not None:
                    deadline = pacer.defer(uri, delay)
                    if defer_requests:
                        raise ImageDownloadDeferred(uri, deadline, request_failed=True)
                if delay > MAX_IMAGE_RETRY_WAIT:
                    return f"{provider} : HTTP {response.status_code}, reprise autorisée dans {delay:.0f} s."
                response.close(); time.sleep(delay); continue
            response.raise_for_status()
            if offset and response.status_code != 206:
                offset = 0
            elif offset and not response.headers.get("Content-Range", "").lower().startswith(
                f"bytes {offset}-"
            ):
                # The server sent another range: never splice it onto the partial.
                part.unlink(missing_ok=True)
                raise ValueError("Plage HTTP inattendue, téléchargement repris depuis le début.")
            with part.open("ab" if offset else "wb") as stream:
                byte_count = 0
                for chunk in response.iter_content(256 * 1024):
                    if chunk:
                        stream.write(chunk)
                        byte_count += len(chunk)
            try:
                _verify_remote_card_image(part)
            except (OSError, ValueError, Image.DecompressionBombError):
                # The whole body arrived but is unusable: start over next time.
                part.unlink(missing_ok=True)
                raise
            part.replace(dest)
            if logger:
                logger.request(provider, "GET", uri, response.status_code,
                               time.monotonic() - started, byte_count,
                               detail=f"fichier {dest.name}" + (" · réponse Range" if offset else ""))
            return None
        except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError) as exc:
            if logger:
                logger.request(provider, "GET", uri,
                               getattr(response, "status_code", None),
                               time.monotonic() - started, detail=str(exc))
            code = getattr(response, "status_code", None)
            permanent = code is not None and 400 <= code < 500 and code != 429
            if attempt == 4 or (permanent and (code != 400 or attempt > 0)):
                return str(exc)
            if response is not None:
                response.close()
            time.sleep(min(2 ** attempt, 30))
        finally:
            if response is not None:
                response.close()
    return "Téléchargement interrompu après plusieurs tentatives."


def download_card(card, image_dir: Path, session: requests.Session,
                  logger: ApiLogger | None = None, cache_dir: Path | None = None,
                  face_selection: str = "both", *, pacer: ImageRequestPacer | None = None):
    if str(card.get("image_status", "")).lower() in {"placeholder", "missing"}:
        return [], "Aucun visuel imprimable pour cette édition."
    files, errors = [], []
    available_faces = list(image_candidates(card))
    if shares_printed_side(card):
        # A previous release allowed selecting a nonexistent back.
        face_selection = "both"
    if face_selection in {"face1", "face2"} and len(available_faces) < 2:
        return [], f"{face_selection.title()} demandée mais cette impression ne possède pas deux faces avec image."
    selected_faces = {
        "face1": {1},
        "face2": {2},
    }.get(face_selection, set(range(1, len(available_faces) + 1)))
    for face_no in sorted(selected_faces):
        uri = printing_image_uri(card, face_no - 1)
        if not uri:
            errors.append("URI d'image absente")
            continue
        ext = ".webp" if urlparse(uri).path.lower().endswith(".webp") else ".png"
        dest = image_dir / f"{hashlib.sha256(uri.encode()).hexdigest()}{ext}"
        reused = cache_dir is not None and _reuse_preview(uri, dest, cache_dir, logger)
        err = None
        if not reused:
            if pacer is None:
                err = download_image(uri, dest, session, logger)
            else:
                err = download_image(uri, dest, session, logger, pacer=pacer, defer_requests=False)
        if err:
            errors.append(f"Face {face_no} : {err}. Choisis une autre image pour cette édition.")
            continue
        files.append(dest.name)
    # Keep the selected printing's image unchanged. The GUI adds a sharper
    # exact Scryfall print as a separate choice before PDF generation.
    return (files if not errors else []), "; ".join(errors)


PDF_IMAGE_WORKERS = min(8, os.cpu_count() or 1)
PDF_IMAGE_MASK = "auto"


@functools.cache
def _written_once_image_class() -> type[pdfdoc.PDFImageXObject]:
    """The image XObject class that frees its compressed pixels once formatted.

    ``Canvas.save`` formats every object exactly once into the list of file
    pieces it then joins; keeping the stream here as well would hold a third
    copy of every image until the file is written. The class is built on the
    first export so that importing this module does not load ReportLab.
    """

    class WrittenOnceImageXObject(pdfdoc.PDFImageXObject):
        def format(self, document):
            formatted = super().format(document)
            self.streamContent = b""
            return formatted

    return WrittenOnceImageXObject


def _prepare_pdf_image(source: str) -> pdfdoc.PDFImageXObject:
    """Decode and Flate-compress one image exactly as ``drawImage`` would.

    ``Canvas.drawImage`` names a filename source after the digest of the
    filename and mask, then builds this same ``PDFImageXObject``. Its PNG
    decode and ``zlib.compress`` release the GIL, so worker threads load
    several images at once with unchanged bytes.
    """
    name = _rl_digester(f"{source}{PDF_IMAGE_MASK}".encode())
    image = _written_once_image_class()(name, source, mask=PDF_IMAGE_MASK)
    image.name = name
    return image


def _register_pdf_image(pdf: canvas.Canvas, image: pdfdoc.PDFImageXObject) -> None:
    """Register a prepared image exactly as ``drawImage`` does on first use.

    Called right before the first ``drawImage`` of that file, so objects keep
    the numbers, order and bytes of a serial export; ``drawImage`` then finds
    the XObject already registered and only places it. A canvas without a
    ReportLab document (a test double) keeps drawing from the filename.
    """
    document = getattr(pdf, "_doc", None)
    if not isinstance(document, pdfdoc.PDFDocument):
        return
    registered = document.getXObjectName(image.name)
    if registered in document.idToObject:
        return
    pdf._setXObjects(image)
    document.Reference(image, registered)
    document.addForm(image.name, image)
    smask = getattr(image, "_smask", None)
    if smask:
        mask_name = document.getXObjectName(smask.name)
        if mask_name not in document.idToObject:
            pdf._setXObjects(smask)
            image.smask = document.Reference(smask, mask_name)
        else:
            image.smask = pdfdoc.PDFObjectReference(mask_name)
        del image._smask


def build_pdf(rows, image_dir: Path, output: Path, progress_callback=None, *, calibration=False,
              duplex=False, card_back: Path | None = None):
    missing = [
        row["input_name"]
        for row in rows
        if (not row.get("image_files")
            or (row.get("copy_image_files") is not None
                and (len(row["copy_image_files"]) != int(row.get("quantity", 1))
                     or any(not copy_images for copy_images in row["copy_image_files"]))))
    ]
    if missing:
        return None, "PDF non généré : images absentes pour " + ", ".join(missing)
    cards = []
    for row in rows:
        copies = row.get("copy_image_files")
        image_sets = copies if copies is not None else [row["image_files"]] * int(row["quantity"])
        cards.extend(
            (row["input_name"], filename)
            for image_files in image_sets
            for filename in image_files
        )
    if not cards:
        return None, "Aucune image disponible; PDF non généré."
    physical_cards = []
    if duplex:
        for row in rows:
            copies = row.get("copy_image_files")
            image_sets = copies if copies is not None else [row["image_files"]] * int(row["quantity"])
            for image_files in image_sets:
                if len(image_files) > 2:
                    return None, "PDF non généré : plus de deux faces pour une carte."
                back = image_files[1] if len(image_files) == 2 else card_back
                if back is None:
                    return None, "PDF non généré : dos Magic indisponible."
                physical_cards.append((row["input_name"], image_files[0], str(back)))
        cards = [(name, front) for name, front, _back in physical_cards]
    page_w, page_h = A4
    grid_w, grid_h = 3 * CARD_W + 2 * CARD_GAP, 3 * CARD_H + 2 * CARD_GAP
    x0, y0 = (page_w - grid_w) / 2, (page_h - grid_h) / 2
    # Each distinct file is decoded and compressed once by worker threads, in
    # drawing order; the page loop registers each result before its first use.
    # The pool starts no thread before its first task, inside the try below.
    pool = ThreadPoolExecutor(max_workers=PDF_IMAGE_WORKERS, thread_name_prefix="pdf-image")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.stem}-", suffix=".tmp", dir=output.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        prepared = {
            filename: pool.submit(_prepare_pdf_image, str(image_dir / filename))
            for filename in dict.fromkeys(
                [filename for _, filename in cards]
                + ([back for _, _, back in physical_cards] if duplex else [])
            )
        }
        pdf = canvas.Canvas(str(temporary), pagesize=A4, pageCompression=1, pdfVersion=(1, 6))
        pdf.setTitle("Phyrexian Duplicator")
        pdf.setViewerPreference("PrintScaling", "None")
        sheets = (len(cards) + 8) // 9
        pages = sheets * (2 if duplex else 1)
        for page_no, start in enumerate(range(0, len(cards), 9), 1):
            page_cards = cards[start:start + 9]
            for i, (_, filename) in enumerate(page_cards):
                col, row = i % 3, i // 3
                x = x0 + col * (CARD_W + CARD_GAP)
                y = page_h - y0 - CARD_H - row * (CARD_H + CARD_GAP)
                # ReportLab caches XObjects by filename, avoiding another pixel
                # decode and hash for every duplicate copy of the same image.
                image = prepared.pop(filename, None)
                if image is not None:
                    _register_pdf_image(pdf, image.result())
                pdf.drawImage(str(image_dir / filename), x, y, CARD_W, CARD_H,
                              preserveAspectRatio=False, mask=PDF_IMAGE_MASK)
                pdf.setStrokeGray(.25)
                pdf.setLineWidth(.35)
                mark = 5
                if col == 0:
                    pdf.line(x-mark, y, x-1, y)
                    pdf.line(x-mark, y+CARD_H, x-1, y+CARD_H)
                if col == 2 or i == len(page_cards) - 1:
                    pdf.line(x+CARD_W+1, y, x+CARD_W+mark, y)
                    pdf.line(x+CARD_W+1, y+CARD_H, x+CARD_W+mark, y+CARD_H)
                if row == 0:
                    pdf.line(x, y+CARD_H+1, x, y+CARD_H+mark)
                    pdf.line(x+CARD_W, y+CARD_H+1, x+CARD_W, y+CARD_H+mark)
                if i + 3 >= len(page_cards):
                    pdf.line(x, y-mark, x, y-1)
                    pdf.line(x+CARD_W, y-mark, x+CARD_W, y-1)
            if calibration:
                x = page_w / 2 - 100
                y = 25
                length = 50 * 72 / 25.4
                pdf.setStrokeGray(0)
                pdf.setLineWidth(.5)
                pdf.line(x, y, x + length, y)
                for end in (x, x + length):
                    pdf.line(end, y - 2, end, y + 2)
                pdf.setFont("Helvetica", 7)
                pdf.drawString(x + length + 6, y - 2, "50 mm à 100 %")
            pdf.showPage()
            if progress_callback:
                progress_callback(page_no * 2 - 1 if duplex else page_no, pages)
            if duplex:
                for i, (_name, _front, filename) in enumerate(physical_cards[start:start + 9]):
                    col, row = i % 3, i // 3
                    x = page_w - (x0 + col * (CARD_W + CARD_GAP)) - CARD_W
                    y = page_h - y0 - CARD_H - row * (CARD_H + CARD_GAP)
                    image = prepared.pop(filename, None)
                    if image is not None:
                        _register_pdf_image(pdf, image.result())
                    pdf.drawImage(str(image_dir / filename), x, y, CARD_W, CARD_H,
                                  preserveAspectRatio=False, mask=PDF_IMAGE_MASK)
                pdf.showPage()
                if progress_callback:
                    progress_callback(page_no * 2, pages)
        pdf.save()

        try:
            temporary.replace(output)
            final_path = output
        except PermissionError:
            suffix = 1
            while True:
                candidate = output.with_name(f"{output.stem}-{suffix}{output.suffix}")
                if candidate.exists():
                    suffix += 1
                    continue
                try:
                    temporary.replace(candidate)
                    final_path = candidate
                    break
                except FileExistsError:
                    suffix += 1
                except PermissionError:
                    if candidate.exists():
                        suffix += 1
                        continue
                    raise
    finally:
        pool.shutdown(cancel_futures=True)
        temporary.unlink(missing_ok=True)

    if duplex:
        return final_path, (f"PDF généré : {final_path} ({len(cards)} cartes, {sheets} feuilles, "
                            f"{pages} pages). Imprimer à 100 %, recto verso, bord long.")
    return final_path, (f"PDF généré : {final_path} ({len(cards)} faces). "
                        "Imprimer à 100 % / taille réelle.")


def main():
    parser = argparse.ArgumentParser(description="Génère un PDF A4 de cartes Magic à partir des pages Gatherer.")
    parser.add_argument("source", nargs="?", default="deck.txt", help="fichier de deck ou URL publique Moxfield, Archidekt ou EDHREC")
    parser.add_argument("--out", default="output")
    parser.add_argument("--cache-dir")
    for key in ("images", "previews", "scryfall", "gatherer"):
        parser.add_argument(f"--{key}-dir", type=Path)
    parser.add_argument("--pdf-path", type=Path, help="Destination du PDF indépendamment des fichiers de travail.")
    parser.add_argument("--prepared-deck")
    parser.add_argument("--no-pdf", action="store_true")
    parser.add_argument("--calibration", action="store_true", help="Ajoute un repère de calibration de 50 mm.")
    parser.add_argument("--custom-card-back", type=Path)
    parser.add_argument("--duplex", action="store_true", help="Imprime les cartes en recto verso, bord long.")
    parser.add_argument("--include-tokens", action="store_true")
    parser.add_argument("--selections")
    parser.add_argument("--languages", default="fr,en", help="Langues autorisées, séparées par des virgules : fr,en")
    args = parser.parse_args()
    allowed_languages = {part.strip().lower() for part in args.languages.split(",") if part.strip()}
    allowed_languages &= {"fr", "en"}
    if not allowed_languages:
        parser.error("Sélectionne au moins une langue : fr et/ou en.")
    out = Path(args.out); cache = Path(args.cache_dir) if args.cache_dir else out / "cache"
    images = args.images_dir or out / "images"
    configure_cache(cache, {name: path for name in ("previews", "gatherer", "scryfall")
                            if (path := getattr(args, name + "_dir"))})
    out.mkdir(parents=True, exist_ok=True); cache.mkdir(parents=True, exist_ok=True)
    session = requests.Session(); session.headers.update(HEADERS)
    logger = ApiLogger(cache / "api.log")
    image_pacer = ImageRequestPacer(interval=0)
    print("[EXPORT] Lecture du deck et des éditions sélectionnées…", flush=True)
    try:
        prepared_tokens = None
        if args.prepared_deck:
            prepared = json.loads(Path(args.prepared_deck).read_text(encoding="utf-8"))
            if isinstance(prepared, dict):
                rows, explicit_tokens = split_token_rows(prepared["rows"])
                prepared_tokens = prepared.get("tokens")
            else:
                rows, explicit_tokens = split_token_rows(prepared)
        else:
            parsed_rows = (parse_deck_url(args.source, session, logger)
                           if args.source.startswith(("http://", "https://")) else parse_list(Path(args.source)))
            if not args.selections:
                # Selections are keyed by line number: keep their numbering.
                parsed_rows = printable_rows(parsed_rows)
            rows, explicit_tokens = split_token_rows(parsed_rows)
        selections = json.loads(Path(args.selections).read_text(encoding="utf-8")) if args.selections else {}
        catalog = GathererCatalog(cache, logger)
    except (OSError, requests.RequestException, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    images.mkdir(parents=True, exist_ok=True)
    by_card = selections.get("cards", {}); by_token = selections.get("tokens", {})
    by_face = selections.get("faces", {}); by_token_face = selections.get("token_faces", {})
    by_card_copies = selections.get("card_copies", {})
    by_token_copies = selections.get("token_copies", {})
    token_quantities = selections.get("token_quantities", {})
    saved_printings = {
        str(card_id): card for card_id, card in (selections.get("printings") or {}).items()
        if isinstance(card, dict) and str(card.get("id")) == str(card_id)
        and card.get("lang") in {"fr", "en"} and has_printable_image(card)
    }
    related, seen = explicit_tokens, set()
    input_line_count = len(rows)
    def on_gatherer_progress(done: int, total: int, name: str) -> None:
        print(f"[RECHERCHE {done}/{total}] {name}", flush=True)

    def use_saved_printings(copy_ids) -> bool:
        return isinstance(copy_ids, list) and bool(copy_ids) and all(
            isinstance(card_id, str) and card_id in saved_printings for card_id in copy_ids
        )

    lookup_names = [
        row["input_name"] for index, row in enumerate(rows)
        if not use_saved_printings(
            by_card_copies.get(str(index), [by_card.get(str(index))])
        )
    ]
    if lookup_names:
        lookup_total = len({norm(name) for name in lookup_names})
        print(f"[RECHERCHE 0/{lookup_total}] Éditions à compléter.", flush=True)
    gatherer_results, gatherer_errors = (
        catalog.prefetch_printings(lookup_names, on_gatherer_progress) if lookup_names else ({}, {})
    )

    resolved_printings = {}

    def resolve_selected_printing(selected_id, printings):
        if not selected_id:
            return None
        selected_id = str(selected_id)
        if selected_id in resolved_printings:
            return resolved_printings[selected_id]
        selected = saved_printings.get(selected_id) or next(
            (card for card in printings if str(card.get("id", "")) == selected_id), None
        )
        if not selected:
            selected = scryfall_card_by_id(selected_id, cache, session, logger)
        if selected and selected.get("lang") in {"fr", "en"}:
            resolved_printings[selected_id] = selected
            return selected
        return None

    for index, row in enumerate(rows, 1):
        print(f"[CARTE {index}/{len(rows)}] {row['input_name']}", flush=True)
        search_key = norm(row["input_name"])
        all_gatherer_prints = gatherer_results.get(search_key, [])
        gatherer_error = gatherer_errors.get(search_key)
        if gatherer_error:
            logger.write(f"[AVERTISSEMENT] Gatherer indisponible pour « {row['input_name']} »; essai Scryfall. ({gatherer_error})")
        quantity = max(1, int(row.get("quantity", 1)))
        row_key = str(index - 1)
        requested_copy_ids = by_card_copies.get(row_key)
        warning = ""
        if requested_copy_ids is not None:
            if (not isinstance(requested_copy_ids, list)
                    or len(requested_copy_ids) != quantity):
                requested_copy_ids = []
                warning = f"Nombre de choix d’édition invalide pour {quantity} exemplaire(s)."
        else:
            selected_id = by_card.get(row_key)
            chosen = resolve_selected_printing(selected_id, all_gatherer_prints)
            if not chosen:
                candidates = [card for card in all_gatherer_prints
                              if card.get("lang") in allowed_languages]
                search_name = next((card.get("oracleName") for card in candidates
                                    if card.get("oracleName")), row["input_name"])
                for language in allowed_languages - {
                    card.get("lang") for card in candidates if has_printable_image(card)
                }:
                    candidates.extend(scryfall_printings_for_name(
                        search_name, language, cache, session, logger
                    ))
                chosen, warning = choose_from_printings(candidates)
                if not chosen and allowed_languages != {"fr", "en"}:
                    for language in {"fr", "en"} - allowed_languages:
                        alternatives = [
                            card for card in all_gatherer_prints if card.get("lang") == language
                        ]
                        alternatives.extend(scryfall_printings_for_name(
                            search_name, language, cache, session, logger
                        ))
                        chosen, warning = choose_from_printings(alternatives)
                        if chosen:
                            warning = "Aucun visuel dans la langue demandée; impression FR/EN utilisée en secours."
            chosen_id = chosen.get("id") if chosen else None
            if chosen_id:
                resolved_printings[str(chosen_id)] = chosen
            requested_copy_ids = [chosen_id] * quantity

        copy_image_files = []
        chosen_cards = []
        copy_errors = []
        face_selection = by_face.get(row_key, "both")
        for copy_number, copy_id in enumerate(requested_copy_ids, 1):
            chosen = resolve_selected_printing(copy_id, all_gatherer_prints)
            chosen_cards.append(chosen)
            if not chosen:
                copy_image_files.append([])
                copy_errors.append(f"édition introuvable pour l’exemplaire {copy_number}")
                continue
            files, error = download_card(
                chosen, images, session, logger=logger, cache_dir=cache,
                face_selection=face_selection, pacer=image_pacer,
            )
            copy_image_files.append(files)
            if error:
                copy_errors.append(f"exemplaire {copy_number} : {error}")
            oracle = chosen.get("oracle_id")
            identity = oracle or norm(chosen.get("name") or row["input_name"])
            if args.include_tokens and prepared_tokens is None and identity not in seen:
                related.extend(related_token_refs(catalog, chosen, all_gatherer_prints).values())
                seen.add(identity)

        chosen = next((card for card in chosen_cards if card), None)
        row.update({"canonical_name": "", "lang": "", "set": "", "collector_number": "",
                    "image_dimensions": "", "effective_dpi": "", "image_files": [],
                    "copy_image_files": copy_image_files, "warning": warning})
        if chosen:
            row.update({"canonical_name": chosen.get("name", ""), "lang": chosen.get("lang", ""),
                        "set": chosen.get("set", ""),
                        "collector_number": chosen.get("collector_number", ""),
                        "gatherer_uri": chosen.get("gatherer_uri", ""),
                        "image_source": "Scryfall" if chosen.get("scryfall_uri") else "Gatherer",
                        "scryfall_uri": chosen.get("scryfall_uri", "")})
        first_image_set = next((files for files in copy_image_files if files), [])
        row["image_files"] = first_image_set
        if first_image_set:
            dimensions = []
            dpis = []
            for filename in first_image_set:
                with Image.open(images / filename) as image:
                    dimensions.append(f"{image.width}x{image.height}")
                    dpis.append(min(image.width/(63.5/25.4), image.height/(88.9/25.4)))
            row["image_dimensions"] = "; ".join(dimensions)
            row["effective_dpi"] = round(min(dpis), 1)
        if copy_errors:
            row["warning"] = (row["warning"] + "; " if row["warning"] else "") + "; ".join(copy_errors)
        if not first_image_set and not row["warning"]:
            row["warning"] = "Image indisponible; cette carte ne sera pas omise silencieusement."
    token_rows = []
    refs = []
    if args.include_tokens:
        print("[EXPORT] Vérification des références des jetons…", flush=True)
        refs = (prepared_tokens if prepared_tokens is not None else resolve_token_refs(
            related, lambda card_id: scryfall_card_by_id(card_id, cache, session, logger)))
        print(f"[TOKENS] {len(refs)} token(s) identifié(s) pour le deck.", flush=True)
    for token_no, ref in enumerate(refs, 1):
        print(f"[TOKEN {token_no}/{len(refs)}] {ref['name']}", flush=True)
        oracle_id = ref.get("oracle_id", "")
        token_key = token_selection_key(ref)
        quantity = token_quantities.get(token_key, ref.get("quantity", 1))
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            quantity = 1
        quantity = min(99, max(1, quantity))
        selected_token_id = by_token.get(oracle_id) or by_token.get(token_key)
        token_copy_ids = by_token_copies.get(token_key)
        if token_copy_ids is not None and (
            not isinstance(token_copy_ids, list) or len(token_copy_ids) != quantity
        ):
            token_copy_ids = []
            token_selection_error = f"Nombre de choix d’édition invalide pour {quantity} token(s)."
        else:
            token_selection_error = ""
        candidates = []
        if not use_saved_printings(
            token_copy_ids if token_copy_ids is not None else [selected_token_id]
        ):
            candidates = catalog.printings_for_oracle(oracle_id)
            if not candidates and ref.get("name"):
                try:
                    candidates = catalog.printings_for_name(ref["name"])
                except requests.RequestException as exc:
                    logger.write(
                        f"[AVERTISSEMENT TOKEN] Gatherer indisponible pour {ref['name']} : {exc}"
                    )
            candidates = [card for card in candidates if gatherer_token_matches(card, ref)]
        initial_token_id = token_copy_ids[0] if token_copy_ids else selected_token_id
        token = resolve_selected_printing(initial_token_id, candidates)
        # A GUI-selected FR/EN fallback remains valid through PDF generation.
        if token and not gatherer_token_matches(token, ref):
            token = None
        if token and token.get("lang") not in allowed_languages:
            # A selected alternative is intentionally allowed only for FR/EN.
            token = token if token.get("lang") in {"fr", "en"} else None
        if not token:
            name = ref["name"]
            exact = ref.get("printing")
            if not exact and ref.get("scryfall_id"):
                exact = scryfall_card_by_id(ref["scryfall_id"], cache, session, logger)
            if exact and is_scryfall_token_printing(exact) and has_printable_image(exact):
                candidates.append(exact)
                token_oracle = exact.get("oracle_id")
            else:
                token_oracle = None
            for languages in (allowed_languages, {"en", "fr"} - allowed_languages):
                for language in sorted(languages - {
                    card.get("lang") for card in candidates if has_printable_image(card)
                }):
                    candidates.extend(scryfall_printings_for_name(
                        name, language, cache, session, logger, oracle_id=token_oracle, tokens_only=True))
                # Check the usual providers first, even when Wizards only has
                # a small thumbnail in an otherwise available language.
                local = wizards_printings(ref, candidates, logger)
                token, _ = choose_token_printing([
                    card for card in candidates + local if card.get("lang") in languages])
                if token:
                    candidates.extend(local)
                    break
        token_face_selection = by_token_face.get(oracle_id, "both")
        if token_copy_ids is None:
            token_copy_ids = [token.get("id") if token else None] * quantity
        token_copy_files = []
        token_copy_cards = []
        token_errors = [token_selection_error] if token_selection_error else []
        for copy_number, copy_id in enumerate(token_copy_ids, 1):
            selected = resolve_selected_printing(copy_id, candidates) if copy_id else token
            if token_copy_ids and copy_id and (not selected or not gatherer_token_matches(selected, ref)):
                token_copy_files.append([])
                token_copy_cards.append(None)
                token_errors.append(f"édition introuvable pour le token {copy_number}")
                continue
            selected = selected or token
            token_copy_cards.append(selected)
            files, error = download_card(
                selected, images, session, logger=logger, cache_dir=cache,
                face_selection=token_face_selection, pacer=image_pacer,
            ) if selected and has_image(selected) else (
                [], "Aucune image associée disponible dans les langues sélectionnées."
            )
            token_copy_files.append(files)
            if error:
                token_errors.append(f"token {copy_number} : {error}")
        token = next((card for card in token_copy_cards if card), token)
        files = next((copy_files for copy_files in token_copy_files if copy_files), [])
        error = "; ".join(token_errors)
        name = token.get("name") if token else ref["name"]
        token_rows.append({"name": name, "id": token.get("id") if token else ref.get("id"),
                           "quantity": quantity, "included": bool(files), "warning": error})
        if error:
            print(f"[AVERTISSEMENT TOKEN] {name} : {error}", flush=True)
        rows.append({"quantity": quantity, "input_name": name, "line": 0, "board": "token", "canonical_name": name,
                     "lang":token.get("lang","") if token else "",
                     "set":token.get("set","") if token else "",
                     "collector_number":token.get("collector_number","") if token else "",
                     "image_files":files,"copy_image_files":token_copy_files,"image_dimensions":"","effective_dpi":"",
                     "image_source":image_provider(printing_image_uri(token, 0) or "") if token else "",
                     "scryfall_uri":(token.get("scryfall_uri") or (token.get("_image_fallback") or {}).get("scryfall_uri", "")) if token else "",
                     "warning":error or "Token lié ajouté."})
    missing = sum(
        not row.get("image_files")
        or (row.get("copy_image_files") is not None
            and any(not copy_files for copy_files in row["copy_image_files"]))
        for row in rows
    )
    faces = sum(
        sum(len(copy_files) for copy_files in row["copy_image_files"])
        if row.get("copy_image_files") is not None
        else row["quantity"] * len(row.get("image_files", []))
        for row in rows
    )
    physical_count = sum(int(row["quantity"]) for row in rows)
    pdf_pages = ((physical_count + 8) // 9 * 2 if args.duplex else (faces + 8) // 9) if not missing and not args.no_pdf else 0
    post_total = 4 + pdf_pages + (1 if not args.no_pdf else 0)
    post_done = 0
    print(f"[POST 0/{post_total}] Écriture des rapports de génération…", flush=True)

    (out / "tokens.json").write_text(json.dumps(token_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    post_done += 1
    print(f"[POST {post_done}/{post_total}] tokens.json enregistré ({len(token_rows)} références).", flush=True)
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with (out / "report.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(rows)
    post_done += 1
    print(f"[POST {post_done}/{post_total}] report.csv enregistré ({len(rows)} lignes).", flush=True)
    (out / "report.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    post_done += 1
    print(f"[POST {post_done}/{post_total}] report.json enregistré.", flush=True)
    summary = {"input_lines": input_line_count, "total_copies": sum(row["quantity"] for row in rows),
               "copies_selected_french": sum(row["quantity"] for row in rows if row.get("lang") == "fr"),
               "copies_selected_english": sum(row["quantity"] for row in rows if row.get("lang") == "en"),
               "related_token_types": len(token_rows), "tokens_included": sum(
                   row.get("quantity", 1) for row in rows
                   if row.get("board") == "token" and row.get("image_files")
                   and all(row.get("copy_image_files", []))
               ),
               "lines_without_image": missing, "gatherer_cache": str(catalog.cache),
               "note": "Les visuels proviennent de Gatherer, Scryfall, Wizards ou des images personnalisées sélectionnées."}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    post_done += 1
    print(f"[POST {post_done}/{post_total}] summary.json enregistré.", flush=True)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    if not args.no_pdf:
        if pdf_pages:
            print(f"[PDF] Composition · {faces} faces · {pdf_pages} pages prévues.", flush=True)
        def on_pdf_page(page_index, page_total):
            print(f"[POST {post_done + page_index}/{post_total}] PDF · page {page_index}/{page_total} composée.", flush=True)
            if page_index == page_total:
                print("[PDF] Enregistrement du fichier sur le disque…", flush=True)
        destination = args.pdf_path or out / "deck-a4.pdf"
        destination.parent.mkdir(parents=True, exist_ok=True)
        card_back = None
        if args.duplex:
            needs_back = any(
                len(copy) == 1
                for row in rows
                for copy in (row.get("copy_image_files") or [row["image_files"]] * int(row["quantity"]))
            )
            if needs_back and args.custom_card_back:
                card_back = args.custom_card_back.resolve()
                try:
                    _verify_image_file(card_back)
                except (OSError, ValueError) as exc:
                    print(f"PDF non généré : dos personnalisé indisponible : {exc}", flush=True)
                    return 1
            elif needs_back:
                card_back = (cache / "magic-card-back.png").resolve()
                error = download_image(
                    "https://backs.scryfall.io/png/0/a/0aeebaf5-8c7d-4636-9e82-8c27447861f7.png",
                    card_back, session, logger=logger, purpose="dos Magic", defer_requests=False,
                )
                if error:
                    print(f"PDF non généré : téléchargement du dos Magic impossible : {error}", flush=True)
                    return 1
        pdf, message = build_pdf(rows, images, destination,
                                 progress_callback=on_pdf_page, calibration=args.calibration,
                                 duplex=args.duplex, card_back=card_back)
        print(message, flush=True)
        if pdf:
            print(f"[PDF_PATH] {pdf.resolve()}", flush=True)
        post_done += pdf_pages + 1
        state = "PDF finalisé" if pdf else "Génération PDF terminée sans fichier"
        print(f"[POST {post_done}/{post_total}] {state}.", flush=True)
        if pdf is None:
            return 1
    else:
        print(f"[POST {post_done}/{post_total}] Génération PDF ignorée (--no-pdf).", flush=True)
    return 0


def run_cli() -> int:
    # This entry point runs in the export process. Binary streams still use
    # lossless Flate (or retain the source JPEG); ASCII85 only wraps those bytes.
    previous = rl_config.useA85
    rl_config.useA85 = 0
    try:
        return main()
    finally:
        rl_config.useA85 = previous


# ``from gatherer import *`` (generator.py) would load the lazily imported
# modules at once: they are left out here and generator.py imports them itself.
_LAZY_NAMES = frozenset({
    "ThreadPoolExecutor", "as_completed", "requests", "rl_config", "A4", "canvas", "pdfdoc",
})
__all__ = [name for name in globals() if not name.startswith("_") and name not in _LAZY_NAMES]


if __name__ == "__main__":
    raise SystemExit(run_cli())
