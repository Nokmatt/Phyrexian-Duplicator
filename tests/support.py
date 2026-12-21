"""Helpers typés pour accéder aux méthodes de l’application historique en test."""

from __future__ import annotations

from collections.abc import Mapping
from tkinter import ttk
from typing import cast


def dynamic_attribute(target: object, name: str) -> object:
    """Lire un attribut par nom pour tester des composants legacy non typés."""
    return getattr(target, name)


def set_dynamic_attribute(target: object, name: str, value: object) -> None:
    """Installer un attribut legacy dynamique dans une fixture de test."""
    setattr(target, name, value)


def click_card_image(item: Mapping[str, object]) -> None:
    """Cliquer l’image d’une carte de l’aperçu : cela ouvre la fenêtre des éditions."""
    images = cast(list[ttk.Label], item["image_widgets"])
    images[0].event_generate("<Button-1>")
