"""Helpers typés pour accéder aux méthodes de l’application historique en test."""


def dynamic_attribute(target: object, name: str) -> object:
    """Lire un attribut par nom pour tester des composants legacy non typés."""
    return getattr(target, name)


def set_dynamic_attribute(target: object, name: str, value: object) -> None:
    """Installer un attribut legacy dynamique dans une fixture de test."""
    setattr(target, name, value)
