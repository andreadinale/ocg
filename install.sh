#!/usr/bin/env bash
set -euo pipefail

PYTHON="${PYTHON:-python3}"
SKILL_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills/ocg"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "error: $PYTHON not found. Install Python 3.10+ first." >&2
    exit 1
fi

MAJOR=$("$PYTHON" -c "import sys; print(sys.version_info.major)")
MINOR=$("$PYTHON" -c "import sys; print(sys.version_info.minor)")

if [ "$MAJOR" -lt 3 ] || [ "$MAJOR" -eq 3 ] && [ "$MINOR" -lt 10 ]; then
    echo "error: Python 3.10+ required, found $MAJOR.$MINOR" >&2
    exit 1
fi

if ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
    echo "Bootstrapping pip..."
    if "$PYTHON" -m ensurepip --upgrade 2>/dev/null; then
        : 
    else
        TMP="$(mktemp)"
        curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$TMP"
        "$PYTHON" "$TMP" --user --break-system-packages 2>/dev/null || "$PYTHON" "$TMP" --user
        rm -f "$TMP"
    fi
fi

echo "Installing or updating ocg..."
if "$PYTHON" -m pip install --user --break-system-packages "$SCRIPT_DIR" 2>/dev/null; then
    :
elif "$PYTHON" -m pip install --user "$SCRIPT_DIR" 2>/dev/null; then
    :
else
    echo "error: pip install failed" >&2
    exit 1
fi

mkdir -p "$SKILL_DIR"
cp "$SCRIPT_DIR/SKILL.md" "$SKILL_DIR/SKILL.md"
echo "Skill installed to $SKILL_DIR/SKILL.md"

LOCAL_BIN="$HOME/.local/bin"
if : >/dev/null 2>&1 <<EOF
    export PATH="$LOCAL_BIN:\$PATH"
    ocg stats </dev/null >/dev/null 2>&1
EOF
then
    OCG_CMD="ocg"
else
    OCG_CMD="python3 -m ocg"
fi

echo ""
echo "Done. Run: $OCG_CMD stats"
echo "This updates both the ocg package and the global OpenCode skill."
echo "Restart OpenCode if it is already running."
