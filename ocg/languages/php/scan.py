"""A tiny PHP scanner.

This is intentionally not a full parser. It strips comments and strings,
tracks brace depth, and extracts only the declarations and call patterns that
are useful for a coding agent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


CLASS_PATTERN = re.compile(
    r"(?:final\s+|abstract\s+)?(class|interface|trait)\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"(?P<tail>[^\{;]*)\{",
    re.MULTILINE,
)
TOP_LEVEL_FUNCTION_PATTERN = re.compile(
    r"function\s+&?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\((?P<params>.*?)\)"
    r"\s*(?::\s*(?P<return>[^\{;]+))?\s*\{",
    re.MULTILINE | re.DOTALL,
)
METHOD_PATTERN = re.compile(
    r"(?:public|protected|private|static|abstract|final|\s)+function\s+&?\s*"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*\((?P<params>.*?)\)"
    r"\s*(?::\s*(?P<return>[^\{;]+))?\s*(?P<body>[\{;])",
    re.MULTILINE | re.DOTALL,
)
USE_PATTERN = re.compile(r"\buse\s+([^;]+);", re.MULTILINE)
NAMESPACE_PATTERN = re.compile(r"\bnamespace\s+([A-Za-z_\\][A-Za-z0-9_\\]*)\s*;", re.MULTILINE)


@dataclass(slots=True)
class UseDecl:
    kind: str
    target: str
    alias: str
    line: int
    column: int


@dataclass(slots=True)
class FunctionDecl:
    name: str
    params_text: str
    return_text: str
    line: int
    column: int
    body_start: int
    body_end: int
    is_method: bool


@dataclass(slots=True)
class ClassDecl:
    kind: str
    name: str
    line: int
    column: int
    body_start: int
    body_end: int
    extends: str = ""
    implements: list[str] = field(default_factory=list)
    methods: list[FunctionDecl] = field(default_factory=list)


@dataclass(slots=True)
class ModuleDecl:
    namespace: str
    uses: list[UseDecl]
    classes: list[ClassDecl]
    functions: list[FunctionDecl]
    sanitized: str
    line_starts: list[int]


def scan_module(source: str) -> ModuleDecl:
    sanitized = sanitize_source(source)
    line_starts = build_line_starts(source)
    depths = build_brace_depths(sanitized)
    namespace = ""
    namespace_match = NAMESPACE_PATTERN.search(sanitized)
    if namespace_match is not None:
        namespace = namespace_match.group(1).strip("\\")

    uses: list[UseDecl] = []
    for match in USE_PATTERN.finditer(sanitized):
        if depths[match.start()] != 0:
            continue
        line, column = line_col(line_starts, match.start())
        uses.extend(parse_use_clause(match.group(1).strip(), line, column))

    classes: list[ClassDecl] = []
    class_ranges: list[tuple[int, int]] = []
    for match in CLASS_PATTERN.finditer(sanitized):
        if depths[match.start()] != 0:
            continue
        open_brace = sanitized.find("{", match.start())
        if open_brace < 0:
            continue
        close_brace = find_matching_brace(sanitized, open_brace)
        if close_brace < 0:
            continue
        tail = match.group("tail") or ""
        line, column = line_col(line_starts, match.start(2))
        class_decl = ClassDecl(
            kind=match.group(1),
            name=match.group(2),
            line=line,
            column=column,
            body_start=open_brace + 1,
            body_end=close_brace,
            extends=extract_extends(tail),
            implements=extract_implements(tail),
        )
        class_decl.methods = scan_methods(sanitized, line_starts, class_decl.body_start, class_decl.body_end)
        classes.append(class_decl)
        class_ranges.append((match.start(), close_brace))

    functions: list[FunctionDecl] = []
    function_ranges: list[tuple[int, int]] = []
    for match in TOP_LEVEL_FUNCTION_PATTERN.finditer(sanitized):
        if is_inside_ranges(match.start(), class_ranges):
            continue
        if is_inside_ranges(match.start(), function_ranges):
            continue
        open_brace = sanitized.find("{", match.start())
        if open_brace < 0:
            continue
        close_brace = find_matching_brace(sanitized, open_brace)
        if close_brace < 0:
            continue
        line, column = line_col(line_starts, match.start(1))
        functions.append(
            FunctionDecl(
                name=match.group(1),
                params_text=(match.group("params") or "").strip(),
                return_text=(match.group("return") or "").strip(),
                line=line,
                column=column,
                body_start=open_brace + 1,
                body_end=close_brace,
                is_method=False,
            )
        )
        function_ranges.append((match.start(), close_brace))

    return ModuleDecl(
        namespace=namespace,
        uses=uses,
        classes=classes,
        functions=functions,
        sanitized=sanitized,
        line_starts=line_starts,
    )


def scan_methods(sanitized: str, line_starts: list[int], body_start: int, body_end: int) -> list[FunctionDecl]:
    body = sanitized[body_start:body_end]
    depths = build_brace_depths(body)
    methods: list[FunctionDecl] = []

    for match in METHOD_PATTERN.finditer(body):
        if depths[match.start()] != 0:
            continue
        marker = match.group("body")
        absolute_start = body_start + match.start(1)
        line, column = line_col(line_starts, absolute_start)
        open_brace = body_start + body.find("{", match.start()) if marker == "{" else -1
        close_brace = find_matching_brace(sanitized, open_brace) if open_brace >= 0 else -1
        methods.append(
            FunctionDecl(
                name=match.group(1),
                params_text=(match.group("params") or "").strip(),
                return_text=(match.group("return") or "").strip(),
                line=line,
                column=column,
                body_start=open_brace + 1 if open_brace >= 0 else -1,
                body_end=close_brace,
                is_method=True,
            )
        )

    return methods


def sanitize_source(source: str) -> str:
    chars = list(source)
    index = 0
    length = len(chars)
    result: list[str] = []

    while index < length:
        current = chars[index]
        nxt = chars[index + 1] if index + 1 < length else ""

        if current == "#":
            while index < length and chars[index] != "\n":
                result.append(" ")
                index += 1
            continue

        if current == "/" and nxt == "/":
            result.extend([" ", " "])
            index += 2
            while index < length and chars[index] != "\n":
                result.append(" ")
                index += 1
            continue

        if current == "/" and nxt == "*":
            result.extend([" ", " "])
            index += 2
            while index < length:
                if chars[index] == "*" and index + 1 < length and chars[index + 1] == "/":
                    result.extend([" ", " "])
                    index += 2
                    break
                result.append("\n" if chars[index] == "\n" else " ")
                index += 1
            continue

        if current in {"'", '"'}:
            quote = current
            result.append(" ")
            index += 1
            while index < length:
                ch = chars[index]
                if ch == "\\":
                    result.append(" ")
                    index += 1
                    if index < length:
                        result.append("\n" if chars[index] == "\n" else " ")
                        index += 1
                    continue
                result.append("\n" if ch == "\n" else " ")
                index += 1
                if ch == quote:
                    break
            continue

        result.append(current)
        index += 1

    return "".join(result)


def build_line_starts(source: str) -> list[int]:
    starts = [0]
    for index, char in enumerate(source):
        if char == "\n":
            starts.append(index + 1)
    return starts


def line_col(line_starts: list[int], position: int) -> tuple[int, int]:
    line = 1
    low = 0
    high = len(line_starts) - 1
    while low <= high:
        middle = (low + high) // 2
        if line_starts[middle] <= position:
            line = middle + 1
            low = middle + 1
        else:
            high = middle - 1
    return line, position - line_starts[line - 1]


def build_brace_depths(text: str) -> list[int]:
    depths = [0] * (len(text) + 1)
    depth = 0
    for index, char in enumerate(text):
        depths[index] = depth
        if char == "{":
            depth += 1
        elif char == "}" and depth > 0:
            depth -= 1
    depths[len(text)] = depth
    return depths


def find_matching_brace(text: str, open_brace: int) -> int:
    depth = 0
    for index in range(open_brace, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def extract_extends(tail: str) -> str:
    match = re.search(r"\bextends\s+([A-Za-z_\\][A-Za-z0-9_\\]*)", tail)
    return match.group(1) if match is not None else ""


def extract_implements(tail: str) -> list[str]:
    match = re.search(r"\bimplements\s+([^\{]+)$", tail)
    if match is None:
        return []
    return [item.strip() for item in match.group(1).split(",") if item.strip()]


def split_parameters(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    paren = 0
    bracket = 0
    brace = 0
    for char in text:
        if char == "," and paren == 0 and bracket == 0 and brace == 0:
            part = "".join(current).strip()
            if part:
                parts.append(part)
            current = []
            continue
        current.append(char)
        if char == "(":
            paren += 1
        elif char == ")" and paren > 0:
            paren -= 1
        elif char == "[":
            bracket += 1
        elif char == "]" and bracket > 0:
            bracket -= 1
        elif char == "{":
            brace += 1
        elif char == "}" and brace > 0:
            brace -= 1
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_parameter(part: str) -> tuple[str, str, str, bool]:
    has_default = "=" in part
    left = part.split("=", 1)[0].strip()
    match = re.search(r"(\.\.\.)?\s*(\$[A-Za-z_][A-Za-z0-9_]*)", left)
    if match is None:
        return "", "", "", has_default
    name = match.group(2)[1:]
    annotation = left[: match.start()].strip()
    kind = "vararg" if match.group(1) else "positional_or_keyword"
    return name, kind, annotation, has_default


def parse_use_clause(clause: str, line: int, column: int) -> list[UseDecl]:
    if clause.startswith("const "):
        return []

    kind = "class"
    lowered = clause.lower()
    if lowered.startswith("function "):
        kind = "function"
        clause = clause[9:].strip()

    if "{" not in clause:
        target, alias = parse_use_target(clause)
        return [UseDecl(kind=kind, target=target, alias=alias, line=line, column=column)]

    prefix, _, tail = clause.partition("{")
    inner, _, _rest = tail.partition("}")
    prefix = prefix.strip().rstrip("\\")
    decls: list[UseDecl] = []
    for item in inner.split(","):
        part = item.strip()
        if not part:
            continue
        target, alias = parse_use_target(part)
        full_target = f"{prefix}\\{target}" if prefix else target
        decls.append(UseDecl(kind=kind, target=full_target, alias=alias, line=line, column=column))
    return decls


def parse_use_target(text: str) -> tuple[str, str]:
    alias = text.rsplit("\\", 1)[-1].strip()
    parts = re.split(r"\s+as\s+", text, maxsplit=1, flags=re.IGNORECASE)
    target = parts[0].strip().strip("\\")
    if len(parts) == 2:
        alias = parts[1].strip()
    return target, alias


def is_inside_ranges(position: int, ranges: list[tuple[int, int]]) -> bool:
    for start, end in ranges:
        if start <= position <= end:
            return True
    return False
