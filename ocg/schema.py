"""SQLite schema.

The schema stays intentionally direct: files own symbols and edges, symbol keys
are plain text, and parameters or returns hang off symbol keys. This keeps the
 storage simple and readable without an ORM.
"""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    module TEXT NOT NULL,
    language TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    api_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symbols (
    key TEXT PRIMARY KEY,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    full_name TEXT NOT NULL,
    module TEXT NOT NULL,
    qualname TEXT NOT NULL,
    display_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    parent_key TEXT,
    line INTEGER NOT NULL,
    column INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    end_column INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS parameters (
    symbol_key TEXT NOT NULL REFERENCES symbols(key) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    annotation TEXT NOT NULL DEFAULT '',
    has_default INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (symbol_key, position)
);

CREATE TABLE IF NOT EXISTS returns (
    symbol_key TEXT PRIMARY KEY REFERENCES symbols(key) ON DELETE CASCADE,
    annotation TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    source_key TEXT NOT NULL REFERENCES symbols(key) ON DELETE CASCADE,
    target_key TEXT,
    target_display TEXT NOT NULL,
    kind TEXT NOT NULL,
    line INTEGER NOT NULL,
    column INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    is_external INTEGER NOT NULL DEFAULT 0,
    UNIQUE (file_id, source_key, kind, target_key, target_display, line, column)
);

CREATE INDEX IF NOT EXISTS idx_symbols_full_name ON symbols(full_name);
CREATE INDEX IF NOT EXISTS idx_symbols_display_name ON symbols(display_name);
CREATE INDEX IF NOT EXISTS idx_symbols_parent_key ON symbols(parent_key);
CREATE INDEX IF NOT EXISTS idx_parameters_symbol_key ON parameters(symbol_key);
CREATE INDEX IF NOT EXISTS idx_edges_source_key ON edges(source_key);
CREATE INDEX IF NOT EXISTS idx_edges_target_key ON edges(target_key);
CREATE INDEX IF NOT EXISTS idx_edges_kind ON edges(kind);
"""
