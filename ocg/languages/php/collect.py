"""Best-effort edge collection for PHP."""

from __future__ import annotations

import re

from ocg.model import EdgeRecord, ParsedFile, ProjectIndex, SymbolInfo

from .keys import member_full_name, module_key, namespaced_name, symbol_key
from .scan import line_col, parse_parameter, scan_module, split_parameters

USES_KIND = "USES"
KEYWORDS = {
    "if",
    "elseif",
    "else",
    "while",
    "for",
    "foreach",
    "switch",
    "echo",
    "isset",
    "empty",
    "unset",
    "array",
    "match",
    "print",
    "include",
    "include_once",
    "require",
    "require_once",
    "return",
    "new",
}


class RelationCollector:
    def __init__(self, parsed_file: ParsedFile, project_index: ProjectIndex) -> None:
        self.parsed_file = parsed_file
        self.project_index = project_index
        self.module = parsed_file.file.module
        self.parsed = scan_module(parsed_file.source)
        self.edges: list[EdgeRecord] = []
        self.seen_edges: set[tuple[str, str, str | None, str, int, int]] = set()
        self.symbols_by_full_name = {symbol.full_name: symbol for symbol in self.parsed_file.symbols}

    def collect(self) -> list[EdgeRecord]:
        self._emit_import_edges()
        self._emit_type_edges()
        self._emit_class_edges()
        self._emit_function_body_edges()
        return self.edges

    def _emit_import_edges(self) -> None:
        source_key = module_key(self.module)
        for use_decl in self.parsed.uses:
            target = self._resolve_function_import(use_decl.target) if use_decl.kind == "function" else self._resolve_class_like(use_decl.target)
            self._emit_edge(
                source_key=source_key,
                kind="IMPORTS",
                target_key=target.key if target is not None else None,
                target_display=use_decl.target,
                line=use_decl.line,
                column=use_decl.column,
                confidence="exact" if target is not None else "unknown",
            )

    def _emit_type_edges(self) -> None:
        for class_decl in self.parsed.classes:
            class_key = symbol_key(self.module, class_decl.name)
            for method_decl in class_decl.methods:
                method_key = symbol_key(self.module, f"{class_decl.name}.{method_decl.name}")
                self._emit_signature_type_edges(method_key, method_decl.params_text, method_decl.return_text, method_decl.line)

        for function_decl in self.parsed.functions:
            function_key = symbol_key(self.module, function_decl.name)
            self._emit_signature_type_edges(function_key, function_decl.params_text, function_decl.return_text, function_decl.line)

    def _emit_class_edges(self) -> None:
        for class_decl in self.parsed.classes:
            class_key = symbol_key(self.module, class_decl.name)
            for target_name in [class_decl.extends, *class_decl.implements]:
                if not target_name:
                    continue
                target = self._resolve_class_like(target_name)
                self._emit_edge(
                    source_key=class_key,
                    kind="INHERITS",
                    target_key=target.key if target is not None else None,
                    target_display=target_name,
                    line=class_decl.line,
                    column=class_decl.column,
                    confidence="exact" if target is not None else "unknown",
                )

    def _emit_function_body_edges(self) -> None:
        class_map = {class_decl.name: class_decl for class_decl in self.parsed.classes}
        for function_decl in self.parsed.functions:
            source_key = symbol_key(self.module, function_decl.name)
            self._emit_body_edges(source_key, function_decl.body_start, function_decl.body_end, None, function_decl.params_text)

        for class_decl in self.parsed.classes:
            class_full_name = namespaced_name(self.parsed.namespace, class_decl.name)
            for method_decl in class_decl.methods:
                if method_decl.body_start < 0 or method_decl.body_end < 0:
                    continue
                source_key = symbol_key(self.module, f"{class_decl.name}.{method_decl.name}")
                self._emit_body_edges(source_key, method_decl.body_start, method_decl.body_end, class_full_name, method_decl.params_text)

    def _emit_body_edges(
        self,
        source_key: str,
        body_start: int,
        body_end: int,
        current_class_full_name: str | None,
        params_text: str,
    ) -> None:
        body = self.parsed.sanitized[body_start:body_end]
        variable_types = self._seed_variable_types(params_text)

        for match in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*new\s+([A-Za-z_\\][A-Za-z0-9_\\]*)", body):
            variable_types[match.group(1)] = match.group(2)

        for match in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
            target = self._resolve_function(match.group(2))
            if target is None:
                continue
            return_class_key = self.project_index.resolve_return_class(target.key)
            if return_class_key is None:
                continue
            return_class = self.project_index.get(return_class_key)
            if return_class is not None:
                variable_types[match.group(1)] = return_class.full_name

        for match in re.finditer(r"\bnew\s+([A-Za-z_\\][A-Za-z0-9_\\]*)\s*\(", body):
            target_name = match.group(1)
            target = self._resolve_class_like(target_name)
            self._emit_match_edge(source_key, "CALLS", target, target_name, body_start + match.start(1))

        for match in re.finditer(r"\$this->([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
            method_name = match.group(1)
            target = self._resolve_member(current_class_full_name, method_name) if current_class_full_name else None
            self._emit_match_edge(source_key, "CALLS", target, method_name, body_start + match.start(1))

        for match in re.finditer(r"\$(?!this\b)([A-Za-z_][A-Za-z0-9_]*)->([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
            variable_name, method_name = match.group(1), match.group(2)
            class_name = variable_types.get(variable_name)
            target = self._resolve_member_name(class_name, method_name)
            self._emit_match_edge(source_key, "CALLS", target, method_name, body_start + match.start(2))

        for match in re.finditer(r"\b(self|static|parent|[A-Za-z_\\][A-Za-z0-9_\\]*)::([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
            class_name, method_name = match.group(1), match.group(2)
            if class_name in {"self", "static"}:
                target = self._resolve_member(current_class_full_name, method_name) if current_class_full_name else None
            elif class_name == "parent":
                target = self._resolve_parent_member(current_class_full_name, method_name)
            else:
                target = self._resolve_member_name(class_name, method_name)
            self._emit_match_edge(source_key, "CALLS", target, f"{class_name}::{method_name}", body_start + match.start(2))

        for match in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
            function_name = match.group(1)
            if function_name in KEYWORDS:
                continue
            prefix = body[max(0, match.start() - 6):match.start()].strip()
            if prefix.endswith("->") or prefix.endswith("::") or prefix.endswith("new"):
                continue
            target = self._resolve_function(function_name)
            self._emit_match_edge(source_key, "CALLS", target, function_name, body_start + match.start(1))

    def _seed_variable_types(self, params_text: str) -> dict[str, str]:
        variable_types: dict[str, str] = {}
        for part in split_parameters(params_text):
            name, _kind, annotation, _has_default = parse_parameter(part)
            if name and annotation:
                variable_types[name] = annotation
        return variable_types

    def _emit_signature_type_edges(self, source_key: str, params_text: str, return_text: str, line: int) -> None:
        for part in split_parameters(params_text):
            _name, _kind, annotation, _has_default = parse_parameter(part)
            for target_name in self._annotation_targets(annotation):
                target = self._resolve_class_like(target_name)
                self._emit_edge(
                    source_key=source_key,
                    kind=USES_KIND,
                    target_key=target.key if target is not None else None,
                    target_display=target_name,
                    line=line,
                    column=0,
                    confidence="exact" if target is not None else "unknown",
                )
        for target_name in self._annotation_targets(return_text):
            target = self._resolve_class_like(target_name)
            self._emit_edge(
                source_key=source_key,
                kind=USES_KIND,
                target_key=target.key if target is not None else None,
                target_display=target_name,
                line=line,
                column=0,
                confidence="exact" if target is not None else "unknown",
            )

    def _annotation_targets(self, annotation: str) -> list[str]:
        targets: list[str] = []
        for piece in re.split(r"[|&]", annotation.strip()):
            candidate = piece.strip().lstrip("?")
            if not candidate or candidate in {"self", "static", "parent", "array", "callable", "string", "int", "float", "bool", "mixed", "void", "object", "iterable", "null", "false", "true"}:
                continue
            if "<" in candidate or "(" in candidate or ")" in candidate:
                continue
            targets.append(candidate)
        return targets

    def _resolve_function(self, name: str) -> SymbolInfo | None:
        for use_decl in self.parsed.uses:
            if use_decl.kind == "function" and use_decl.alias == name:
                return self._resolve_function_import(use_decl.target)
        namespaced = namespaced_name(self.parsed.namespace, name)
        target = self.project_index.by_full_name(namespaced)
        if target is not None and target.kind == "function":
            return target
        target = self.project_index.top_level(self.module, name)
        if target is not None and target.kind == "function":
            return target
        return None

    def _resolve_class_like(self, name: str) -> SymbolInfo | None:
        clean_name = name.strip()
        if not clean_name:
            return None

        imported = {use_decl.alias: use_decl.target for use_decl in self.parsed.uses if use_decl.kind == "class"}
        if clean_name in {"self", "static"}:
            return None
        if clean_name.startswith("\\"):
            target = self.project_index.by_full_name(clean_name.lstrip("\\"))
            return target if target is not None and target.kind in {"class", "interface", "trait"} else None
        if clean_name in imported:
            target = self.project_index.by_full_name(imported[clean_name])
            return target if target is not None and target.kind in {"class", "interface", "trait"} else None
        target = self.project_index.by_full_name(clean_name)
        if target is not None and target.kind in {"class", "interface", "trait"}:
            return target
        namespaced = namespaced_name(self.parsed.namespace, clean_name)
        target = self.project_index.by_full_name(namespaced)
        if target is not None and target.kind in {"class", "interface", "trait"}:
            return target
        return None

    def _resolve_function_import(self, target_name: str) -> SymbolInfo | None:
        target = self.project_index.by_full_name(target_name.strip("\\"))
        return target if target is not None and target.kind == "function" else None

    def _resolve_member_name(self, class_name: str | None, member_name: str) -> SymbolInfo | None:
        if not class_name:
            return None
        class_symbol = self._resolve_class_like(class_name)
        if class_symbol is None:
            return None
        return self.project_index.child(class_symbol.key, member_name)

    def _resolve_member(self, class_full_name: str | None, member_name: str) -> SymbolInfo | None:
        if not class_full_name:
            return None
        class_symbol = self.project_index.by_full_name(class_full_name)
        if class_symbol is None:
            return None
        child = self.project_index.child(class_symbol.key, member_name)
        if child is not None:
            return child
        return self._resolve_parent_member(class_full_name, member_name)

    def _resolve_parent_member(self, class_full_name: str | None, member_name: str) -> SymbolInfo | None:
        if not class_full_name:
            return None
        current_symbol = self.project_index.by_full_name(class_full_name)
        if current_symbol is None:
            return None
        current_class_name = class_full_name.rsplit("\\", 1)[-1]
        for class_decl in self.parsed.classes:
            if class_decl.name != current_class_name or not class_decl.extends:
                continue
            return self._resolve_member_name(class_decl.extends, member_name)
        return None

    def _emit_match_edge(self, source_key: str, kind: str, target: SymbolInfo | None, target_display: str, position: int) -> None:
        line, column = line_col(self.parsed.line_starts, position)
        self._emit_edge(
            source_key=source_key,
            kind=kind,
            target_key=target.key if target is not None else None,
            target_display=target_display,
            line=line,
            column=column,
            confidence="exact" if target is not None else "unknown",
        )

    def _emit_edge(
        self,
        source_key: str,
        kind: str,
        target_key: str | None,
        target_display: str,
        line: int,
        column: int,
        confidence: str,
    ) -> None:
        edge_key = (source_key, kind, target_key, target_display, line, column)
        if edge_key in self.seen_edges:
            return
        self.seen_edges.add(edge_key)
        self.edges.append(
            EdgeRecord(
                source_key=source_key,
                kind=kind,
                target_key=target_key,
                target_display=target_display,
                line=line,
                column=column,
                confidence=confidence,
                is_external=target_key is None,
            )
        )
