"""Isolation réseau commune à tous les tests, et grand écran virtuel à la demande."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Iterator
from typing import cast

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


# Assez grand pour les fenêtres les plus larges que les tests ouvrent (2048 × 1080).
VIRTUAL_SCREEN = (2560, 1440)
VIRTUAL_TASKBAR = 40


@pytest.fixture
def large_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ouvrir des fenêtres plus grandes que l’écran, comme sur un grand moniteur.

    L’écran des runners GitHub fait 1024 × 768 : Windows y réduit toute fenêtre
    à la taille de l’écran, et l’application cale ses fenêtres sur la zone de
    travail. Les tests qui demandent une taille précise relèvent donc la taille
    maximale de chaque fenêtre et simulent la zone de travail d’un grand écran.
    """
    width, height = VIRTUAL_SCREEN
    for window_class in (tk.Tk, tk.Toplevel):
        original = cast(Callable[..., None], window_class.__init__)

        def roomy_init(
            self: tk.Wm, *args: object, _original: Callable[..., None] = original,
            **options: object,
        ) -> None:
            _original(self, *args, **options)
            self.wm_maxsize(width, height)

        monkeypatch.setattr(window_class, "__init__", roomy_init)

    def work_area(*_args: object, **_options: object) -> tuple[int, int, int, int]:
        return 0, 0, width, height - VIRTUAL_TASKBAR

    import gui  # Seulement ici : les autres tests n’ont pas à charger l’application.

    monkeypatch.setattr(gui, "monitor_work_area", work_area)
