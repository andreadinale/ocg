"""Filesystem scan logic.

The scanner is intentionally tiny and conservative: it only walks directories,
skips a fixed set of obvious cache folders, and delegates file type decisions to
the language registry.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from .config import IGNORED_DIR_NAMES
from .model import ScannedFile

if TYPE_CHECKING:
    from .languages.registry import BackendRegistry


def scan_project(project_root: Path, registry: "BackendRegistry") -> dict[str, ScannedFile]:
    files: dict[str, ScannedFile] = {}
    _scan_directory(project_root, project_root, registry, files)
    return files


def _scan_directory(
    project_root: Path,
    current_dir: Path,
    registry: "BackendRegistry",
    files: dict[str, ScannedFile],
) -> None:
    try:
        with os.scandir(current_dir) as entries:
            sorted_entries = sorted(entries, key=lambda entry: entry.name)
    except PermissionError:
        return

    for entry in sorted_entries:
        if entry.is_dir(follow_symlinks=False):
            if entry.name in IGNORED_DIR_NAMES:
                continue
            _scan_directory(project_root, Path(entry.path), registry, files)
            continue

        if not entry.is_file(follow_symlinks=False):
            continue

        relative_path = Path(entry.path).relative_to(project_root).as_posix()
        backend = registry.backend_for_path(relative_path)
        if backend is None:
            continue

        stat = entry.stat(follow_symlinks=False)
        files[relative_path] = ScannedFile(
            path=relative_path,
            absolute_path=str(Path(entry.path)),
            mtime_ns=stat.st_mtime_ns,
            size=stat.st_size,
        )
