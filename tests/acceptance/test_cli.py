"""The logik-firestorm command: connect and install-bridge, in temporary folders."""

import json
import os

import pytest

from mcp_server import cli


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A temporary home folder, and no Claude Code, so nothing real is read or changed."""
    monkeypatch.setattr(cli, "HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(cli, "_claude_cli", lambda: None)
    monkeypatch.setattr(cli, "launch_command", lambda: ["/opt/firestorm/bin/logik-firestorm"])
    return tmp_path


def run(*args):
    return cli.main(list(args))


def test_connect_without_a_client_prints_a_snippet(home, capsys):
    assert run("connect") == 0
    out = capsys.readouterr().out
    assert '"firestorm"' in out and "/opt/firestorm/bin/logik-firestorm" in out


def test_cursor_config_is_merged_and_backed_up(home):
    path = home / ".cursor" / "mcp.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    assert run("connect", "--client", "cursor", "--tools", "core") == 0
    servers = json.loads(path.read_text())["mcpServers"]
    assert servers["other"] == {"command": "x"}
    assert servers["firestorm"] == {"command": "/opt/firestorm/bin/logik-firestorm", "args": ["--tools", "core"]}
    assert (home / ".cursor" / "mcp.json.bak").exists()


def test_a_config_that_is_not_plain_json_is_left_alone(home):
    path = home / ".gemini" / "settings.json"
    path.parent.mkdir()
    path.write_text("// a comment\n{}")
    assert run("connect", "--client", "gemini") == 1
    assert path.read_text() == "// a comment\n{}"


def test_codex_entry_is_replaced_not_duplicated(home):
    path = home / ".codex" / "config.toml"
    path.parent.mkdir()
    path.write_text('model = "o4"\n\n[mcp_servers.other]\ncommand = "x"\n')
    assert run("connect", "--client", "codex") == 0
    assert run("connect", "--client", "codex") == 0
    text = path.read_text()
    assert text.count("[mcp_servers.firestorm]") == 1
    assert '[mcp_servers.other]\ncommand = "x"' in text and text.startswith('model = "o4"')


def test_old_flame_mcp_folder_is_removed(home):
    (home / ".flame_mcp").mkdir()
    assert run("connect") == 0
    assert not (home / ".flame_mcp").exists()


def test_install_bridge(tmp_path, home, capsys):   # home: it also moves the settings folder
    hooks = tmp_path / "python"
    (hooks / "flame_mcp").mkdir(parents=True)
    (hooks / "flame_mcp" / "flame_mcp_hook.py").write_text("")
    (hooks / "logik_firestorm").mkdir()
    (hooks / "logik_firestorm" / "firestorm_config.json").write_text('{"users": ["artist"]}')
    assert run("install-bridge", "--hooks-dir", str(hooks)) == 0
    dest = hooks / "logik_firestorm"
    for name in cli.BRIDGE_FILES:
        assert (dest / name).is_file(), name
    assert not (hooks / "flame_mcp").exists()                                      # old install removed
    assert (dest / "firestorm_config.json").read_text() == '{"users": ["artist"]}'  # site settings kept


def test_install_bridge_needs_an_existing_hooks_folder(tmp_path):
    assert run("install-bridge", "--hooks-dir", str(tmp_path / "missing")) == 1


def test_hooks_folder_found_through_sysconfig(tmp_path, monkeypatch):
    shared = tmp_path / "shared.cfg"
    shared.write_text(json.dumps({"configuration": {"settings": {"shared_folders": {"default": "/studio/SHARED"}}}}))
    local = tmp_path / "sysconfig.cfg"
    local.write_text(json.dumps({"configuration": {"versions": {"<VERSION>": str(shared)}}}))
    monkeypatch.setattr(cli, "SYSCONFIG", str(local))
    assert cli.detect_hooks_dir() == "/studio/SHARED/python"
    monkeypatch.setattr(cli, "SYSCONFIG", str(tmp_path / "none.cfg"))
    assert cli.detect_hooks_dir() == "/opt/Autodesk/shared/python"
