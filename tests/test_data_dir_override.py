"""PHYREXIAN_DATA_DIR moves every user folder; without it nothing changes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Read the paths in a fresh interpreter: gui computes them when imported.
PROBE = """
import json
from unittest.mock import patch
import gui
with patch.object(gui, "user_downloads_path", return_value=gui.Path("DOWNLOADS")):
    downloads = str(
        gui.DATA_DIR_OVERRIDE / "downloads" if gui.DATA_DIR_OVERRIDE is not None
        else gui.user_downloads_path()
    )
print(json.dumps({
    "work": str(gui.WORK_DIR),
    "cache": str(gui.CACHE_DIR),
    "previews": str(gui.PREVIEW_DIR),
    "decks": str(gui.DeckPrintApp._default_decks_directory(None)),
    "downloads": downloads,
    "base": str(gui.BASE_DIR),
}))
"""


def _paths(data_dir: Path | None, cwd: Path = ROOT) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PHYREXIAN_DATA_DIR", None)
    # Import gui from the repository even when the probe runs elsewhere.
    paths = (str(ROOT), env.get("PYTHONPATH"))
    env["PYTHONPATH"] = os.pathsep.join(path for path in paths if path)
    if data_dir is not None:
        env["PHYREXIAN_DATA_DIR"] = str(data_dir)
    completed = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_data_dir_override_moves_work_decks_and_downloads(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert Path(paths["work"]) == tmp_path / "output"
    assert Path(paths["cache"]) == tmp_path / "output" / "cache"
    assert Path(paths["previews"]) == tmp_path / "output" / "cache" / "previews"
    assert Path(paths["decks"]) == tmp_path / "decks"
    assert (tmp_path / "decks").is_dir()
    assert Path(paths["downloads"]) == tmp_path / "downloads"


def test_without_override_the_source_tree_keeps_its_output_folder() -> None:
    paths = _paths(None)
    base = Path(paths["base"])
    assert Path(paths["work"]) == base / "output"
    assert Path(paths["decks"]) == base / "decks"
    assert paths["downloads"] == "DOWNLOADS"


def test_relative_override_is_resolved_from_the_launch_folder(tmp_path: Path) -> None:
    # The PDF generator runs from the source folder: paths must not stay relative.
    paths = _paths(Path("bench-data"), cwd=tmp_path)
    assert Path(paths["work"]) == tmp_path.resolve() / "bench-data" / "output"
    assert Path(paths["decks"]) == tmp_path.resolve() / "bench-data" / "decks"
