"""JSON over HTTP with a disk cache, a polite pace and bounded retries."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests

RETRYABLE = {429, 500, 502, 503, 504}
USER_AGENT = "PhyrexianDuplicator/1.0 (desktop deck analysis)"


class SourceUnavailable(RuntimeError):
    """A source could not answer; the message is shown to the user."""


class CachedJsonClient:
    """Fetch JSON documents once per ``ttl``, at most one request per ``interval``."""

    def __init__(
        self,
        session: requests.Session,
        cache_dir: Path,
        *,
        label: str,
        interval: float,
        ttl_seconds: float,
        timeout: float = 20.0,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.session = session
        self.cache_dir = cache_dir
        self.label = label
        self.interval = interval
        self.ttl = ttl_seconds
        self.timeout = timeout
        self.attempts = attempts
        self.sleep = sleep
        self._lock = threading.Lock()
        self._last = 0.0

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def cached(self, key: str) -> object | None:
        path = self._path(key)
        try:
            if time.time() - path.stat().st_mtime > self.ttl:
                return None
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def store(self, key: str, value: object) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent, suffix=".part", delete=False
            ) as stream:
                temporary = Path(stream.name)
                json.dump(value, stream, ensure_ascii=False)
            os.replace(temporary, path)
        except OSError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _wait_turn(self) -> None:
        with self._lock:
            delay = self._last + self.interval - time.monotonic()
            if delay > 0:
                self.sleep(delay)
            self._last = time.monotonic()

    def request(
        self,
        method: str,
        url: str,
        *,
        key: str | None,
        payload: object = None,
    ) -> object | None:
        """The JSON answer, or None when the resource does not exist.

        With a ``key``, a fresh cached answer is returned without a request and
        a new answer is cached.
        """
        cached = self.cached(key) if key is not None else None
        if cached is not None:
            return cached
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        for attempt in range(1, self.attempts + 1):
            self._wait_turn()
            try:
                response = self.session.request(
                    method,
                    url,
                    data=None if payload is None else json.dumps(payload),
                    headers=headers,
                    timeout=self.timeout,
                )
            except requests.RequestException as error:
                raise SourceUnavailable(
                    f"{self.label} injoignable : {error}"
                ) from error
            if response.status_code == 404:
                return None
            if response.status_code in RETRYABLE and attempt < self.attempts:
                retry = response.headers.get("Retry-After", "")
                self.sleep(float(retry) if retry.isdigit() else 2.0 * attempt)
                continue
            if response.status_code >= 400:
                raise SourceUnavailable(
                    f"{self.label} a répondu {response.status_code}."
                )
            try:
                value: object = response.json()
            except ValueError as error:
                raise SourceUnavailable(f"{self.label} : réponse illisible.") from error
            if key is not None:
                self.store(key, value)
            return value
        raise SourceUnavailable(f"{self.label} : trop de tentatives.")
