"""Project-local configuration paths and scan defaults."""

from __future__ import annotations

from pathlib import Path

STATE_DIRNAME = ".opencode"
GRAPH_DIRNAME = "codegraph"
DB_FILENAME = "index.sqlite"
SCHEMA_VERSION = 2

IGNORED_DIR_NAMES = frozenset(
    {
        STATE_DIRNAME,
        "__pycache__",
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        ".mypy_cache",
        ".pytest_cache",
        "node_modules",
        "vendor",
        "dist",
        "build",
    }
)


def state_dir(project_root: Path) -> Path:
    return project_root / STATE_DIRNAME / GRAPH_DIRNAME


def database_path(project_root: Path) -> Path:
    return state_dir(project_root) / DB_FILENAME


def discover_project_root(start: Path) -> Path:
    p = start.resolve()
    return p.parent if p.is_file() else p
