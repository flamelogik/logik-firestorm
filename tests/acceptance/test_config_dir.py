"""The per-user folder: ~/.config/logik_firestorm ($XDG_CONFIG_HOME/logik_firestorm), moved
from ~/.logik_firestorm with a link left behind. Every test has its own scratch home and
sets XDG_CONFIG_HOME itself."""

import errno
import importlib.util
import os
import stat
import subprocess
import sys
import time
import types

import pytest

from conftest import REPO, free_port
from mcp_server import cli, server


def load_bridge():
    """A fresh copy of the bridge, so its paths come from this test's HOME."""
    spec = importlib.util.spec_from_file_location("_bridge_under_test", os.path.join(REPO, "firestorm_bridge.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(cli, "HOME", str(tmp_path))
    monkeypatch.setattr(cli, "_claude_cli", lambda: None)
    monkeypatch.setattr(cli, "launch_command", lambda: ["/opt/firestorm/bin/logik-firestorm"])
    return tmp_path


def old_folder(home):
    """~/.logik_firestorm as an older bridge left it."""
    old = home / ".logik_firestorm"
    (old / "tls").mkdir(parents=True)
    old.chmod(0o700)
    for name, text in (("token", "local-token\n"), ("remote_token", "remote-token\n"), ("read_only", "on\n")):
        (old / name).write_text(text)
        (old / name).chmod(0o600)
    (old / "tls" / "cert.pem").write_text("cert")
    return old


def assert_moved(home, new):
    old = home / ".logik_firestorm"
    assert old.is_symlink() and os.readlink(old) == str(new)
    assert (new / "token").read_text() == "local-token\n"
    assert (new / "remote_token").read_text() == "remote-token\n"
    assert (new / "read_only").exists() and (new / "tls" / "cert.pem").exists()
    assert mode(new) == 0o700
    assert mode(new / "token") == mode(new / "remote_token") == mode(new / "read_only") == 0o600
    assert not [p for p in new.parent.iterdir() if ".moving-" in p.name]


def test_fresh_install_makes_only_the_new_folder(home):
    fb = load_bridge()
    assert fb.CONFIG_DIR == str(home / ".config" / "logik_firestorm")
    assert fb.prepare_config_dir() is None
    assert mode(home / ".config") == 0o700 and mode(home / ".config" / "logik_firestorm") == 0o700
    assert not os.path.lexists(home / ".logik_firestorm")


def test_an_existing_config_folder_keeps_its_mode(home):
    (home / ".config").mkdir(mode=0o755)
    (home / ".config").chmod(0o755)
    load_bridge().prepare_config_dir()
    assert mode(home / ".config") == 0o755
    assert mode(home / ".config" / "logik_firestorm") == 0o700


def test_folders_get_mode_700_whatever_the_umask(home):
    saved = os.umask(0)   # as in Flame
    try:
        load_bridge().prepare_config_dir()
    finally:
        os.umask(saved)
    assert mode(home / ".config") == 0o700 and mode(home / ".config" / "logik_firestorm") == 0o700


def test_old_folder_is_moved_and_linked(home):
    old_folder(home)
    note = load_bridge().prepare_config_dir()
    assert "Moved" in note
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_both_folders_exist_so_the_new_one_is_used(home):
    old = old_folder(home)
    new = home / ".config" / "logik_firestorm"
    new.mkdir(parents=True)
    (new / "token").write_text("new-token\n")
    note = load_bridge().prepare_config_dir()
    assert note.startswith("Both") and str(new) in note
    assert not old.is_symlink() and (old / "token").read_text() == "local-token\n"
    assert sorted(p.name for p in new.iterdir()) == ["token"]
    assert (new / "token").read_text() == "new-token\n"


def test_xdg_config_home_is_honoured(home, monkeypatch):
    xdg = home / "elsewhere" / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    old_folder(home)
    fb = load_bridge()
    assert fb.CONFIG_DIR == fb.TOKEN_PATH[:-len("/token")] == str(xdg / "logik_firestorm")
    fb.prepare_config_dir()
    assert_moved(home, xdg / "logik_firestorm")
    assert mode(home / "elsewhere") == mode(xdg) == 0o700
    assert server._config_dir() == str(xdg / "logik_firestorm")


def test_a_relative_xdg_config_home_is_ignored(home, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")
    assert load_bridge().CONFIG_DIR == str(home / ".config" / "logik_firestorm")
    assert server._config_dir() == str(home / ".config" / "logik_firestorm")


def test_running_it_again_changes_nothing(home):
    old_folder(home)
    fb = load_bridge()
    fb.prepare_config_dir()
    assert fb.prepare_config_dir() is None
    assert cli.prepare_config_dir() is None
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_a_deleted_link_is_not_made_again(home):
    old_folder(home)
    fb = load_bridge()
    fb.prepare_config_dir()
    (home / ".logik_firestorm").unlink()
    new = home / ".config" / "logik_firestorm"
    before = sorted(str(p) for p in home.rglob("*"))
    assert fb.prepare_config_dir() is None                    # the bridge's start
    assert cli.prepare_config_dir() is None                   # install-bridge and connect
    assert cli.main(["connect"]) == 0
    assert not os.path.lexists(home / ".logik_firestorm")
    assert sorted(str(p) for p in home.rglob("*")) == before
    assert (new / "token").read_text() == "local-token\n"


_RACE = """
import sys, time
sys.path.insert(0, sys.argv[1])
import firestorm_bridge
while time.time() < float(sys.argv[2]):
    time.sleep(0.001)
firestorm_bridge.prepare_config_dir()
"""


def test_several_processes_at_once(home):
    # Separate interpreters, not fork(): forking a threaded process can deadlock on macOS.
    old_folder(home)
    start = str(time.time() + 3)                        # all imported by then, then all go
    procs = [subprocess.Popen([sys.executable, "-c", _RACE, REPO, start]) for _ in range(8)]
    assert [p.wait(30) for p in procs] == [0] * 8
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_across_filesystems_it_copies(home, monkeypatch):
    old_folder(home)
    fb = load_bridge()
    real_rename = os.rename

    def rename(src, dst):
        if src == fb.OLD_CONFIG_DIR:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(src, dst)

    monkeypatch.setattr(fb.os, "rename", rename)
    assert "Moved" in fb.prepare_config_dir()
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_bridge_start_moves_the_folder_before_the_token(home, monkeypatch):
    old_folder(home)
    monkeypatch.setitem(sys.modules, "flame", types.SimpleNamespace(schedule_idle_event=lambda fn: None))
    fb = load_bridge()
    port = free_port()
    fb._find_free_port = lambda: port
    fb._site_config = lambda: {}
    fb.start()
    try:
        assert fb._token == "local-token"               # the moved token, not a new one
        assert fb.read_only()
    finally:
        fb.stop()
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_server_reads_the_token_from_the_new_place_or_the_old(home, monkeypatch):
    monkeypatch.delenv("FIRESTORM_TOKEN", raising=False)
    monkeypatch.delenv("FIRESTORM_REMOTE_DIR", raising=False)
    old = old_folder(home)
    assert server._token() == "local-token"            # only the old folder: the fallback
    assert server._read_only_path() == str(old / "read_only")
    new = home / ".config" / "logik_firestorm"
    new.mkdir(parents=True)
    (new / "token").write_text("new-token\n")
    assert server._token() == "new-token"              # the new place wins
    assert server._read_only_path() == str(new / "read_only")


def test_server_finds_a_remote_folder_named_under_the_old_place(home, monkeypatch):
    old_folder(home)
    (home / ".logik_firestorm" / "remotes" / "flame01").mkdir(parents=True)
    load_bridge().prepare_config_dir()
    monkeypatch.setenv("FIRESTORM_REMOTE_DIR", "~/.logik_firestorm/remotes/flame01")
    assert server._remote_dir() == str(home / ".logik_firestorm" / "remotes" / "flame01")   # through the link
    (home / ".logik_firestorm").unlink()
    assert server._remote_dir() == str(home / ".config" / "logik_firestorm" / "remotes" / "flame01")


def test_connect_moves_the_folder_and_still_removes_flame_mcp(home):
    old_folder(home)
    (home / ".flame_mcp").mkdir()
    assert cli.main(["connect"]) == 0
    assert not (home / ".flame_mcp").exists()
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_install_bridge_moves_the_folder(home):
    old_folder(home)
    (home / "python").mkdir()
    assert cli.main(["install-bridge", "--hooks-dir", str(home / "python")]) == 0
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_install_bridge_script_moves_the_folder(home):
    old_folder(home)
    (home / "python").mkdir()
    env = dict(os.environ, HOME=str(home), FIRESTORM_HOOKS_DIR=str(home / "python"))
    env.pop("XDG_CONFIG_HOME", None)
    out = subprocess.run(["bash", os.path.join(REPO, "install_bridge.sh")], env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "Moved" in out.stdout
    assert_moved(home, home / ".config" / "logik_firestorm")


def test_frame_cache_goes_to_the_platform_cache_folder(home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert load_bridge().THUMB_DIR == str(home / "Library" / "Caches" / "logik_firestorm" / "thumbs")
    monkeypatch.setattr(sys, "platform", "linux")
    assert load_bridge().THUMB_DIR == str(home / ".cache" / "logik_firestorm" / "thumbs")
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "cache"))
    assert load_bridge().THUMB_DIR == str(home / "cache" / "logik_firestorm" / "thumbs")
    monkeypatch.setenv("XDG_CACHE_HOME", "relative")
    assert load_bridge().THUMB_DIR == str(home / ".cache" / "logik_firestorm" / "thumbs")


def test_bridge_start_deletes_an_old_frame_cache(home, monkeypatch):
    old_folder(home)
    (home / ".logik_firestorm" / "thumbs").mkdir()
    (home / ".logik_firestorm" / "thumbs" / "x.png").write_bytes(b"png")
    monkeypatch.setitem(sys.modules, "flame", types.SimpleNamespace(schedule_idle_event=lambda fn: None))
    fb = load_bridge()
    port = free_port()
    fb._find_free_port = lambda: port
    fb._site_config = lambda: {}
    fb.start()
    fb.stop()
    new = home / ".config" / "logik_firestorm"
    assert (new / "token").exists() and not (new / "thumbs").exists()
