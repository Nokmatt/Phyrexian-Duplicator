"""Isolation réseau commune à tous les tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import requests


def _offline_send(
    session: requests.Session, request: requests.PreparedRequest, **_options: object
) -> requests.Response:
    """Répondre 404 tout de suite : aucune connexion et aucune attente de reprise."""
    response = requests.Response()
    response.status_code = 404
    response.reason = "Network disabled in tests"
    response.url = request.url or ""
    response.request = request
    return response


@pytest.fixture(autouse=True)
def offline_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Les tests ne doivent jamais dépendre du réseau ni attendre ses reprises."""
    monkeypatch.setattr(requests.Session, "send", _offline_send)
    yield
