"""Remove downloaded card visuals so they are fetched again on demand."""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_UNITS = ("Ko", "Mo", "Go")


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """What a cleanup removed and what it had to leave behind."""

    files: int
    freed_bytes: int
    failures: int


def clear_directories(directories: Iterable[Path]) -> CleanupResult:
    """Empty each directory, keeping the directory itself and any locked file."""
    files = freed = failures = 0
    for directory in directories:
        if not directory.is_dir():
            continue
        # Deepest paths first, so folders are already empty when they are removed.
        entries = sorted(
            directory.rglob("*"), key=lambda path: len(path.parts), reverse=True
        )
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink():
                # A folder that still holds a locked file simply stays.
                try:
                    entry.rmdir()
                except OSError:
                    pass
                continue
            try:
                size = entry.lstat().st_size
                entry.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                # Still open elsewhere (antivirus, another process): keep it.
                failures += 1
                continue
            files += 1
            freed += size
    return CleanupResult(files=files, freed_bytes=freed, failures=failures)


def format_size(size: int) -> str:
    """Human-readable French size, e.g. « 3,1 Go »."""
    if size < 1024:
        return f"{size} octets"
    value = size / 1024
    for unit in _UNITS[:-1]:
        if value < 1024:
            return f"{value:.1f} {unit}".replace(".", ",")
        value /= 1024
    return f"{value:.1f} {_UNITS[-1]}".replace(".", ",")
