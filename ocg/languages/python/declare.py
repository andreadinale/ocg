"""Symbol and signature extraction from Python AST.

DeclarationCollector walks the AST once and produces the symbol table,
parameter records, and return-type annotations that the indexer stores.
It does not resolve imports or call targets — that is collect.py's job.
"""

from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass

from ocg.model import ParameterRecord, ReturnRecord, SymbolRecord

from .keys import join_full_name, module_key, safe_unparse, symbol_key

MODULE_KIND = "module"
CLASS_KIND = "class"
FUNCTION_KIND = "function"
METHOD_KIND = "method"


class DeclarationCollector:
    """Walk the AST and collect symbol declarations."""

    def __init__(self, module: str) -> None:
        self.module = module
        self.symbols: list[SymbolRecord] = [
            SymbolRecord(
                key=module_key(module),
                full_name=join_full_name(module, ""),
                module=module,
                qualname="",
                display_name=module,
                kind=MODULE_KIND,
                parent_key=None,
                line=1,
                column=0,
                end_line=1,
                end_column=0,
            )
        ]
        self.parameters: list[ParameterRecord] = []
        self.returns: list[ReturnRecord] = []
        self.scope_names: list[str] = []
        self.scope_keys: list[str] = [module_key(module)]
        self._symbols_by_key: dict[str, SymbolRecord] = {
            symbol.key: symbol for symbol in self.symbols
        }

    def collect(self, tree: ast.AST) -> None:
        if isinstance(tree, ast.Module):
            for statement in tree.body:
                self._visit_statement(statement)

    def symbols_by_key(self) -> dict[str, SymbolRecord]:
        return self._symbols_by_key

    def _visit_statement(self, node: ast.stmt) -> None:
        if isinstance(node, ast.ClassDef):
            self._visit_class(node)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._visit_function(node)
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                self._visit_statement(child)

    def _visit_class(self, node: ast.ClassDef) -> None:
        qualname = self._next_qualname(node.name)
        symbol_record = SymbolRecord(
            key=symbol_key(self.module, qualname),
            full_name=join_full_name(self.module, qualname),
            module=self.module,
            qualname=qualname,
            display_name=node.name,
            kind=CLASS_KIND,
            parent_key=self.scope_keys[-1],
            line=getattr(node, "lineno", 1),
            column=getattr(node, "col_offset", 0),
            end_line=getattr(node, "end_lineno", getattr(node, "lineno", 1)),
            end_column=getattr(node, "end_col_offset", getattr(node, "col_offset", 0)),
        )
        self._add_symbol(symbol_record)

        self.scope_names.append(node.name)
        self.scope_keys.append(symbol_record.key)
        for statement in node.body:
            self._visit_statement(statement)
        self.scope_keys.pop()
        self.scope_names.pop()

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        qualname = self._next_qualname(node.name)
        is_method = len(self.scope_keys) >= 2 and self._symbols_by_key[self.scope_keys[-1]].kind == CLASS_KIND
        symbol_kind = METHOD_KIND if is_method else FUNCTION_KIND
        symbol_record = SymbolRecord(
            key=symbol_key(self.module, qualname),
            full_name=join_full_name(self.module, qualname),
            module=self.module,
            qualname=qualname,
            display_name=node.name,
            kind=symbol_kind,
            parent_key=self.scope_keys[-1],
            line=getattr(node, "lineno", 1),
            column=getattr(node, "col_offset", 0),
            end_line=getattr(node, "end_lineno", getattr(node, "lineno", 1)),
            end_column=getattr(node, "end_col_offset", getattr(node, "col_offset", 0)),
        )
        self._add_symbol(symbol_record)
        self.parameters.extend(extract_parameters(symbol_record.key, node.args))
        if node.returns is not None:
            self.returns.append(
                ReturnRecord(
                    symbol_key=symbol_record.key,
                    annotation=safe_unparse(node.returns),
                    source="annotation",
                )
            )

        self.scope_names.append(node.name)
        self.scope_keys.append(symbol_record.key)
        for statement in node.body:
            self._visit_statement(statement)
        self.scope_keys.pop()
        self.scope_names.pop()

    def _add_symbol(self, record: SymbolRecord) -> None:
        self.symbols.append(record)
        self._symbols_by_key[record.key] = record

    def _next_qualname(self, name: str) -> str:
        return ".".join([*self.scope_names, name])


def extract_parameters(symbol_key_name: str, args: ast.arguments) -> list[ParameterRecord]:
    parameters: list[ParameterRecord] = []
    position = 0

    positional = list(args.posonlyargs) + list(args.args)
    positional_defaults = len(args.defaults)
    positional_required = len(positional) - positional_defaults

    for index, argument in enumerate(positional):
        kind = "positional_only" if index < len(args.posonlyargs) else "positional_or_keyword"
        parameters.append(
            ParameterRecord(
                symbol_key=symbol_key_name,
                position=position,
                name=argument.arg,
                kind=kind,
                annotation=safe_unparse(argument.annotation),
                has_default=index >= positional_required,
            )
        )
        position += 1

    if args.vararg is not None:
        parameters.append(
            ParameterRecord(
                symbol_key=symbol_key_name,
                position=position,
                name=args.vararg.arg,
                kind="vararg",
                annotation=safe_unparse(args.vararg.annotation),
                has_default=False,
            )
        )
        position += 1

    for index, argument in enumerate(args.kwonlyargs):
        has_default = args.kw_defaults[index] is not None
        parameters.append(
            ParameterRecord(
                symbol_key=symbol_key_name,
                position=position,
                name=argument.arg,
                kind="keyword_only",
                annotation=safe_unparse(argument.annotation),
                has_default=has_default,
            )
        )
        position += 1

    if args.kwarg is not None:
        parameters.append(
            ParameterRecord(
                symbol_key=symbol_key_name,
                position=position,
                name=args.kwarg.arg,
                kind="kwargs",
                annotation=safe_unparse(args.kwarg.annotation),
                has_default=False,
            )
        )

    return parameters


def build_api_hash(symbols: list[SymbolRecord], parameters: list[ParameterRecord], returns: list[ReturnRecord]) -> str:
    lines: list[str] = []

    for symbol in sorted(symbols, key=lambda item: item.key):
        lines.append(f"S|{symbol.key}|{symbol.kind}|{symbol.parent_key or ''}")

    for parameter in sorted(parameters, key=lambda item: (item.symbol_key, item.position)):
        lines.append(
            "|".join(
                [
                    "P",
                    parameter.symbol_key,
                    str(parameter.position),
                    parameter.name,
                    parameter.kind,
                    parameter.annotation,
                    "1" if parameter.has_default else "0",
                ]
            )
        )

    for result in sorted(returns, key=lambda item: item.symbol_key):
        lines.append(f"R|{result.symbol_key}|{result.annotation}|{result.source}")

    payload = "\n".join(lines).encode("utf-8")
    return hashlib.sha1(payload).hexdigest()
