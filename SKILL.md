---
name: ocg
description: Use when you need to find which symbols call or are called by a specific named Python or PHP symbol, or what code is transitively impacted by changing it. Prefer `python -m ocg` first, then `glob` or `grep` only on the narrowed scope.
---

# OCG

## When NOT to use

- The task needs implementation details from inside a function body, not just
  the graph of relationships.
- The task is about files outside Python or PHP.
- The user needs an exact raw text or regex search across the whole repository.
- The graph result is ambiguous or unresolved and direct file reading is faster.
- The user asks broad architecture questions like "how does the system work?"
  — use file reads and grep instead.

## When to use

- The user asks who calls a specific named function or method.
- The user asks what a specific named function or method calls.
- The user asks what code is impacted by changing a specific named symbol.
- The user is preparing a refactor and needs to map the dependency neighborhood
  of a specific named symbol first.

## Commands

Once OCG is installed for the current `python`, run commands from the project
root or any subdirectory inside the project.

- `python -m ocg symbol <query>`
- `python -m ocg callers <query>`
- `python -m ocg callees <query>`
- `python -m ocg impact <query>`
- `python -m ocg stats`

Do not run `python -m ocg sync` first unless debugging. Semantic commands
already auto-sync the graph.

Do not run `python -m ocg init` unless explicitly needed. The database is
created automatically on first use.

If `python -m ocg` fails with `No module named ocg`, the tool is not installed
for the `python` visible in this session.

After updating `ocg`, restart OpenCode so it reloads the latest copy of this
skill.

## Query format

Queries match against `module.function`, `ClassName.method`,
`Namespace\\Class.method`, `Namespace\\function_name`, or short names like
`function_name`. Use the most specific full name when a short name is
ambiguous.

Examples: `service.run`, `Formatter.render`, `build_formatter`

Do not pass file paths, natural language, or questions as queries.

If `python -m ocg symbol <query>` returns multiple `MATCH` rows, rerun with a
more specific full name.

## Usage rules

- Use `python -m ocg` as the first pass for questions about named Python
  symbols and their relationships.
- The `python` command decides which OCG install is used. If the user launched
  the agent inside a virtualenv, `python` usually points there; otherwise it
  usually points to the system interpreter.
- Use `glob`, `grep`, and direct file reads only after `ocg` has narrowed the
  symbols or files, unless the user explicitly asked for raw text search.
- After using `ocg`, read only the files that the result points to.
- Treat graph results as strong evidence, not absolute truth.
- For decorators, framework hooks, registries, dynamic imports, and string-based
  lookups, verify with `grep` or file reads before claiming code is unused.
- `callers` is intentionally broad: it shows upstream semantic references,
  including direct call sites, importers, inheritors, and type uses.
- Empty `callers` output does not mean code is dead. Always verify with `grep`
  for decorators, CLI entrypoints, test imports, framework hooks, and
  string-based lookups before concluding code is unused.

## Combined workflows

### Impact analysis

1. Resolve the symbol with `python -m ocg symbol <query>`.
2. Use `impact` to map the transitive upstream neighborhood.
3. Read only the files that appear in the graph output.
4. Summarize the result using both the graph and the source.

### Narrowing before grep

1. Use `symbol`, `callers`, or `callees` to identify the relevant modules and
   function names.
2. Use `grep` or file reads only on those files and symbols.

## Output interpretation

- `SYMBOL` describes one resolved symbol.
- `MATCH` means the query is ambiguous — rerun with a more specific full name.
- `CALLER` shows direct semantic call edges.
- `IMPORTER` shows import edges returned by `callers`.
- `INHERITOR` shows classes that extend or implement the target.
- `USES` shows type-annotation usage (a class used as a parameter type, return
  type, or variable annotation).
- `CALLEE` shows semantic call edges.
- `IMPACT` shows transitive upstream impact.
- `confidence=exact` means the target was resolved confidently.
- `external=1` or a textual target means the call is unresolved or external.

## Limits

- The graph supports Python and pragmatic PHP.
- Python support is stronger than PHP support.
- Dynamic Python and PHP patterns may remain unresolved.
- The database stores metadata and relationships, not source code.
- Use direct file reads when exact implementation details matter.
- `USES` edges track Python annotations and PHP type hints, but do not track
  string-based references or framework magic.
