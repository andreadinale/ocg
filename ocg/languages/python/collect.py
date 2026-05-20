"""Edge resolution: walks the AST and resolves calls, imports, inheritance, and uses.

RelationCollector is the second pass. It runs after the project index is loaded
from the database, so it can resolve cross-file references. When resolution is
not safe, the collector keeps only a textual target — no guesswork.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from ocg.model import EdgeRecord, ParsedFile, ProjectIndex

from .declare import CLASS_KIND, FUNCTION_KIND, METHOD_KIND, MODULE_KIND
from .keys import (
    dot_join,
    flatten_name_parts,
    module_key,
    resolve_relative_module,
    safe_unparse,
    symbol_key,
)

USES_KIND = "USES"


@dataclass(slots=True)
class ImportBinding:
    kind: str
    module: str
    member: str = ""


@dataclass(slots=True)
class ScopeState:
    symbol_key: str
    scope_kind: str
    class_key: str | None
    imports: dict[str, ImportBinding] = field(default_factory=dict)
    assigned_names: set[str] = field(default_factory=set)
    variable_types: dict[str, str] = field(default_factory=dict)
    attribute_types: dict[tuple[str, str], str] = field(default_factory=dict)
    self_names: set[str] = field(default_factory=set)
    cls_names: set[str] = field(default_factory=set)


class RelationCollector:
    """Resolve call and dependency edges for a parsed Python file.

    The collector walks the current file and resolves edges using the project
    index. Resolution is intentionally simple and explainable:

    - direct same-module names
    - imported symbols and imported modules
    - `self.foo()` and `cls.foo()`
    - simple local type flow from annotations or straightforward assignments

    When resolution is not safe, the collector keeps only a textual target.
    """

    def __init__(self, parsed_file: ParsedFile, project_index: ProjectIndex) -> None:
        self.parsed_file = parsed_file
        self.project_index = project_index
        self.module = parsed_file.file.module
        self.module_symbol_key = module_key(self.module)
        self.module_is_package = parsed_file.file.path.endswith("/__init__.py") or parsed_file.file.path == "__init__.py"
        self.edges: list[EdgeRecord] = []
        self.seen_edges: set[tuple[str, str, str | None, str, int, int]] = set()
        self.scope_names: list[str] = []
        self.scopes: list[ScopeState] = [ScopeState(symbol_key=self.module_symbol_key, scope_kind=MODULE_KIND, class_key=None)]

    def collect(self) -> list[EdgeRecord]:
        tree = self.parsed_file.tree
        if isinstance(tree, ast.Module):
            self._walk_statements(tree.body)
        return self.edges

    # ---- statement walkers ----

    def _walk_statements(self, statements: list[ast.stmt]) -> None:
        for statement in statements:
            self._walk_statement(statement)

    def _walk_statement(self, node: ast.stmt) -> None:
        if isinstance(node, ast.Import):
            self._handle_import(node)
            return
        if isinstance(node, ast.ImportFrom):
            self._handle_import_from(node)
            return
        if isinstance(node, ast.ClassDef):
            self._handle_class(node)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._handle_function(node)
            return
        if isinstance(node, ast.Assign):
            self._handle_assign(node)
            return
        if isinstance(node, ast.AnnAssign):
            self._handle_ann_assign(node)
            return
        if isinstance(node, ast.AugAssign):
            self._walk_expression(node.value)
            return
        if isinstance(node, (ast.For, ast.AsyncFor)):
            self._handle_for(node)
            return
        if isinstance(node, ast.With):
            self._handle_with(node)
            return
        if hasattr(ast, "AsyncWith") and isinstance(node, ast.AsyncWith):
            self._handle_with(node)
            return
        if isinstance(node, ast.Try):
            self._handle_try(node)
            return
        if isinstance(node, ast.Expr):
            self._walk_expression(node.value)
            return
        if isinstance(node, ast.If):
            self._walk_expression(node.test)
            self._walk_statements(node.body)
            self._walk_statements(node.orelse)
            return
        if isinstance(node, ast.While):
            self._walk_expression(node.test)
            self._walk_statements(node.body)
            self._walk_statements(node.orelse)
            return
        if isinstance(node, ast.Return):
            if node.value is not None:
                self._walk_expression(node.value)
            return
        self._walk_generic(node)

    # ---- expression walkers ----

    def _walk_expression(self, node: ast.expr, source_key: str | None = None) -> None:
        if isinstance(node, ast.Call):
            self._handle_call(node, source_key)
            return
        if isinstance(node, ast.NamedExpr):
            self._walk_expression(node.value, source_key)
            inferred_type = self._infer_expression_type(node.value)
            self._bind_target(node.target, inferred_type)
            return
        if isinstance(node, ast.Lambda):
            self._walk_expression(node.body, source_key)
            return
        if isinstance(node, ast.Attribute):
            self._walk_expression(node.value, source_key)
            return
        if isinstance(node, ast.BoolOp):
            for value in node.values:
                self._walk_expression(value, source_key)
            return
        if isinstance(node, ast.BinOp):
            self._walk_expression(node.left, source_key)
            self._walk_expression(node.right, source_key)
            return
        if isinstance(node, ast.UnaryOp):
            self._walk_expression(node.operand, source_key)
            return
        if isinstance(node, ast.IfExp):
            self._walk_expression(node.test, source_key)
            self._walk_expression(node.body, source_key)
            self._walk_expression(node.orelse, source_key)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            self._walk_comprehension(node.generators, [node.elt], source_key)
            return
        if isinstance(node, ast.DictComp):
            self._walk_comprehension(node.generators, [node.key, node.value], source_key)
            return
        if isinstance(node, ast.Dict):
            for key in node.keys:
                if key is not None:
                    self._walk_expression(key, source_key)
            for value in node.values:
                self._walk_expression(value, source_key)
            return
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            for element in node.elts:
                self._walk_expression(element, source_key)
            return
        if isinstance(node, ast.Subscript):
            self._walk_expression(node.value, source_key)
            self._walk_expression(node.slice, source_key)
            return
        if isinstance(node, ast.Compare):
            self._walk_expression(node.left, source_key)
            for comparator in node.comparators:
                self._walk_expression(comparator, source_key)
            return
        if isinstance(node, ast.Await):
            self._walk_expression(node.value, source_key)
            return
        self._walk_generic(node, source_key)

    def _walk_generic(self, node: ast.AST, source_key: str | None = None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                self._walk_statement(child)
            elif isinstance(child, ast.expr):
                self._walk_expression(child, source_key)
            else:
                self._walk_generic(child, source_key)

    # ---- handlers ----

    def _handle_import(self, node: ast.Import) -> None:
        scope = self._current_scope()
        for alias in node.names:
            bound_name = alias.asname or alias.name.split(".")[0]
            bound_module = alias.name if alias.asname else alias.name.split(".")[0]
            scope.imports[bound_name] = ImportBinding(kind="module", module=bound_module)
            target_key = self._resolve_module_target(alias.name)
            self._emit_edge(
                source_key=scope.symbol_key,
                kind="IMPORTS",
                target_key=target_key,
                target_display=alias.name,
                line=node.lineno,
                column=node.col_offset,
                confidence="exact" if target_key is not None else "unknown",
            )

    def _handle_import_from(self, node: ast.ImportFrom) -> None:
        scope = self._current_scope()
        resolved_module = resolve_relative_module(self.module, self.module_is_package, node.module, node.level)
        if not resolved_module:
            resolved_module = node.module or ""

        for alias in node.names:
            if alias.name == "*":
                self._emit_edge(
                    source_key=scope.symbol_key,
                    kind="IMPORTS",
                    target_key=self._resolve_module_target(resolved_module),
                    target_display=resolved_module or "*",
                    line=node.lineno,
                    column=node.col_offset,
                    confidence="unknown",
                )
                continue

            bound_name = alias.asname or alias.name
            scope.imports[bound_name] = ImportBinding(kind="member", module=resolved_module, member=alias.name)
            target_key = self._resolve_member_target(resolved_module, alias.name)
            self._emit_edge(
                source_key=scope.symbol_key,
                kind="IMPORTS",
                target_key=target_key,
                target_display=dot_join(resolved_module, alias.name),
                line=node.lineno,
                column=node.col_offset,
                confidence="exact" if target_key is not None else "unknown",
            )

    def _handle_class(self, node: ast.ClassDef) -> None:
        current_scope = self._current_scope()
        current_scope.assigned_names.add(node.name)
        current_scope.imports.pop(node.name, None)
        class_key = symbol_key(self.module, self._next_qualname(node.name))

        for decorator in node.decorator_list:
            self._walk_expression(decorator, source_key=class_key)

        for base in node.bases:
            self._walk_expression(base, source_key=class_key)
            target_key = self._resolve_reference(base)
            self._emit_edge(
                source_key=class_key,
                kind="INHERITS",
                target_key=target_key,
                target_display=safe_unparse(base),
                line=getattr(base, "lineno", node.lineno),
                column=getattr(base, "col_offset", node.col_offset),
                confidence="exact" if target_key is not None else "unknown",
            )

        for keyword in node.keywords:
            self._walk_expression(keyword.value, source_key=class_key)

        self.scope_names.append(node.name)
        self.scopes.append(ScopeState(symbol_key=class_key, scope_kind=CLASS_KIND, class_key=class_key))
        self._walk_statements(node.body)
        self.scopes.pop()
        self.scope_names.pop()

    def _handle_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        current_scope = self._current_scope()
        current_scope.assigned_names.add(node.name)
        current_scope.imports.pop(node.name, None)
        function_key = symbol_key(self.module, self._next_qualname(node.name))
        direct_class_key = current_scope.symbol_key if current_scope.scope_kind == CLASS_KIND else None

        for decorator in node.decorator_list:
            self._walk_expression(decorator, source_key=function_key)

        if node.returns is not None:
            self._emit_annotation_edges(function_key, node.returns)
            self._walk_expression(node.returns, source_key=function_key)

        function_scope = ScopeState(
            symbol_key=function_key,
            scope_kind=METHOD_KIND if direct_class_key is not None else FUNCTION_KIND,
            class_key=direct_class_key,
        )
        for annotation_type in seed_function_scope(function_scope, node.args, self):
            self._emit_edge(
                source_key=function_key,
                kind=USES_KIND,
                target_key=annotation_type.target_key,
                target_display=annotation_type.target_display,
                line=annotation_type.line,
                column=annotation_type.column,
                confidence="exact",
            )
        classify_method_receiver(function_scope, node)

        self.scope_names.append(node.name)
        self.scopes.append(function_scope)
        self._walk_statements(node.body)
        self.scopes.pop()
        self.scope_names.pop()

    def _handle_assign(self, node: ast.Assign) -> None:
        self._walk_expression(node.value)
        inferred_type = self._infer_expression_type(node.value)
        for target in node.targets:
            self._bind_target(target, inferred_type)

    def _handle_ann_assign(self, node: ast.AnnAssign) -> None:
        inferred_type = self._resolve_annotation_type(node.annotation)
        source_key = self._current_scope().symbol_key
        self._emit_annotation_edges(source_key, node.annotation)
        if node.value is not None:
            self._walk_expression(node.value)
            inferred_type = inferred_type or self._infer_expression_type(node.value)
        self._bind_target(node.target, inferred_type)

    def _handle_for(self, node: ast.For | ast.AsyncFor) -> None:
        self._walk_expression(node.iter)
        self._bind_target(node.target, None)
        self._walk_statements(node.body)
        self._walk_statements(node.orelse)

    def _handle_with(self, node: ast.With | ast.AsyncWith) -> None:
        for item in node.items:
            self._walk_expression(item.context_expr)
            if item.optional_vars is not None:
                self._bind_target(item.optional_vars, None)
        self._walk_statements(node.body)

    def _handle_try(self, node: ast.Try) -> None:
        self._walk_statements(node.body)
        for handler in node.handlers:
            if handler.type is not None:
                self._walk_expression(handler.type)
            if handler.name:
                self._current_scope().assigned_names.add(handler.name)
            self._walk_statements(handler.body)
        self._walk_statements(node.orelse)
        self._walk_statements(node.finalbody)

    def _handle_call(self, node: ast.Call, source_key: str | None = None) -> None:
        source_key = source_key or self._current_scope().symbol_key
        self._walk_expression(node.func, source_key)
        for argument in node.args:
            self._walk_expression(argument, source_key)
        for keyword in node.keywords:
            if keyword.value is not None:
                self._walk_expression(keyword.value, source_key)

        target_key = self._resolve_callable(node.func)
        confidence = "exact" if target_key is not None else "unknown"
        self._emit_edge(
            source_key=source_key,
            kind="CALLS",
            target_key=target_key,
            target_display=safe_unparse(node.func),
            line=node.lineno,
            column=node.col_offset,
            confidence=confidence,
        )

    def _walk_comprehension(
        self,
        generators: list[ast.comprehension],
        result_nodes: list[ast.expr],
        source_key: str | None,
    ) -> None:
        outer_scope = self._current_scope()
        self.scopes.append(
            ScopeState(
                symbol_key=outer_scope.symbol_key,
                scope_kind=outer_scope.scope_kind,
                class_key=outer_scope.class_key,
            )
        )
        try:
            for generator in generators:
                self._walk_expression(generator.iter, source_key)
                self._bind_target(generator.target, None)
                for condition in generator.ifs:
                    self._walk_expression(condition, source_key)
            for result_node in result_nodes:
                self._walk_expression(result_node, source_key)
        finally:
            self.scopes.pop()

    # ---- edge emission ----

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

    # ---- type inference ----

    def _infer_expression_type(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return self._lookup_variable_type(node.id)
        if isinstance(node, ast.Call):
            target_key = self._resolve_callable(node.func)
            if target_key is None:
                return None
            symbol = self.project_index.get(target_key)
            if symbol is None:
                return None
            if symbol.kind == CLASS_KIND:
                return symbol.key
            return self.project_index.resolve_return_class(target_key)
        return None

    # ---- reference resolution ----

    def _resolve_callable(self, node: ast.expr) -> str | None:
        reference = self._resolve_reference(node)
        if reference is None or reference.startswith("module:"):
            return None
        return reference

    def _resolve_reference(self, node: ast.expr) -> str | None:
        parts = flatten_name_parts(node)
        if not parts:
            return None

        attribute_type = self._lookup_attribute_type(parts)
        if attribute_type is not None:
            candidate_kind = "symbol"
            candidate_value = attribute_type
            start_index = 2
        else:
            root = self._resolve_root(parts[0])
            if root is None:
                return None
            candidate_kind, candidate_value = root
            start_index = 1

        for attr_name in parts[start_index:]:
            stepped = self._step_candidate(candidate_kind, candidate_value, attr_name)
            if stepped is None:
                return None
            candidate_kind, candidate_value = stepped

        if candidate_kind == "symbol":
            return candidate_value
        if candidate_kind == "module":
            return module_key(candidate_value)
        return None

    def _resolve_root(self, name: str) -> tuple[str, str] | None:
        for scope in reversed(self.scopes):
            if name in scope.self_names or name in scope.cls_names:
                if scope.class_key is not None:
                    return ("symbol", scope.class_key)

            binding = scope.imports.get(name)
            if binding is not None:
                resolved = self._resolve_import_binding(binding)
                if resolved is not None:
                    return resolved

            if scope.scope_kind != CLASS_KIND:
                child_symbol = self.project_index.child(scope.symbol_key, name)
                if child_symbol is not None:
                    return ("symbol", child_symbol.key)

            variable_type = scope.variable_types.get(name)
            if variable_type is not None:
                return ("symbol", variable_type)

            if name in scope.assigned_names:
                return None

        return None

    def _resolve_import_binding(self, binding: ImportBinding) -> tuple[str, str] | None:
        if binding.kind == "module":
            return ("module", binding.module)

        module_candidate = dot_join(binding.module, binding.member)
        if self.project_index.has_module(module_candidate):
            return ("module", module_candidate)

        symbol_candidate = self.project_index.top_level(binding.module, binding.member)
        if symbol_candidate is not None:
            return ("symbol", symbol_candidate.key)

        return None

    def _step_candidate(self, candidate_kind: str, candidate_value: str, attr_name: str) -> tuple[str, str] | None:
        if candidate_kind == "module":
            next_module = dot_join(candidate_value, attr_name)
            if self.project_index.has_module(next_module):
                return ("module", next_module)

            symbol = self.project_index.top_level(candidate_value, attr_name)
            if symbol is not None:
                return ("symbol", symbol.key)
            return None

        if candidate_kind == "symbol":
            symbol = self.project_index.get(candidate_value)
            if symbol is None or symbol.kind != CLASS_KIND:
                return None

            child_symbol = self.project_index.child(symbol.key, attr_name)
            if child_symbol is not None:
                return ("symbol", child_symbol.key)
            return None

        return None

    def _resolve_annotation_type(self, node: ast.expr) -> str | None:
        resolved = self._resolve_reference(node)
        if resolved is None or resolved.startswith("module:"):
            return None

        symbol = self.project_index.get(resolved)
        if symbol is not None and symbol.kind == CLASS_KIND:
            return symbol.key
        return None

    def _emit_annotation_edges(self, source_key: str, node: ast.expr) -> None:
        for target in self._annotation_targets(node):
            self._emit_edge(
                source_key=source_key,
                kind=USES_KIND,
                target_key=target.target_key,
                target_display=target.target_display,
                line=target.line,
                column=target.column,
                confidence="exact",
            )

    def _annotation_targets(self, node: ast.expr) -> list[AnnotationTarget]:
        targets: list[AnnotationTarget] = []
        seen: set[tuple[str, int, int]] = set()

        for expression in walk_annotation_expressions(node):
            target_key = self._resolve_annotation_type(expression)
            if target_key is None:
                continue
            edge_key = (target_key, expression.lineno, expression.col_offset)
            if edge_key in seen:
                continue
            seen.add(edge_key)
            targets.append(
                AnnotationTarget(
                    target_key=target_key,
                    target_display=safe_unparse(expression),
                    line=expression.lineno,
                    column=expression.col_offset,
                )
            )

        return targets

    def _resolve_module_target(self, module_name: str) -> str | None:
        module_symbol = self.project_index.module_symbol(module_name)
        return module_symbol.key if module_symbol is not None else None

    def _resolve_member_target(self, module_name: str, member: str) -> str | None:
        module_candidate = dot_join(module_name, member)
        module_symbol = self.project_index.module_symbol(module_candidate)
        if module_symbol is not None:
            return module_symbol.key

        symbol = self.project_index.top_level(module_name, member)
        if symbol is not None:
            return symbol.key
        return None

    def _lookup_variable_type(self, name: str) -> str | None:
        for scope in reversed(self.scopes):
            if name in scope.variable_types:
                return scope.variable_types[name]
            if name in scope.assigned_names:
                return None
        return None

    def _lookup_attribute_type(self, parts: list[str]) -> str | None:
        if len(parts) < 2:
            return None

        root_name, attribute_name = parts[0], parts[1]
        for scope in reversed(self.scopes):
            attribute_type = scope.attribute_types.get((root_name, attribute_name))
            if attribute_type is not None:
                return attribute_type
        return None

    def _bind_target(self, node: ast.AST, inferred_type: str | None) -> None:
        if isinstance(node, ast.Name):
            self._current_scope().assigned_names.add(node.id)
            self._current_scope().imports.pop(node.id, None)
            if inferred_type is not None:
                self._current_scope().variable_types[node.id] = inferred_type
            else:
                self._current_scope().variable_types.pop(node.id, None)
            return

        if isinstance(node, (ast.Tuple, ast.List)):
            for element in node.elts:
                self._bind_target(element, None)
            return

        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            key = (node.value.id, node.attr)
            if inferred_type is not None:
                self._current_scope().attribute_types[key] = inferred_type
            else:
                self._current_scope().attribute_types.pop(key, None)

    def _current_scope(self) -> ScopeState:
        return self.scopes[-1]

    def _next_qualname(self, name: str) -> str:
        return ".".join([*self.scope_names, name])


@dataclass(slots=True, frozen=True)
class AnnotationTarget:
    target_key: str
    target_display: str
    line: int
    column: int


def seed_function_scope(
    scope: ScopeState,
    args: ast.arguments,
    collector: RelationCollector,
) -> list[AnnotationTarget]:
    annotation_targets: list[AnnotationTarget] = []
    positional = list(args.posonlyargs) + list(args.args)

    for argument in positional:
        scope.assigned_names.add(argument.arg)
        resolved_type = collector._resolve_annotation_type(argument.annotation) if argument.annotation is not None else None
        if resolved_type is not None:
            scope.variable_types[argument.arg] = resolved_type
        if argument.annotation is not None:
            annotation_targets.extend(collector._annotation_targets(argument.annotation))

    if args.vararg is not None:
        scope.assigned_names.add(args.vararg.arg)

    for keyword_argument in args.kwonlyargs:
        scope.assigned_names.add(keyword_argument.arg)
        resolved_type = collector._resolve_annotation_type(keyword_argument.annotation) if keyword_argument.annotation is not None else None
        if resolved_type is not None:
            scope.variable_types[keyword_argument.arg] = resolved_type
        if keyword_argument.annotation is not None:
            annotation_targets.extend(collector._annotation_targets(keyword_argument.annotation))

    if args.kwarg is not None:
        scope.assigned_names.add(args.kwarg.arg)

    return annotation_targets


def walk_annotation_expressions(node: ast.expr):
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.expr):
            yield from walk_annotation_expressions(child)


def classify_method_receiver(scope: ScopeState, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
    if scope.class_key is None:
        return

    positional = list(node.args.posonlyargs) + list(node.args.args)
    if not positional:
        return

    first_argument = positional[0].arg
    decorator_names = {safe_unparse(decorator) for decorator in node.decorator_list}
    if "classmethod" in decorator_names:
        scope.cls_names.add(first_argument)
        return
    if "staticmethod" in decorator_names:
        return
    scope.self_names.add(first_argument)
