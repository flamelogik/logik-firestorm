#!/bin/bash
# setup_mcp_client.sh
# Sets up the Logik Firestorm server for the user running it, from this folder:
#   1. a private Python environment in ~/.logik_firestorm/venv with the server installed
#   2. registration with an AI assistant (Claude Code unless told otherwise)
#
# Without a copy of this folder, `uvx logik-firestorm connect` does the same job.
# Run it once per user per workstation; again to pick up a newer server. No sudo.
# The bridge inside Flame is separate: see install_bridge.sh.
#
#   ./setup_mcp_client.sh                    install a copy of the server, register with Claude Code
#   ./setup_mcp_client.sh --client codex     register with another assistant instead (repeatable;
#                                            claude-code, claude-desktop, cursor, vscode, codex, gemini)
#   ./setup_mcp_client.sh --all              register with every assistant found
#   ./setup_mcp_client.sh --scope local      Claude Code: this folder only (default: user, every folder)
#   ./setup_mcp_client.sh --editable         run the server straight from this folder (development)

REPO="$(cd "$(dirname "$0")" && pwd)"
VENV="$HOME/.logik_firestorm/venv"
EDITABLE=""
SCOPE="user"
CLIENTS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --editable) EDITABLE="-e" ;;
        --scope) SCOPE="$2"; shift ;;
        --client) CLIENTS+=(--client "$2"); shift ;;
        --all) CLIENTS+=(--all) ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done
[ ${#CLIENTS[@]} -eq 0 ] && CLIENTS=(--client claude-code)

# The server needs Python 3.10 or later; macOS's own /usr/bin/python3 is older.
PY=""
for candidate in "$PYTHON" python3 /opt/homebrew/bin/python3 \
                 /opt/homebrew/Caskroom/miniconda/base/bin/python3 "$HOME/miniconda3/bin/python3" \
                 /usr/local/bin/python3 /usr/bin/python3; do
    [ -n "$candidate" ] || continue
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "No Python 3.10 or later found. Install one (for example: brew install python)," >&2
    echo "or point at one with: PYTHON=/path/to/python3 $0" >&2
    exit 1
fi

echo "==> Setting up the Logik Firestorm server for $(id -un) on $(hostname -s)"
echo "    Python : $PY ($("$PY" --version 2>&1))"
echo "    Server : $VENV"

mkdir -p "$HOME/.logik_firestorm" && chmod 700 "$HOME/.logik_firestorm" || exit 1
"$PY" -m venv "$VENV" || exit 1
if ! "$VENV/bin/pip" install --quiet --disable-pip-version-check --upgrade $EDITABLE "$REPO"; then
    echo "Installing the server failed." >&2
    exit 1
fi
if [ ! -x "$VENV/bin/logik-firestorm" ]; then
    echo "The install finished but $VENV/bin/logik-firestorm is missing." >&2
    exit 1
fi
echo "    Installed logik-firestorm"

echo ""
# Registers with the assistant(s), and removes the old Flame MCP install if there is one
"$VENV/bin/logik-firestorm" connect --scope "$SCOPE" "${CLIENTS[@]}" || exit 1

echo ""
if [ -f "$HOME/.logik_firestorm/token" ]; then
    echo "    Bridge token found. Start Flame, then ask your assistant which project is open."
else
    echo "    No bridge token yet. Flame writes it the first time the bridge starts for you:"
    echo "    start Flame and load a project, then ask your assistant which project is open."
fi
