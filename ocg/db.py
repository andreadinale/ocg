"""Database bootstrap and connection helpers."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import SCHEMA_VERSION, database_path, state_dir
from .schema import SCHEMA_SQL


def open_database(project_root: Path) -> sqlite3.Connection:
    root = state_dir(project_root)
    root.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(database_path(project_root))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    if schema_requires_reset(connection):
        reset_database(connection)
    connection.executescript(SCHEMA_SQL)
    connection.execute(
        """
        INSERT INTO meta(key, value)
        VALUES('schema_version', ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (str(SCHEMA_VERSION),),
    )
    return connection


def schema_requires_reset(connection: sqlite3.Connection) -> bool:
    meta_exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    ).fetchone()
    if meta_exists is None:
        return False

    row = connection.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()
    if row is None:
        return True
    return row["value"] != str(SCHEMA_VERSION)


def reset_database(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        DROP TABLE IF EXISTS edges;
        DROP TABLE IF EXISTS returns;
        DROP TABLE IF EXISTS parameters;
        DROP TABLE IF EXISTS symbols;
        DROP TABLE IF EXISTS files;
        DROP TABLE IF EXISTS meta;
        """
    )
