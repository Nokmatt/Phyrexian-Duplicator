# PyInstaller build of the standalone Windows executable.
# Build from the repository root:  uv run --group build pyinstaller packaging/phyrexian-duplicator.spec
from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821 - provided by PyInstaller

analysis = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "phyrexian_duplicator.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "assets"), "assets")],
    # The legacy Tk application does not use the future Qt/Pydantic stack.
    excludes=["PySide6", "shiboken6", "pydantic", "pytest", "pytestqt"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="Phyrexian-Duplicator",
    icon=str(ROOT / "assets" / "phyrexian-duplicator-red.ico"),
    # The GUI reads progress and the final PDF path from its child process.
    console=True,
    hide_console="hide-early",
    upx=False,
    version=None,
)
