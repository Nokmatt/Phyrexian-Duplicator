from __future__ import annotations

import subprocess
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


@pytest.mark.skipif(gui.sys.platform != "win32", reason="Jonction NTFS.")
def test_a_junction_in_the_cache_is_removed_without_emptying_its_target(
    tmp_path: Path,
) -> None:
    """Une jonction vers un autre dossier ne fait pas supprimer ses fichiers."""
    cache, outside = tmp_path / "cache", tmp_path / "outside"
    cache.mkdir()
    outside.mkdir()
    (outside / "keep.txt").write_text("garder", encoding="utf-8")
    (cache / "a.img").write_bytes(b"x")
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(cache / "link"), str(outside)],
        capture_output=True,
        check=False,
    )
    if created.returncode != 0:
        pytest.skip("Création de jonction impossible ici.")

    result = cache_cleanup.clear_directories((cache,))

    assert (outside / "keep.txt").is_file()
    assert not any(cache.iterdir())
    assert result.files == 1


def test_a_failed_cleanup_gives_the_button_back(tmp_path: Path) -> None:
    with (
        patch.object(gui, "PREVIEW_DIR", tmp_path),
        patch.object(gui, "IMAGES_DIR", tmp_path),
        patch.object(gui.messagebox, "askyesno", return_value=True),
        patch.object(
            cache_cleanup, "clear_directories", side_effect=RuntimeError("boom")
        ),
        _hidden_app() as app,
    ):
        app.clear_cache_button.invoke()
        _drain_events(app)
        assert str(app.clear_cache_button.cget("state")) == "normal"
        assert "boom" in app.status.get()


def test_preparing_or_exporting_waits_for_the_cache_cleanup() -> None:
    with _hidden_app() as app:
        app.clearing_cache = True
        with patch.object(gui.DeckPrintApp, "_start_preparation") as start:
            app.deck_text.insert("1.0", "1 Forest")
            app.prepare()
        start.assert_not_called()
        app.generate()
        assert app.status.get() == "Attends la fin de la suppression du cache."
        with patch.object(gui.filedialog, "askopenfilename") as browse:
            browse_session = cast(
                Callable[[], None], dynamic_attribute(app, "_browse_session")
            )
            browse_session()
        browse.assert_not_called()
        app.clearing_cache = False


def test_directory_size_adds_nested_files_and_skips_missing_folders(
    tmp_path: Path,
) -> None:
    previews, images = tmp_path / "previews", tmp_path / "images"
    (previews / "nested").mkdir(parents=True)
    images.mkdir()
    (previews / "a.img").write_bytes(b"x" * 10)
    (previews / "nested" / "b.img").write_bytes(b"x" * 5)
    (images / "card.png").write_bytes(b"x" * 100)
    folders = (previews, images, tmp_path / "missing")
    assert cache_cleanup.directory_size(folders) == 115


def _wait_for_cache_size(app: gui.DeckPrintApp, text: str) -> None:
    poll = cast(Callable[[], None], dynamic_attribute(app, "_poll_events"))
    for _ in range(300):
        poll()
        if app.cache_size_label.cget("text") == text:
            return
        time.sleep(0.01)
    raise AssertionError(f"taille affichée : {app.cache_size_label.cget('text')!r}")


def test_cache_size_shows_beside_the_trash_button_and_follows_a_cleanup(
    tmp_path: Path,
) -> None:
    previews, images = tmp_path / "cache" / "previews", tmp_path / "images"
    previews.mkdir(parents=True)
    images.mkdir()
    (previews / "a.img").write_bytes(b"x" * 3 * 1024 * 1024)
    (images / "b.png").write_bytes(b"x" * 1024 * 1024)
    with (
        patch.object(gui, "PREVIEW_DIR", previews),
        patch.object(gui, "IMAGES_DIR", images),
        patch.object(gui.messagebox, "askyesno", return_value=True),
        _hidden_app() as app,
    ):
        _wait_for_cache_size(app, "4,0 Mo")
        label = app.cache_size_label
        assert label.winfo_parent() == app.clear_cache_button.winfo_parent()
        column = int(label.grid_info()["column"])
        assert column == int(app.clear_cache_button.grid_info()["column"]) + 1
        app.clear_cache_button.invoke()
        _drain_events(app)
        _wait_for_cache_size(app, "0 octets")
