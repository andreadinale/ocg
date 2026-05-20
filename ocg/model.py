"""Small data objects shared across the CLI, storage, and backends."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ScannedFile:
    path: str
    absolute_path: str
    mtime_ns: int
    size: int


@dataclass(slots=True)
class FileRecord:
    path: str
    module: str
    language: str
    mtime_ns: int
    size: int
    content_hash: str
    api_hash: str


@dataclass(slots=True)
class SymbolRecord:
    key: str
    full_name: str
    module: str
    qualname: str
    display_name: str
    kind: str
    parent_key: str | None
    line: int
    column: int
    end_line: int
    end_column: int


@dataclass(slots=True)
class ParameterRecord:
    symbol_key: str
    position: int
    name: str
    kind: str
    annotation: str
    has_default: bool


@dataclass(slots=True)
class ReturnRecord:
    symbol_key: str
    annotation: str
    source: str


@dataclass(slots=True)
class EdgeRecord:
    source_key: str
    kind: str
    target_key: str | None
    target_display: str
    line: int
    column: int
    confidence: str
    is_external: bool


@dataclass(slots=True)
class ParsedFile:
    file: FileRecord
    source: str
    tree: Any
    symbols: list[SymbolRecord]
    parameters: list[ParameterRecord]
    returns: list[ReturnRecord]


@dataclass(slots=True, frozen=True)
class SymbolInfo:
    key: str
    full_name: str
    module: str
    qualname: str
    display_name: str
    kind: str
    parent_key: str | None
    path: str
    line: int
    column: int
    return_annotation: str


class ProjectIndex:
    """Fast in-memory lookup table built from the SQLite index.

    The backend uses this object while resolving semantic edges. The core keeps
    it intentionally small and explicit: symbol key lookups, module lookups, and
    parent-child navigation.
    """

    def __init__(self, symbols: list[SymbolInfo]) -> None:
        self.symbols_by_key = {symbol.key: symbol for symbol in symbols}
        self.symbols_by_full_name = {symbol.full_name: symbol for symbol in symbols}
        self.module_symbols: dict[str, SymbolInfo] = {}
        self.children_by_parent_and_name: dict[tuple[str, str], SymbolInfo] = {}
        self.top_level_by_module_and_name: dict[tuple[str, str], SymbolInfo] = {}

        for symbol in symbols:
            if symbol.kind == "module":
                self.module_symbols[symbol.module] = symbol

        for symbol in symbols:
            if symbol.parent_key is None:
                continue
            self.children_by_parent_and_name[(symbol.parent_key, symbol.display_name)] = symbol
            parent = self.symbols_by_key.get(symbol.parent_key)
            if parent is not None and parent.kind == "module":
                self.top_level_by_module_and_name[(symbol.module, symbol.display_name)] = symbol

    def get(self, key: str) -> SymbolInfo | None:
        return self.symbols_by_key.get(key)

    def by_full_name(self, full_name: str) -> SymbolInfo | None:
        return self.symbols_by_full_name.get(full_name)

    def module_symbol(self, module: str) -> SymbolInfo | None:
        return self.module_symbols.get(module)

    def has_module(self, module: str) -> bool:
        return module in self.module_symbols

    def top_level(self, module: str, name: str) -> SymbolInfo | None:
        return self.top_level_by_module_and_name.get((module, name))

    def child(self, parent_key: str, name: str) -> SymbolInfo | None:
        return self.children_by_parent_and_name.get((parent_key, name))

    def resolve_return_class(self, symbol_key: str) -> str | None:
        symbol = self.symbols_by_key.get(symbol_key)
        if symbol is None:
            return None

        annotation = normalize_annotation(symbol.return_annotation)
        if not annotation:
            return None

        direct_full_name = self.symbols_by_full_name.get(annotation)
        if direct_full_name is not None and direct_full_name.kind == "class":
            return direct_full_name.key

        same_module_key = f"symbol:{symbol.module}:{annotation}"
        same_module_symbol = self.symbols_by_key.get(same_module_key)
        if same_module_symbol is not None and same_module_symbol.kind == "class":
            return same_module_symbol.key

        return None


@dataclass(slots=True)
class SyncWarning:
    path: str
    message: str


@dataclass(slots=True)
class SyncReport:
    scanned: int = 0
    changed: int = 0
    deleted: int = 0
    indexed: int = 0
    full_reindex: bool = False
    warnings: list[SyncWarning] = field(default_factory=list)

    @property
    def has_output(self) -> bool:
        return self.changed > 0 or self.deleted > 0 or self.indexed > 0 or bool(self.warnings)


def normalize_annotation(annotation: str) -> str:
    text = annotation.strip()
    if not text:
        return ""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1].strip()
    return text
