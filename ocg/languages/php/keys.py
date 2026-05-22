"""Small name helpers for the PHP backend."""

from __future__ import annotations

from pathlib import Path


def module_key(module: str) -> str:
    return f"module:{module}"


def symbol_key(module: str, qualname: str) -> str:
    return f"symbol:{module}:{qualname}"


def module_name_from_path(relative_path: str) -> str:
    path = Path(relative_path)
    parts = list(path.parts)
    if not parts:
        return "__root__"

    module_parts = [*parts[:-1], path.stem]
    if not module_parts:
        return "__root__"
    return ".".join(module_parts)


def namespaced_name(namespace: str, name: str) -> str:
    clean_name = name.lstrip("\\")
    if not namespace:
        return clean_name
    if not clean_name:
        return namespace
    return f"{namespace}\\{clean_name}"


def member_full_name(parent_full_name: str, name: str) -> str:
    return f"{parent_full_name}.{name}" if parent_full_name else name
