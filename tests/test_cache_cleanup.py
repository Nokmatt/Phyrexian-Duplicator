from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

import gui
from src.app.infra import cache_cleanup
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]


def test_clear_directories_empties_visuals_but_keeps_folders(tmp_path: Path) -> None:
    """Les visuels sont supprimés, les dossiers restent prêts pour la suite."""
    previews, images = tmp_path / "previews", tmp_path / "images"
    (previews / "nested").mkdir(parents=True)
    images.mkdir()
    (previews / "a.img").write_bytes(b"x" * 10)
    (previews / "nested" / "b.img.part").write_bytes(b"x" * 5)
    (images / "card.png").write_bytes(b"x" * 100)
    metadata = tmp_path / "scryfall.json"
    metadata.write_text("{}", encoding="utf-8")

    result = cache_cleanup.clear_directories((previews, images, tmp_path / "missing"))

    assert result == cache_cleanup.CleanupResult(files=3, freed_bytes=115, failures=0)
    assert previews.is_dir() and not any(previews.iterdir())
    assert images.is_dir() and not any(images.iterdir())
    assert metadata.is_file()


def test_locked_file_is_kept_and_reported(tmp_path: Path) -> None:
    """Un fichier verrouillé n’interrompt pas le nettoyage du reste."""
    (tmp_path / "locked.png").write_bytes(b"x")
    (tmp_path / "free.png").write_bytes(b"xy")
    real_unlink = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path.name == "locked.png":
            raise PermissionError("in use")
        real_unlink(path, missing_ok=missing_ok)

    with patch.object(Path, "unlink", unlink):
        result = cache_cleanup.clear_directories((tmp_path,))

    assert result == cache_cleanup.CleanupResult(files=1, freed_bytes=2, failures=1)
    assert (tmp_path / "locked.png").is_file()


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (512, "512 octets"),
        (2048, "2,0 Ko"),
        (5 * 1024**2, "5,0 Mo"),
        (3 * 1024**3, "3,0 Go"),
    ],
)
def test_format_size_is_french(size: int, text: str) -> None:
    assert cache_cleanup.format_size(size) == text


def _drain_events(app: gui.DeckPrintApp) -> None:
    poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
    for _ in range(200):
        if not app.clearing_cache:
            return
        poll()
        time.sleep(0.01)
    raise AssertionError("le nettoyage du cache n’a pas terminé")


def test_clear_cache_button_removes_previews_and_images(tmp_path: Path) -> None:
    """Le bouton vide le cache des visuels et les images après confirmation."""
    previews, images = tmp_path / "cache" / "previews", tmp_path / "images"
    previews.mkdir(parents=True)
    images.mkdir()
    (previews / "a.img").write_bytes(b"x")
    (images / "b.png").write_bytes(b"x")
    with (
        patch.object(gui, "PREVIEW_DIR", previews),
        patch.object(gui, "IMAGES_DIR", images),
        patch.object(gui.messagebox, "askyesno", return_value=True) as confirm,
        _hidden_app() as app,
    ):
        app.clear_cache_button.invoke()
        _drain_events(app)

        confirm.assert_called_once()
        assert not any(previews.iterdir()) and not any(images.iterdir())
        assert app.status.get().startswith("Cache supprimé : 2 fichiers")
        assert str(app.clear_cache_button.cget("state")) == "normal"


def test_clear_cache_needs_confirmation_and_an_idle_app(tmp_path: Path) -> None:
    """Rien n’est supprimé sans confirmation ni pendant un traitement."""
    (tmp_path / "a.img").write_bytes(b"x")
    with (
        patch.object(gui, "PREVIEW_DIR", tmp_path),
        patch.object(gui, "IMAGES_DIR", tmp_path),
        _hidden_app() as app,
    ):
        with patch.object(gui.messagebox, "askyesno", return_value=False):
            app.clear_cache_button.invoke()
        start = cast(Callable[..., None], dynamic_attribute(app, "_start_progress"))
        start("Préparation…", phase="Préparation")
        with (
            patch.object(gui.messagebox, "showinfo") as busy,
            patch.object(gui.messagebox, "askyesno") as confirm,
        ):
            app.clear_cache_button.invoke()

        busy.assert_called_once()
        confirm.assert_not_called()
        assert (tmp_path / "a.img").is_file()
