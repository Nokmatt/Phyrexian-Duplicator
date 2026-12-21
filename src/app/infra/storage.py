"""User-selected storage locations. Keep the settings file at a stable address."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast

LABELS = {
    "session": "Reprise du dernier deck",
    "decks": "Decks enregistrés",
    "downloads": "Export PDF",
    "work": "Travail et rapports",
    "assets": "Visuels personnalisés",
    "cache": "Cache, index et journal",
    "previews": "Aperçus et couvertures",
    "images": "Images d’impression",
    "gatherer": "Données Gatherer",
    "scryfall": "Données Scryfall",
}


def locations(defaults: dict[str, Path], choices: dict[str, Path]) -> dict[str, Path]:
    """Unpinned children follow their parent when a folder changes."""
    paths = defaults | choices
    paths.setdefault("cache", paths["work"] / "cache")
    paths.setdefault("assets", paths["work"] / "custom-assets")
    paths.setdefault("images", paths["work"] / "images")
    for key in ("previews", "gatherer", "scryfall"):
        paths.setdefault(key, paths["cache"] / key)
    return paths


def check_layout(paths: dict[str, Path]) -> None:
    """Never allow a storage destination inside a purgeable cache."""
    resolved = {key: value.resolve() for key, value in paths.items()}
    for key in ("images", "previews"):
        cache = resolved[key]
        if cache.parent == cache or cache.name.casefold().endswith("_assets"):
            raise ValueError(f"Choisis un dossier dédié pour « {LABELS[key]} ».")
        for other, path in resolved.items():
            if other != key and path.is_relative_to(cache):
                raise ValueError(
                    f"Le dossier « {LABELS[other]} » ne peut pas se trouver "
                    f"dans « {LABELS[key]} ». Choisis un dossier distinct."
                )


def _validate(choices: dict[str, Path]) -> None:
    for key, path in choices.items():
        if key not in LABELS or not path.is_absolute() or "\0" in str(path):
            raise ValueError(f"Chemin incorrect pour {key}")


def load(file: Path) -> dict[str, Path]:
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Format des dossiers invalide")
    values = cast(dict[str, object], raw)
    if not all(isinstance(v, str) for v in values.values()):
        raise ValueError("Format des dossiers invalide")
    choices = {k: Path(v) for k, v in cast(dict[str, str], values).items()}
    _validate(choices)
    return choices


def save(file: Path, choices: dict[str, Path], changed: str) -> None:
    """Probe only the selected destination, then replace the JSON atomically."""
    _validate(choices)
    if changed in choices:
        folder = choices[changed]
        folder.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=folder):
            pass
    file.parent.mkdir(parents=True, exist_ok=True)
    data = {k: str(v) for k, v in choices.items()}
    with NamedTemporaryFile(dir=file.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temp.replace(file)
    finally:
        temp.unlink(missing_ok=True)
