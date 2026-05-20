"""Key formatting, AST helpers, and pure utilities.

Nothing here holds state. Every function is a simple transform.
"""

from __future__ import annotations

import ast
from pathlib import Path


def module_key(module: str) -> str:
    return f"module:{module}"


def symbol_key(module: str, qualname: str) -> str:
    return f"symbol:{module}:{qualname}"


def join_full_name(module: str, qualname: str) -> str:
    if not qualname:
        return module
    if module == "__root__":
        return qualname
    return f"{module}.{qualname}"


def module_name_from_path(relative_path: str) -> str:
    path = Path(relative_path)
    parts = list(path.parts)
    if not parts:
        return "__root__"

    if parts[-1] == "__init__.py":
        module_parts = parts[:-1]
    else:
        module_parts = [*parts[:-1], path.stem]

    if not module_parts:
        return "__root__"
    return ".".join(module_parts)


def dot_join(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    return f"{left}.{right}"


def safe_unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def flatten_name_parts(node: ast.AST) -> list[str] | None:
    parts: list[str] = []
    current: ast.AST = node

    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value

    if not isinstance(current, ast.Name):
        return None

    parts.append(current.id)
    parts.reverse()
    return parts


def resolve_relative_module(current_module: str, is_package: bool, module: str | None, level: int) -> str:
    if level <= 0:
        return module or ""

    parts = current_module.split(".") if current_module else []
    if not is_package and parts:
        parts = parts[:-1]

    trim = max(level - 1, 0)
    if trim:
        parts = parts[:-trim] if trim <= len(parts) else []

    if module:
        parts.extend(module.split("."))

    return ".".join(part for part in parts if part)