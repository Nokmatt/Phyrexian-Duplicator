"""Empty, temporary user folders for each benchmark run.

``gui`` reads ``PHYREXIAN_DATA_DIR`` when it is imported, so :func:`isolate`
must run before the first ``import gui`` of the process.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DATA_DIR_ENV = "PHYREXIAN_DATA_DIR"


@dataclass(frozen=True, slots=True)
class Isolation:
    root: Path

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def downloads(self) -> Path:
        return self.data_dir / "downloads"

    def reset(self) -> None:
        """Empty the data folder: caches, previews, images, decks, PDFs."""
        if self.data_dir.exists():
            shutil.rmtree(self.data_dir, ignore_errors=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def remove(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def isolate(existing: Path | None = None) -> Isolation:
    """Point the application at a new empty data folder (or ``existing``)."""
    if "gui" in sys.modules and os.environ.get(DATA_DIR_ENV) is None:
        raise RuntimeError("gui was imported before the benchmark isolated its data")
    root = existing or Path(tempfile.mkdtemp(prefix="phyrexian-bench-"))
    isolation = Isolation(root)
    isolation.reset()
    os.environ[DATA_DIR_ENV] = str(isolation.data_dir)
    return isolation
