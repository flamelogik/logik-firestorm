"""
logik-firestorm command line.

  logik-firestorm [--tools core]      run the MCP server on stdio (what an assistant starts);
                                      --tools core offers about 25 essential tools, for small models
  logik-firestorm connect             list the assistants found here, and print a config snippet
  logik-firestorm connect --client X  register the server with assistant X (repeatable)
  logik-firestorm connect --all       register with every assistant found
  logik-firestorm install-bridge      install the bridge into Flame's Python hooks folder
  logik-firestorm --version

Assistants: claude-code, claude-desktop, cursor, vscode, codex, gemini. Each is
registered under the name "firestorm". A config file is backed up (".bak") before
it is changed, and one that isn't plain JSON is left alone with a snippet printed.
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version

NAME = "firestorm"
PACKAGE = "logik-firestorm"
# Where uvx fetches the package from. Not on PyPI yet, so from GitHub.
SOURCE = "git+https://github.com/flamelogik/logik-firestorm"
HOME = os.path.expanduser("~")
SYSCONFIG = "/opt/Autodesk/cfg/sysconfig.cfg"


def _version() -> str:
    try:
        return version(PACKAGE)
    except PackageNotFoundError:
        return "unknown"


# ---------------------------------------------------------------------------
# How an assistant should start this server
# ---------------------------------------------------------------------------

def launch_command() -> list:
    """The command line an assistant should run to start this server.

    Run from an installed copy (`uv tool install`, a venv), that copy's own
    executable. Run through uvx, whose environments live in uv's cache and come and
    go, uvx itself, from the same source."""
    exe = os.path.abspath(sys.argv[0])
    ephemeral = "archive-v" in sys.prefix or re.search(r"[/\\]\.?cache[/\\]uv[/\\]", sys.prefix)
    if not ephemeral and os.path.isfile(exe) and os.access(exe, os.X_OK) and os.path.basename(exe) == PACKAGE:
        return [exe]
    return ["uvx", "--from", os.environ.get("FIRESTORM_SOURCE") or SOURCE, PACKAGE]


# ---------------------------------------------------------------------------
# Assistants
# ---------------------------------------------------------------------------

def _claude_cli():
    return shutil.which("claude") or (os.path.join(HOME, ".local/bin/claude")
                                      if os.access(os.path.join(HOME, ".local/bin/claude"), os.X_OK) else None)


def _mac_app(name):
    return sys.platform == "darwin" and (os.path.isdir(f"/Applications/{name}.app")
                                         or os.path.isdir(os.path.join(HOME, "Applications", f"{name}.app")))


CLAUDE_DESKTOP_CONFIG = (os.path.join(HOME, "Library/Application Support/Claude/claude_desktop_config.json")
                         if sys.platform == "darwin" else os.path.join(HOME, ".config/Claude/claude_desktop_config.json"))

CLIENTS = {
    "claude-code": ("Claude Code", lambda: _claude_cli() is not None),
    "claude-desktop": ("Claude Desktop", lambda: _mac_app("Claude") or os.path.isfile(CLAUDE_DESKTOP_CONFIG)),
    "cursor": ("Cursor", lambda: _mac_app("Cursor") or os.path.isdir(os.path.join(HOME, ".cursor"))),
    "vscode": ("VS Code", lambda: shutil.which("code") is not None),
    "codex": ("Codex CLI", lambda: shutil.which("codex") is not None or os.path.isdir(os.path.join(HOME, ".codex"))),
    "gemini": ("Gemini CLI", lambda: shutil.which("gemini") is not None or os.path.isdir(os.path.join(HOME, ".gemini"))),
}


def snippet(cmd) -> str:
    return json.dumps({"mcpServers": {NAME: {"command": cmd[0], "args": cmd[1:]}}}, indent=2)


def _json_config(path, cmd):
    """Add or replace mcpServers.firestorm in a JSON config file."""
    data = {}
    if os.path.exists(path):
        try:
            with open(path) as f:
                text = f.read()
            data = json.loads(text) if text.strip() else {}
        except ValueError:
            raise RuntimeError(f"{path} is not plain JSON, so it was left alone. Add this yourself:\n{snippet(cmd)}")
        shutil.copy2(path, path + ".bak")
    if not isinstance(data, dict):
        raise RuntimeError(f"{path} is not a JSON object, so it was left alone.")
    data.setdefault("mcpServers", {})[NAME] = {"command": cmd[0], "args": cmd[1:]}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    return f"wrote {path}"


def _codex(cmd):
    """Add or replace [mcp_servers.firestorm] in ~/.codex/config.toml."""
    path = os.path.join(HOME, ".codex", "config.toml")
    text = ""
    if os.path.exists(path):
        with open(path) as f:
            text = f.read()
        shutil.copy2(path, path + ".bak")
    # Drop an existing [mcp_servers.firestorm] table (up to the next table header)
    text = re.sub(r"(?ms)^\[mcp_servers\.%s\]\n.*?(?=^\[|\Z)" % NAME, "", text).rstrip()
    block = "[mcp_servers.%s]\ncommand = %s\nargs = %s\n" % (NAME, json.dumps(cmd[0]), json.dumps(cmd[1:]))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write((text + "\n\n" if text else "") + block)
    return f"wrote {path}"


def _claude_code(cmd, scope):
    claude = _claude_cli()
    if not claude:
        raise RuntimeError("Claude Code's command line tool was not found.")
    subprocess.run([claude, "mcp", "remove", NAME, "-s", scope], capture_output=True)
    out = subprocess.run([claude, "mcp", "add", "--scope", scope, NAME, "--"] + cmd, capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip() or "claude mcp add failed")
    return f"registered with claude mcp add (scope: {scope})"


def _vscode(cmd):
    code = shutil.which("code")
    if not code:
        raise RuntimeError("VS Code's 'code' command was not found (in VS Code: Shell Command: Install 'code' command in PATH).")
    spec = json.dumps({"name": NAME, "command": cmd[0], "args": cmd[1:]})
    out = subprocess.run([code, "--add-mcp", spec], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip() or "code --add-mcp failed")
    return "registered with code --add-mcp"


def register(client, cmd, scope):
    if client == "claude-code":
        return _claude_code(cmd, scope)
    if client == "claude-desktop":
        return _json_config(CLAUDE_DESKTOP_CONFIG, cmd) + " (restart Claude Desktop)"
    if client == "cursor":
        return _json_config(os.path.join(HOME, ".cursor", "mcp.json"), cmd)
    if client == "gemini":
        return _json_config(os.path.join(HOME, ".gemini", "settings.json"), cmd)
    if client == "codex":
        return _codex(cmd)
    if client == "vscode":
        return _vscode(cmd)
    raise RuntimeError(f"Unknown assistant: {client}")


def remove_old_flame_mcp(scope):
    """Before the rename this was "Flame MCP": registered with Claude Code as "flame",
    installed in ~/.flame_mcp. Take those out (only a "flame" entry that runs flame-mcp)."""
    notes = []
    claude = _claude_cli()
    if claude:
        got = subprocess.run([claude, "mcp", "get", "flame"], capture_output=True, text=True)
        if got.returncode == 0 and "flame-mcp" in got.stdout:
            for args in (["-s", scope], []):
                if subprocess.run([claude, "mcp", "remove", "flame"] + args, capture_output=True).returncode == 0:
                    notes.append("removed the old 'flame' registration (Flame MCP)")
                    break
    old = os.path.join(HOME, ".flame_mcp")
    if os.path.isdir(old):
        shutil.rmtree(old, ignore_errors=True)
        notes.append("removed the old ~/.flame_mcp folder (Flame MCP)")
    return notes


def prepare_config_dir():
    """Move ~/.logik_firestorm to $XDG_CONFIG_HOME/logik_firestorm (else ~/.config/
    logik_firestorm) if it is still in the old place, with the bridge's own
    prepare_config_dir: one implementation for the bridge, this command and the install
    scripts, which may race. Returns a line to print, or None."""
    spec = importlib.util.spec_from_file_location(
        "_firestorm_bridge_files", os.path.join(_bridge_source(), "firestorm_bridge.py"))
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)   # defines things only; nothing starts
    base = os.environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(base):
        base = os.path.join(HOME, ".config")
    return bridge.prepare_config_dir(os.path.join(HOME, ".logik_firestorm"),
                                     os.path.join(base, "logik_firestorm"))


def _prepare_config_dir_noted():
    try:
        note = prepare_config_dir()
    except Exception as exc:
        note = f"Could not move ~/.logik_firestorm to its new place: {exc}"
    if note:
        print(f"    {note}")


# ---------------------------------------------------------------------------
# Installing the bridge
# ---------------------------------------------------------------------------

BRIDGE_FILES = ["firestorm_hook.py", "firestorm_bridge.py", "firestorm_config.example.json", "web/dashboard.html", "web/dashboard.css",
                "web/dashboard.js", "web/docs.html", "web/docs.css", "web/docs.js"]


def _bridge_source():
    """The bridge files: inside the installed package, or the repo root for a checkout."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.path.join(here, "bridge"), os.path.dirname(here)):
        if os.path.isfile(os.path.join(d, "firestorm_bridge.py")):
            return d
    raise RuntimeError("The bridge files are missing from this installation.")


def detect_hooks_dir() -> str:
    """The Python hooks folder Flame uses: the "python" folder of the shared folder named
    in /opt/Autodesk/cfg/sysconfig.cfg (following its link to a shared sysconfig.cfg),
    or Flame's default."""
    def find(obj, key):
        if isinstance(obj, dict):
            if key in obj:
                return obj[key]
            for v in obj.values():
                r = find(v, key)
                if r is not None:
                    return r
        return None
    path, seen = SYSCONFIG, set()
    while path and path not in seen and os.path.isfile(path):
        seen.add(path)
        try:
            with open(path) as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            break
        folders = find(cfg, "shared_folders")
        if isinstance(folders, dict) and folders.get("default"):
            return os.path.join(folders["default"], "python")
        versions = find(cfg, "versions")
        path = next(iter(versions.values()), None) if isinstance(versions, dict) and versions else None
    return "/opt/Autodesk/shared/python"


def install_bridge(args) -> int:
    hooks = args.hooks_dir or os.environ.get("FIRESTORM_HOOKS_DIR") or detect_hooks_dir()
    if not os.path.isdir(hooks):
        print(f"Hooks folder not found: {hooks}\nPass --hooks-dir with the folder Flame scans for Python hooks.",
              file=sys.stderr)
        return 1
    src, dest = _bridge_source(), os.path.join(hooks, "logik_firestorm")
    os.makedirs(os.path.join(dest, "web"), exist_ok=True)
    for name in BRIDGE_FILES:
        shutil.copy2(os.path.join(src, name), os.path.join(dest, name))
    print(f"==> Installed the bridge in {dest}")
    _prepare_config_dir_noted()
    old = os.path.join(hooks, "flame_mcp")
    if os.path.isfile(os.path.join(old, "flame_mcp_hook.py")):
        shutil.rmtree(old, ignore_errors=True)
        print("    Removed the old flame_mcp folder (Flame MCP)")
    if os.path.isfile(os.path.join(dest, "firestorm_config.json")):
        print(f"    Site settings: {os.path.join(dest, 'firestorm_config.json')} (left as it was)")
    else:
        print("    It starts for every user and host. To limit that, or to start with Read-only off,")
        print(f"    copy firestorm_config.example.json to {os.path.join(dest, 'firestorm_config.json')}.")
    print("    Restart Flame to load it. Its main menu gains a Logik Firestorm menu.")
    return 0


def connect(args) -> int:
    cmd = args.command.split() if args.command else launch_command()
    if args.tools == "core" and "--tools" not in cmd:
        cmd = cmd + ["--tools", "core"]
    found = [c for c, (_, present) in CLIENTS.items() if present()]
    chosen = list(dict.fromkeys(args.client or (found if args.all else [])))

    _prepare_config_dir_noted()
    for note in remove_old_flame_mcp(args.scope):
        print(f"    {note}")

    if not chosen:
        print("Assistants found here: " + (", ".join(f"{CLIENTS[c][0]} ({c})" for c in found) or "none"))
        print("Register with one:  logik-firestorm connect --client <name>   (or --all)")
        print("\nFor any other MCP client, add this to its configuration:")
        print(snippet(cmd))
        return 0

    failed = 0
    for c in chosen:
        label = CLIENTS.get(c, (c,))[0]
        try:
            print(f"==> {label}: {register(c, cmd, args.scope)}")
        except Exception as exc:
            failed += 1
            print(f"==> {label}: not registered. {exc}", file=sys.stderr)
    print(f"\nThe server starts with: {' '.join(cmd)}")
    print("Start Flame and load a project, then ask your assistant which project is open.")
    return 1 if failed else 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("serve", "--tools"):
        if "--tools" in argv:
            i = argv.index("--tools")
            if i + 1 >= len(argv) or argv[i + 1] not in ("core", "all"):
                print("--tools takes 'core' or 'all'", file=sys.stderr)
                return 2
            os.environ["FIRESTORM_TOOLS"] = argv[i + 1]
        from mcp_server.server import mcp
        mcp.run()
        return 0
    parser = argparse.ArgumentParser(prog=PACKAGE, description="Logik Firestorm: Autodesk Flame tools for AI assistants.")
    parser.add_argument("--version", action="version", version=f"{PACKAGE} {_version()}")
    sub = parser.add_subparsers(dest="cmd")
    c = sub.add_parser("connect", help="register the server with your AI assistant")
    c.add_argument("--client", action="append", choices=sorted(CLIENTS), help="assistant to register with (repeatable)")
    c.add_argument("--all", action="store_true", help="register with every assistant found")
    c.add_argument("--scope", default="user", choices=["user", "local", "project"],
                   help="Claude Code only: user (every folder, default) or local (this folder)")
    c.add_argument("--command", help="command line an assistant should run to start the server")
    c.add_argument("--tools", choices=["core", "all"], default="all",
                   help="core: about 25 essential tools, for small or local models (default: all)")
    b = sub.add_parser("install-bridge", help="install the bridge into Flame's Python hooks folder")
    b.add_argument("--hooks-dir", help="the hooks folder (default: the one Flame's sysconfig names)")
    args = parser.parse_args(argv)
    if args.cmd == "connect":
        return connect(args)
    if args.cmd == "install-bridge":
        return install_bridge(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
