"""Select the synced interpreter for the source GUI, using only the stdlib."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def project_python(
    root: Path, executable: Path, *, frozen: bool = False,
) -> Path | None:
    """Keep standalone builds and the active project interpreter untouched."""
    if frozen:
        return None
    # Preserve windowless double-click launches on Windows.
    name = "pythonw.exe" if executable.name.lower() == "pythonw.exe" else "python.exe"
    candidate = root / ".venv" / "Scripts" / name
    if sys.platform != "win32":
        candidate = root / ".venv" / "bin" / "python"
    if candidate.is_file() and candidate.resolve() != executable.resolve():
        return candidate
    return None


def relaunch_in_project_environment(root: Path) -> None:
    """Forward arguments and the exit status; never install or change Python."""
    interpreter = project_python(
        root, Path(sys.executable), frozen=bool(getattr(sys, "frozen", False))
    )
    if interpreter is not None:
        raise SystemExit(subprocess.call([
            str(interpreter), str(root / "gui.py"), *sys.argv[1:]
        ]))
