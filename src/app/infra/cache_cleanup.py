"""Remove downloaded card visuals so they are fetched again on demand."""

import os
import re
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
    totals = [0, 0, 0]  # files, freed bytes, failures
    for directory in directories:
        if directory.is_dir() and not _is_link(directory):
            _empty(directory, totals)
    return CleanupResult(files=totals[0], freed_bytes=totals[1], failures=totals[2])


def clear_downloads(directories: Iterable[Path]) -> CleanupResult:
    """In configurable folders, never descend or remove unrelated files."""
    files = freed = failures = 0
    for directory in set(directories):
        if not directory.is_dir() or _is_link(directory):
            continue
        try:
            entries = list(directory.iterdir())
        except OSError:
            failures += 1
            continue
        for path in entries:
            if not re.fullmatch(
                r"[a-f0-9]{64}\.(?:img|png|webp)(?:\.part)?", path.name
            ):
                continue
            try:
                if not _is_link(path) and path.is_file():
                    size = path.stat().st_size
                    path.unlink()
                    freed += size
                    files += 1
            except OSError:
                failures += 1
    return CleanupResult(files, freed, failures)


def directory_size(directories: Iterable[Path]) -> int:
    """Bytes of the files under each directory, without following links."""
    total = 0
    pending = [d for d in directories if d.is_dir() and not _is_link(d)]
    while pending:
        try:
            with os.scandir(pending.pop()) as scan:
                entries = list(scan)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_junction() or entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                else:
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                # Removed or locked meanwhile: it simply does not count.
                continue
    return total


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _empty(directory: Path, totals: list[int]) -> None:
    try:
        with os.scandir(directory) as scan:
            entries = list(scan)
    except OSError:
        totals[2] += 1
        return
    for entry in entries:
        path = Path(entry.path)
        if entry.is_junction() or entry.is_symlink():
            # Remove the link itself, never the files it points to.
            _remove_link(path, totals)
        elif entry.is_dir(follow_symlinks=False):
            _empty(path, totals)
            # A folder that still holds a locked file simply stays.
            try:
                path.rmdir()
            except OSError:
                pass
        else:
            try:
                size = entry.stat(follow_symlinks=False).st_size
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                # Still open elsewhere (antivirus, another process): keep it.
                totals[2] += 1
                continue
            totals[0] += 1
            totals[1] += size


def _remove_link(path: Path, totals: list[int]) -> None:
    try:
        path.unlink()
    except OSError:
        # Junctions and directory symbolic links are removed as directories.
        try:
            path.rmdir()
        except OSError:
            totals[2] += 1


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
