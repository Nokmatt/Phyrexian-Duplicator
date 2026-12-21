"""Direct GUI launches must use the synced Python without touching user data."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from src.app.infra.source_startup import (
    project_python,
    relaunch_in_project_environment,
)


@pytest.mark.parametrize("name", ["python.exe", "pythonw.exe"])
def test_windows_double_click_selects_matching_project_python(
    tmp_path: Path, name: str,
) -> None:
    # Windows may associate .py and .pyw with an older, unrelated interpreter.
    python = tmp_path / ".venv" / "Scripts" / name
    python.parent.mkdir(parents=True)
    python.touch()
    with patch.object(sys, "platform", "win32"):
        assert project_python(tmp_path, tmp_path / "system" / name) == python
        # Already running in .venv: no recursion or second application instance.
        assert project_python(tmp_path, python) is None
        # PyInstaller must never jump to a nearby source environment.
        assert project_python(tmp_path, tmp_path / name, frozen=True) is None


def test_missing_environment_leaves_explicit_python_unchanged(tmp_path: Path) -> None:
    assert project_python(tmp_path, Path(sys.executable)) is None


def test_posix_project_interpreter(tmp_path: Path) -> None:
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.touch()
    with patch.object(sys, "platform", "linux"):
        assert project_python(tmp_path, tmp_path / "system-python") == python


def test_relaunch_preserves_arguments_and_exit_status(tmp_path: Path) -> None:
    # A path containing spaces remains a single argument; shell=False is used.
    python = tmp_path / "project with spaces" / "python.exe"
    with (
        patch("src.app.infra.source_startup.project_python", return_value=python),
        patch.object(sys, "argv", ["gui.py", "--example", "two words"]),
        patch.object(subprocess, "call", return_value=7) as run,
        pytest.raises(SystemExit) as exited,
    ):
        relaunch_in_project_environment(tmp_path)
    assert exited.value.code == 7
    run.assert_called_once_with([
        str(python), str(tmp_path / "gui.py"), "--example", "two words"
    ])


def test_frozen_build_does_not_spawn_source_python(tmp_path: Path) -> None:
    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(subprocess, "call") as run,
    ):
        relaunch_in_project_environment(tmp_path)
    run.assert_not_called()


def test_gui_bootstraps_before_third_party_imports() -> None:
    # Import the real entry point under an interpreter that cannot load its
    # dependencies: it must hand off before even attempting those imports.
    root = Path(__file__).resolve().parents[1]
    script = r"""
import runpy
import sys
from pathlib import Path
from unittest.mock import patch
from src.app.infra import source_startup
root = Path.cwd()
def blocked(event, args):
    if event == 'import' and str(args[0]).split('.')[0] in {
        'requests', 'PIL', 'pydantic', 'tkinter'
    }:
        raise AssertionError('Third-party/UI import before interpreter selection')
sys.addaudithook(blocked)
with patch.object(source_startup, 'project_python', return_value=root / 'python.exe'):
    with patch.object(source_startup.subprocess, 'call', return_value=0) as run:
        try:
            runpy.run_path(str(root / 'gui.py'), run_name='__main__')
        except SystemExit as exc:
            assert exc.code == 0
        else:
            raise AssertionError('GUI continued under the wrong Python')
        run.assert_called_once()
"""
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=root, capture_output=True, text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
