# ocg

`ocg` is a small local code graph for Python projects.

It is designed to stay simple:

- standard library only at runtime
- no daemon
- no source code stored in the database
- fast text output for coding agents
- complements `grep`, `read`, and `glob` instead of replacing them

## Requirements

- Python 3.10+
- the shell must expose that interpreter as `python3` (overridable via `PYTHON`)

`ocg` does not need the project's dependencies installed. It only needs a
Python version that can parse the project's syntax.

Once installed, `python -m ocg` works from the project root or any subdirectory
inside the project being analyzed. If `~/.local/bin` is on `PATH`, the `ocg`
console script is also available.

## Install

### Quick install (recommended)

Run the provided installer from the checkout root:

```bash
bash install.sh
```

The script:

1. Checks that Python 3.10+ is available (uses `python3` by default,
   overridable via the `PYTHON` environment variable)
2. Bootstraps `pip` if missing (`ensurepip`, then `get-pip.py` as fallback)
3. Installs the `ocg` package with `pip install --user`
4. Copies `SKILL.md` into the global OpenCode skill directory
5. Prints the command to verify the installation

Restart OpenCode if it is already running.

### Manual install

Install the package into the same Python that OpenCode will use:

```bash
python3 -m pip install --user .
```

If `pip` is missing:

```bash
python3 -m ensurepip --upgrade
```

Then install the skill for OpenCode:

```bash
mkdir -p ~/.config/opencode/skills/ocg
cp SKILL.md ~/.config/opencode/skills/ocg/SKILL.md
```

## Runtime Model

The skill should always call:

```bash
python -m ocg ...
```

This keeps environment selection simple:

- if OpenCode was started inside a virtualenv, `python` is that virtualenv
- otherwise `python` is the system interpreter

`ocg` discovers the project root by walking upward from the current directory
until it finds one of:

- `.git`
- `.hg`
- `.svn`
- `.opencode`
- `pyproject.toml`

The SQLite index is stored per project at:

```text
<project-root>/.opencode/codegraph/index.sqlite
```

So a global install of the tool still keeps one database per repository.

## Commands

```text
python -m ocg init
python -m ocg sync [--full]
python -m ocg stats
python -m ocg symbol <query>
python -m ocg callers <query>
python -m ocg callees <query>
python -m ocg impact <query>
```

- `init` — create the local SQLite index
- `sync` — scan files and update the index; `--full` forces a complete rebuild
- `stats` — show file, symbol, and edge counts
- `symbol` — resolve a symbol and show its parameters and return type
- `callers` — show what calls or references a symbol
- `callees` — show what a symbol calls or references
- `impact` — show transitive upstream impact of changing a symbol

## Development

Run tests with:

```bash
python -m unittest discover -s tests
```