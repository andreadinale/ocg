"""Index build and autosync logic."""

from __future__ import annotations

import hashlib
import sqlite3
import tokenize
from dataclasses import dataclass
from pathlib import Path

from .languages.registry import BackendRegistry, build_registry
from .model import ParsedFile, ProjectIndex, ScannedFile, SyncReport, SyncWarning
from .query import load_project_index
from .scanner import scan_project


@dataclass(slots=True)
class IndexedFileState:
    path: str
    module: str
    mtime_ns: int
    size: int
    content_hash: str
    api_hash: str


def sync_project(connection: sqlite3.Connection, project_root: Path, force_full: bool = False) -> SyncReport:
    registry: BackendRegistry = build_registry()
    scanned_files = scan_project(project_root, registry)
    indexed_files = load_indexed_files(connection)
    report = SyncReport(scanned=len(scanned_files))
    metadata_updates: list[tuple[ScannedFile, str]] = []

    deleted_paths = sorted(set(indexed_files) - set(scanned_files))
    candidate_paths = [
        path
        for path, scanned in scanned_files.items()
        if should_check_file(scanned, indexed_files.get(path))
    ]

    parsed_dirty: dict[str, ParsedFile] = {}
    requires_full_reindex = force_full or bool(deleted_paths)

    for path in candidate_paths:
        scanned_file = scanned_files[path]
        backend = registry.backend_for_path(path)
        if backend is None:
            continue

        source, content_hash = read_source_and_hash(Path(scanned_file.absolute_path))
        existing = indexed_files.get(path)
        if existing is not None and existing.content_hash == content_hash:
            metadata_updates.append((scanned_file, content_hash))
            continue

        report.changed += 1

        try:
            parsed_file = backend.parse(project_root, scanned_file, source, content_hash)
        except SyntaxError as error:
            report.warnings.append(SyncWarning(path=path, message=format_syntax_error(error)))
            if existing is not None:
                requires_full_reindex = True
            continue
        except Exception as error:
            report.warnings.append(SyncWarning(path=path, message=str(error)))
            if existing is not None:
                requires_full_reindex = True
            continue

        parsed_dirty[path] = parsed_file

        if existing is None or existing.api_hash != parsed_file.file.api_hash:
            requires_full_reindex = True

    report.deleted = len(deleted_paths)
    report.full_reindex = requires_full_reindex

    if not requires_full_reindex and not parsed_dirty and not deleted_paths:
        if metadata_updates:
            with connection:
                for scanned_file, content_hash in metadata_updates:
                    update_file_metadata(connection, scanned_file, content_hash)
        return report

    targets: dict[str, ParsedFile]
    if requires_full_reindex:
        targets = parse_all_files(project_root, scanned_files, registry, parsed_dirty, report)
    else:
        targets = parsed_dirty

    with connection:
        if metadata_updates and not requires_full_reindex:
            for scanned_file, content_hash in metadata_updates:
                update_file_metadata(connection, scanned_file, content_hash)

        for path in deleted_paths:
            connection.execute("DELETE FROM files WHERE path = ?", (path,))

        if requires_full_reindex:
            connection.execute("DELETE FROM files")

        file_ids = store_declarations(connection, targets)
        project_index = load_project_index(connection)
        store_edges(connection, targets, file_ids, project_index, registry)

    report.indexed = len(targets)
    return report


def parse_all_files(
    project_root: Path,
    scanned_files: dict[str, ScannedFile],
    registry: BackendRegistry,
    already_parsed: dict[str, ParsedFile],
    report: SyncReport,
) -> dict[str, ParsedFile]:
    parsed_files = dict(already_parsed)

    for path in sorted(scanned_files):
        if path in parsed_files:
            continue

        backend = registry.backend_for_path(path)
        if backend is None:
            continue

        scanned_file = scanned_files[path]
        source, content_hash = read_source_and_hash(Path(scanned_file.absolute_path))
        try:
            parsed_files[path] = backend.parse(project_root, scanned_file, source, content_hash)
        except SyntaxError as error:
            report.warnings.append(SyncWarning(path=path, message=format_syntax_error(error)))
        except Exception as error:
            report.warnings.append(SyncWarning(path=path, message=str(error)))

    return parsed_files


def store_declarations(connection: sqlite3.Connection, parsed_files: dict[str, ParsedFile]) -> dict[str, int]:
    file_ids: dict[str, int] = {}

    for path in sorted(parsed_files):
        parsed_file = parsed_files[path]
        connection.execute("DELETE FROM files WHERE path = ?", (path,))
        cursor = connection.execute(
            """
            INSERT INTO files(path, module, language, mtime_ns, size, content_hash, api_hash)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                parsed_file.file.path,
                parsed_file.file.module,
                parsed_file.file.language,
                parsed_file.file.mtime_ns,
                parsed_file.file.size,
                parsed_file.file.content_hash,
                parsed_file.file.api_hash,
            ),
        )
        lastrowid = cursor.lastrowid
        if lastrowid is None:
            raise RuntimeError(f"missing row id for indexed file: {path}")
        file_id = int(lastrowid)
        file_ids[path] = file_id

        for symbol in parsed_file.symbols:
            connection.execute(
                """
                INSERT INTO symbols(
                    key, file_id, full_name, module, qualname, display_name,
                    kind, parent_key, line, column, end_line, end_column
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    symbol.key,
                    file_id,
                    symbol.full_name,
                    symbol.module,
                    symbol.qualname,
                    symbol.display_name,
                    symbol.kind,
                    symbol.parent_key,
                    symbol.line,
                    symbol.column,
                    symbol.end_line,
                    symbol.end_column,
                ),
            )

        for parameter in parsed_file.parameters:
            connection.execute(
                """
                INSERT INTO parameters(symbol_key, position, name, kind, annotation, has_default)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (
                    parameter.symbol_key,
                    parameter.position,
                    parameter.name,
                    parameter.kind,
                    parameter.annotation,
                    int(parameter.has_default),
                ),
            )

        for result in parsed_file.returns:
            connection.execute(
                "INSERT INTO returns(symbol_key, annotation, source) VALUES(?, ?, ?)",
                (result.symbol_key, result.annotation, result.source),
            )

    return file_ids


def store_edges(
    connection: sqlite3.Connection,
    parsed_files: dict[str, ParsedFile],
    file_ids: dict[str, int],
    project_index: ProjectIndex,
    registry: BackendRegistry,
) -> None:
    for path in sorted(parsed_files):
        parsed_file = parsed_files[path]
        backend = registry.backend_for_path(path)
        if backend is None:
            continue

        file_id = file_ids[path]
        edges = backend.collect_edges(parsed_file, project_index)
        for edge in edges:
            connection.execute(
                """
                INSERT OR IGNORE INTO edges(
                    file_id, source_key, target_key, target_display,
                    kind, line, column, confidence, is_external
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    file_id,
                    edge.source_key,
                    edge.target_key,
                    edge.target_display,
                    edge.kind,
                    edge.line,
                    edge.column,
                    edge.confidence,
                    int(edge.is_external),
                ),
            )


def load_indexed_files(connection: sqlite3.Connection) -> dict[str, IndexedFileState]:
    rows = connection.execute(
        "SELECT path, module, mtime_ns, size, content_hash, api_hash FROM files"
    ).fetchall()
    return {
        row["path"]: IndexedFileState(
            path=row["path"],
            module=row["module"],
            mtime_ns=row["mtime_ns"],
            size=row["size"],
            content_hash=row["content_hash"],
            api_hash=row["api_hash"],
        )
        for row in rows
    }


def update_file_metadata(connection: sqlite3.Connection, scanned_file: ScannedFile, content_hash: str) -> None:
    connection.execute(
        "UPDATE files SET mtime_ns = ?, size = ?, content_hash = ? WHERE path = ?",
        (scanned_file.mtime_ns, scanned_file.size, content_hash, scanned_file.path),
    )


def should_check_file(scanned_file: ScannedFile, indexed_file: IndexedFileState | None) -> bool:
    if indexed_file is None:
        return True
    return scanned_file.mtime_ns != indexed_file.mtime_ns or scanned_file.size != indexed_file.size


def read_source_and_hash(path: Path) -> tuple[str, str]:
    with tokenize.open(str(path)) as handle:
        source = handle.read()
    return source, hashlib.sha1(source.encode("utf-8")).hexdigest()


def format_syntax_error(error: SyntaxError) -> str:
    line = error.lineno or 0
    message = error.msg or "syntax error"
    return f"line {line}: {message}"
