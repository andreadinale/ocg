"""CLI entrypoint."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from .config import database_path, discover_project_root
from .db import open_database
from .indexer import sync_project
from .query import compute_impact, fetch_callers, fetch_callees, fetch_parameters, fetch_return, fetch_stats, resolve_symbol, search_symbols
from .render import line, location, render_matches, render_symbol, render_sync


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    project_root = discover_project_root(Path.cwd())
    try:
        connection = open_database(project_root)
    except sqlite3.Error as error:
        print(line("ERROR", message=str(error)))
        return 1

    try:
        if args.command == "init":
            print(line("INIT", root=project_root, db=database_path(project_root)))
            return 0

        if args.command == "sync":
            report = sync_project(connection, project_root, force_full=args.full)
            for output in render_sync(report):
                print(output)
            return 0

        report = sync_project(connection, project_root)
        if report.has_output:
            for output in render_sync(report):
                print(output)

        if args.command == "stats":
            stats = fetch_stats(connection)
            print(line("STATS", files=stats["files"], symbols=stats["symbols"], edges=stats["edges"]))
            return 0

        if args.command == "symbol":
            return command_symbol(connection, args.query)

        if args.command == "callers":
            return command_callers(connection, args.query)

        if args.command == "callees":
            return command_callees(connection, args.query)

        if args.command == "impact":
            return command_impact(connection, args.query)

        parser.error("missing command")
        return 2
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ocg", description="Minimal code graph for OpenCode projects")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("init", help="Create the local SQLite index")

    sync_parser = subparsers.add_parser("sync", help="Scan files and update the index")
    sync_parser.add_argument("--full", action="store_true", help="Force a full rebuild")

    subparsers.add_parser("stats", help="Show file, symbol, and edge counts")

    for command_name in ("symbol", "callers", "callees", "impact"):
        command_parser = subparsers.add_parser(command_name)
        command_parser.add_argument("query")

    return parser


def command_symbol(connection: sqlite3.Connection, query: str) -> int:
    matches = search_symbols(connection, query)
    if not matches:
        print(line("ERROR", message=f"symbol not found: {query}"))
        return 1

    if len(matches) > 1:
        for output in render_matches(matches):
            print(output)
        return 1

    symbol = matches[0]
    print(render_symbol(symbol))

    for row in fetch_parameters(connection, symbol.key):
        print(
            line(
                "PARAM",
                symbol=symbol.key,
                pos=row["position"],
                name=row["name"],
                kind=row["kind"],
                required=0 if row["has_default"] else 1,
                annotation=row["annotation"],
            )
        )

    result = fetch_return(connection, symbol.key)
    if result is not None:
        print(line("RETURN", symbol=symbol.key, annotation=result["annotation"], source=result["source"]))
    return 0


def command_callers(connection: sqlite3.Connection, query: str) -> int:
    symbol = resolve_or_report(connection, query)
    if symbol is None:
        return 1

    print(render_symbol(symbol))
    for row in fetch_callers(connection, symbol.key):
        label = "CALLER"
        if row["kind"] == "USES":
            label = "USES"
        elif row["kind"] == "IMPORTS":
            label = "IMPORTER"
        elif row["kind"] == "INHERITS":
            label = "INHERITOR"
        print(
            line(
                label,
                source=row["source_key"],
                source_name=row["source_full_name"],
                kind=row["kind"],
                path=location(row["source_path"], row["line"]),
                confidence=row["confidence"],
            )
        )
    return 0


def command_callees(connection: sqlite3.Connection, query: str) -> int:
    symbol = resolve_or_report(connection, query)
    if symbol is None:
        return 1

    print(render_symbol(symbol))
    for row in fetch_callees(connection, symbol.key):
        target = row["target_key"] or row["target_display"]
        target_name = row["target_full_name"] or row["target_display"]
        print(
            line(
                "CALLEE",
                target=target,
                target_name=target_name,
                kind=row["kind"],
                path=location(symbol.path, row["line"]),
                confidence=row["confidence"],
                external=row["is_external"],
            )
        )
    return 0


def command_impact(connection: sqlite3.Connection, query: str) -> int:
    symbol = resolve_or_report(connection, query)
    if symbol is None:
        return 1

    print(render_symbol(symbol))
    for depth, impacted, path in compute_impact(connection, symbol.key):
        print(line("IMPACT", depth=depth, key=impacted.key, name=impacted.full_name, path=path))
    return 0


def resolve_or_report(connection: sqlite3.Connection, query: str):
    try:
        return resolve_symbol(connection, query)
    except ValueError:
        for output in render_matches(search_symbols(connection, query)):
            print(output)
        return None
    except LookupError as error:
        print(line("ERROR", message=str(error)))
        return None
