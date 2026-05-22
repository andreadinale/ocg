"""Declaration extraction for PHP.

The PHP backend is intentionally heuristic. We keep only declarations that are
easy to recognize with a small scanner and leave the hard dynamic cases alone.
"""

from __future__ import annotations

import hashlib

from ocg.model import ParameterRecord, ReturnRecord, SymbolRecord

from .keys import member_full_name, module_key, namespaced_name, symbol_key
from .scan import parse_parameter, scan_module, split_parameters

MODULE_KIND = "module"


class DeclarationCollector:
    def __init__(self, module: str) -> None:
        self.module = module
        self.symbols: list[SymbolRecord] = []
        self.parameters: list[ParameterRecord] = []
        self.returns: list[ReturnRecord] = []
        self.seen_symbol_keys: set[str] = set()

    def collect(self, source: str) -> None:
        parsed = scan_module(source)
        self.symbols = []
        self.seen_symbol_keys.clear()
        self._add_symbol(
            SymbolRecord(
                key=module_key(self.module),
                full_name=self.module,
                module=self.module,
                qualname="",
                display_name=self.module,
                kind=MODULE_KIND,
                parent_key=None,
                line=1,
                column=0,
                end_line=1,
                end_column=0,
            )
        )

        for class_decl in parsed.classes:
            class_full_name = namespaced_name(parsed.namespace, class_decl.name)
            class_key = symbol_key(self.module, class_decl.name)
            added_class = self._add_symbol(
                SymbolRecord(
                    key=class_key,
                    full_name=class_full_name,
                    module=self.module,
                    qualname=class_decl.name,
                    display_name=class_decl.name,
                    kind=class_decl.kind,
                    parent_key=module_key(self.module),
                    line=class_decl.line,
                    column=class_decl.column,
                    end_line=class_decl.line,
                    end_column=class_decl.column,
                )
            )
            if not added_class:
                continue
            for method_decl in class_decl.methods:
                method_key = symbol_key(self.module, f"{class_decl.name}.{method_decl.name}")
                if not self._add_symbol(
                    SymbolRecord(
                        key=method_key,
                        full_name=member_full_name(class_full_name, method_decl.name),
                        module=self.module,
                        qualname=f"{class_decl.name}.{method_decl.name}",
                        display_name=method_decl.name,
                        kind="method",
                        parent_key=class_key,
                        line=method_decl.line,
                        column=method_decl.column,
                        end_line=method_decl.line,
                        end_column=method_decl.column,
                    )
                ):
                    continue
                self.parameters.extend(extract_parameters(method_key, method_decl.params_text))
                if method_decl.return_text:
                    self.returns.append(
                        ReturnRecord(
                            symbol_key=method_key,
                            annotation=method_decl.return_text,
                            source="annotation",
                        )
                    )

        for function_decl in parsed.functions:
            function_key = symbol_key(self.module, function_decl.name)
            if not self._add_symbol(
                SymbolRecord(
                    key=function_key,
                    full_name=namespaced_name(parsed.namespace, function_decl.name),
                    module=self.module,
                    qualname=function_decl.name,
                    display_name=function_decl.name,
                    kind="function",
                    parent_key=module_key(self.module),
                    line=function_decl.line,
                    column=function_decl.column,
                    end_line=function_decl.line,
                    end_column=function_decl.column,
                )
            ):
                continue
            self.parameters.extend(extract_parameters(function_key, function_decl.params_text))
            if function_decl.return_text:
                self.returns.append(
                    ReturnRecord(
                        symbol_key=function_key,
                        annotation=function_decl.return_text,
                        source="annotation",
                    )
                )

    def _add_symbol(self, record: SymbolRecord) -> bool:
        if record.key in self.seen_symbol_keys:
            return False
        self.seen_symbol_keys.add(record.key)
        self.symbols.append(record)
        return True


def extract_parameters(symbol_key_name: str, params_text: str) -> list[ParameterRecord]:
    records: list[ParameterRecord] = []
    for position, part in enumerate(split_parameters(params_text)):
        name, kind, annotation, has_default = parse_parameter(part)
        if not name:
            continue
        records.append(
            ParameterRecord(
                symbol_key=symbol_key_name,
                position=position,
                name=name,
                kind=kind,
                annotation=annotation,
                has_default=has_default,
            )
        )
    return records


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

    return hashlib.sha1("\n".join(lines).encode("utf-8")).hexdigest()
