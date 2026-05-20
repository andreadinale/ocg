"""Text rendering helpers.

The tool only emits text, but the output still needs to be stable enough for an
agent to read. Keeping the renderer in one file makes the output contract easy
to inspect and adjust.
"""

from __future__ import annotations

import shlex
from typing import Iterable

from .model import SymbolInfo, SyncReport


def line(record_type: str, **fields: object) -> str:
    chunks = [record_type]
    for key, value in fields.items():
        if value is None or value == "":
            continue
        chunks.append(f"{key}={quote(value)}")
    return " ".join(chunks)


def quote(value: object) -> str:
    text = str(value)
    if text == "":
        return "''"
    return shlex.quote(text)


def location(path: str, line_number: int) -> str:
    return f"{path}:{line_number}"


def render_sync(report: SyncReport) -> list[str]:
    lines = [
        line(
            "SYNC",
            scanned=report.scanned,
            changed=report.changed,
            deleted=report.deleted,
            indexed=report.indexed,
            full=int(report.full_reindex),
        )
    ]
    for warning in report.warnings:
        lines.append(line("WARN", path=warning.path, message=warning.message))
    return lines


def render_symbol(symbol: SymbolInfo) -> str:
    return line(
        "SYMBOL",
        key=symbol.key,
        kind=symbol.kind,
        full_name=symbol.full_name,
        module=symbol.module,
        path=location(symbol.path, symbol.line),
    )


def render_matches(symbols: Iterable[SymbolInfo]) -> list[str]:
    return [
        line(
            "MATCH",
            key=symbol.key,
            kind=symbol.kind,
            full_name=symbol.full_name,
            path=location(symbol.path, symbol.line),
        )
        for symbol in symbols
    ]
