#!/bin/bash
# install_bridge.sh
# Copies the bridge into a Flame Python hooks folder. No sudo, and nothing
# inside the Flame build is touched, so the install survives Flame updates.
#
# It installs into the Python hooks folder Flame uses: the "python" folder of the
# shared folder named in /opt/Autodesk/cfg/sysconfig.cfg (following its link to a
# shared sysconfig.cfg), or /opt/Autodesk/shared/python. Set FIRESTORM_HOOKS_DIR
# to install somewhere else. Works on macOS and Linux.

set -e

detect_hooks_dir() {
    python3 - <<'PY' 2>/dev/null || echo /opt/Autodesk/shared/python
import json, os
def find(o, k):
    if isinstance(o, dict):
        if k in o: return o[k]
        for v in o.values():
            r = find(v, k)
            if r is not None: return r
path, seen, shared = "/opt/Autodesk/cfg/sysconfig.cfg", set(), None
while path and path not in seen and os.path.isfile(path):
    seen.add(path)
    cfg = json.load(open(path))
    folders = find(cfg, "shared_folders")
    if isinstance(folders, dict) and folders.get("default"):
        shared = folders["default"]
        break
    versions = find(cfg, "versions")
    path = next(iter(versions.values()), None) if isinstance(versions, dict) and versions else None
print(os.path.join(shared, "python") if shared else "/opt/Autodesk/shared/python")
PY
}

HOOKS_DIR="${FIRESTORM_HOOKS_DIR:-$(detect_hooks_dir)}"
DEST_DIR="$HOOKS_DIR/logik_firestorm"
STAGING_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ ! -d "$HOOKS_DIR" ]; then
    echo "Hooks folder not found: $HOOKS_DIR" >&2
    exit 1
fi

echo "==> Installing Logik Firestorm bridge files..."
echo "    Source : $STAGING_DIR"
echo "    Dest   : $DEST_DIR"
echo ""

mkdir -p "$DEST_DIR/web"
for f in firestorm_hook.py firestorm_bridge.py firestorm_config.example.json web/dashboard.html web/dashboard.css web/dashboard.js web/docs.html web/docs.css web/docs.js; do
    cp "$STAGING_DIR/$f" "$DEST_DIR/$f"
    echo "    Copied $f"
done

# The pages used to live in web_ui.py
if [ -f "$DEST_DIR/web_ui.py" ]; then
    rm -f "$DEST_DIR/web_ui.py"
    echo "    Removed old web_ui.py"
fi

# Before the rename this was "Flame MCP", in a flame_mcp folder. Flame would load both.
if [ -f "$HOOKS_DIR/flame_mcp/flame_mcp_hook.py" ]; then
    rm -rf "$HOOKS_DIR/flame_mcp"
    echo "    Removed the old flame_mcp folder (Flame MCP)"
fi

# Earlier versions kept the token and settings in ~/.logik_firestorm. Move this
# user's folder to ~/.config/logik_firestorm, with the bridge's own code
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import firestorm_bridge as b
n = b.prepare_config_dir()
n and print("    " + n)' "$STAGING_DIR" || echo "    Could not move ~/.logik_firestorm to ~/.config/logik_firestorm" >&2

echo ""
echo "==> Bridge files installed."
echo "    Restart Flame, or use Rescan Python Hooks, to load them."
if [ -f "$DEST_DIR/firestorm_config.json" ]; then
    echo "    Site settings: $DEST_DIR/firestorm_config.json (left as it was)."
else
    echo "    It starts for every user and host. To limit that, copy"
    echo "    firestorm_config.example.json to $DEST_DIR/firestorm_config.json and edit it."
fi

# Earlier versions patched hook files inside the Flame build itself
for old in /opt/Autodesk/flame_*/python/firestorm_bridge.py; do
    [ -f "$old" ] || continue
    d="$(dirname "$old")"
    echo ""
    echo "!!  An old copy of the bridge is still installed in $d"
    echo "    Remove it and restore Autodesk's hook files with:"
    echo "    sudo sh -c 'cd \"$d\" && mv hook.py.orig hook.py && mv custom_actions_hook.py.orig custom_actions_hook.py && rm -f firestorm_bridge.py web_ui.py'"
done
