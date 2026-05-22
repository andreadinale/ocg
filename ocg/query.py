"""Query helpers for the SQLite graph."""

from __future__ import annotations

import sqlite3
from collections import deque

from .model import ProjectIndex, SymbolInfo


def load_project_index(connection: sqlite3.Connection) -> ProjectIndex:
    rows = connection.execute(
        """
        SELECT
            s.key,
            s.full_name,
            s.module,
            s.qualname,
            s.display_name,
            s.kind,
            s.parent_key,
            f.path,
            s.line,
            s.column,
            COALESCE(r.annotation, '') AS return_annotation
        FROM symbols AS s
        JOIN files AS f ON f.id = s.file_id
        LEFT JOIN returns AS r ON r.symbol_key = s.key
        ORDER BY s.full_name
        """
    ).fetchall()
    return ProjectIndex([_symbol_from_row(row) for row in rows])


def search_symbols(connection: sqlite3.Connection, query: str) -> list[SymbolInfo]:
    exact_rows = connection.execute(
        """
        SELECT
            s.key,
            s.full_name,
            s.module,
            s.qualname,
            s.display_name,
            s.kind,
            s.parent_key,
            f.path,
            s.line,
            s.column,
            COALESCE(r.annotation, '') AS return_annotation
        FROM symbols AS s
        JOIN files AS f ON f.id = s.file_id
        LEFT JOIN returns AS r ON r.symbol_key = s.key
        WHERE s.key = ? OR s.full_name = ? OR s.display_name = ? OR s.qualname = ?
        ORDER BY s.kind, s.full_name
        """,
        (query, query, query, query),
    ).fetchall()
    if exact_rows:
        return [_symbol_from_row(row) for row in exact_rows]

    wildcard = f"%{query}%"
    rows = connection.execute(
        """
        SELECT
            s.key,
            s.full_name,
            s.module,
            s.qualname,
            s.display_name,
            s.kind,
            s.parent_key,
            f.path,
            s.line,
            s.column,
            COALESCE(r.annotation, '') AS return_annotation
        FROM symbols AS s
        JOIN files AS f ON f.id = s.file_id
        LEFT JOIN returns AS r ON r.symbol_key = s.key
        WHERE s.key LIKE ? OR s.full_name LIKE ? OR s.display_name LIKE ? OR s.qualname LIKE ?
        ORDER BY s.kind, s.full_name
        """,
        (wildcard, wildcard, wildcard, wildcard),
    ).fetchall()
    return [_symbol_from_row(row) for row in rows]


def resolve_symbol(connection: sqlite3.Connection, query: str) -> SymbolInfo:
    matches = search_symbols(connection, query)
    if not matches:
        raise LookupError(f"symbol not found: {query}")
    if len(matches) > 1:
        raise ValueError(query)
    return matches[0]


def fetch_parameters(connection: sqlite3.Connection, symbol_key: str) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT position, name, kind, annotation, has_default
        FROM parameters
        WHERE symbol_key = ?
        ORDER BY position
        """,
        (symbol_key,),
    ).fetchall()


def fetch_return(connection: sqlite3.Connection, symbol_key: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT annotation, source FROM returns WHERE symbol_key = ?",
        (symbol_key,),
    ).fetchone()


def fetch_callers(connection: sqlite3.Connection, symbol_key: str) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT
            e.kind,
            e.line,
            e.column,
            e.confidence,
            e.source_key,
            s.full_name AS source_full_name,
            s.path AS source_path,
            s.kind AS source_kind
        FROM edges AS e
        JOIN (
            SELECT
                symbols.key,
                symbols.full_name,
                symbols.kind,
                files.path
            FROM symbols
            JOIN files ON files.id = symbols.file_id
        ) AS s ON s.key = e.source_key
        WHERE e.target_key = ? AND e.kind IN ('CALLS', 'USES', 'IMPORTS', 'INHERITS')
        ORDER BY s.full_name, e.line, e.column
        """,
        (symbol_key,),
    ).fetchall()


def fetch_callees(connection: sqlite3.Connection, symbol_key: str) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT
            e.kind,
            e.line,
            e.column,
            e.confidence,
            e.target_key,
            e.target_display,
            e.is_external,
            t.full_name AS target_full_name,
            t.kind AS target_kind,
            t.path AS target_path
        FROM edges AS e
        LEFT JOIN (
            SELECT
                symbols.key,
                symbols.full_name,
                symbols.kind,
                files.path
            FROM symbols
            JOIN files ON files.id = symbols.file_id
        ) AS t ON t.key = e.target_key
        WHERE e.source_key = ? AND e.kind = 'CALLS'
        ORDER BY e.line, e.column
        """,
        (symbol_key,),
    ).fetchall()


def compute_impact(connection: sqlite3.Connection, root_key: str) -> list[tuple[int, SymbolInfo, str]]:
    symbols = load_project_index(connection)
    reverse_edges: dict[str, list[tuple[str, str]]] = {}

    for row in connection.execute(
        "SELECT source_key, target_key, kind FROM edges WHERE target_key IS NOT NULL"
    ).fetchall():
        reverse_edges.setdefault(row["target_key"], []).append((row["source_key"], row["kind"]))

    queue: deque[tuple[str, int]] = deque([(root_key, 0)])
    visited = {root_key}
    parent: dict[str, tuple[str, str]] = {}

    while queue:
        current_key, depth = queue.popleft()
        for source_key, edge_kind in reverse_edges.get(current_key, []):
            if source_key in visited:
                continue
            visited.add(source_key)
            parent[source_key] = (current_key, edge_kind)
            queue.append((source_key, depth + 1))

    results: list[tuple[int, SymbolInfo, str]] = []
    for key in visited:
        if key == root_key:
            continue
        symbol = symbols.get(key)
        if symbol is None:
            continue
        path = build_impact_path(key, root_key, parent, symbols)
        depth = path.count("->")
        results.append((depth, symbol, path))

    results.sort(key=lambda item: (item[0], item[1].full_name))
    return results


def build_impact_path(
    current_key: str,
    root_key: str,
    parent: dict[str, tuple[str, str]],
    symbols: ProjectIndex,
) -> str:
    parts: list[str] = []
    pointer = current_key

    while pointer != root_key:
        current_symbol = symbols.get(pointer)
        if current_symbol is None:
            break
        next_pointer, edge_kind = parent[pointer]
        next_symbol = symbols.get(next_pointer)
        next_name = next_symbol.full_name if next_symbol is not None else next_pointer
        parts.append(f"{current_symbol.full_name} -{edge_kind}-> {next_name}")
        pointer = next_pointer

    return " | ".join(parts)


def fetch_stats(connection: sqlite3.Connection) -> sqlite3.Row:
    return connection.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM files) AS files,
            (SELECT COUNT(*) FROM symbols) AS symbols,
            (SELECT COUNT(*) FROM edges) AS edges
        """
    ).fetchone()


def _symbol_from_row(row: sqlite3.Row) -> SymbolInfo:
    return SymbolInfo(
        key=row["key"],
        full_name=row["full_name"],
        module=row["module"],
        qualname=row["qualname"],
        display_name=row["display_name"],
        kind=row["kind"],
        parent_key=row["parent_key"],
        path=row["path"],
        line=row["line"],
        column=row["column"],
        return_annotation=row["return_annotation"],
    )
