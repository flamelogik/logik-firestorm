"""Who the hook starts the bridge for, from firestorm_config.json."""

import importlib.util
import json
import os

from conftest import REPO


def load_hook(config_path):
    spec = importlib.util.spec_from_file_location("firestorm_hook_under_test", os.path.join(REPO, "firestorm_hook.py"))
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    hook.CONFIG_PATH = str(config_path)
    return hook


def enabled(hook, monkeypatch, host, user):
    monkeypatch.setattr(hook.socket, "gethostname", lambda: host)
    monkeypatch.setattr(hook.getpass, "getuser", lambda: user)
    return hook._enabled()


def test_no_config_means_everyone(tmp_path, monkeypatch):
    hook = load_hook(tmp_path / "missing.json")
    assert enabled(hook, monkeypatch, "anywhere", "anyone")


def test_config_limits_hosts_and_users(tmp_path, monkeypatch):
    cfg = tmp_path / "firestorm_config.json"
    cfg.write_text(json.dumps({"hosts": ["flame01"], "users": ["artist"]}))
    hook = load_hook(cfg)
    assert enabled(hook, monkeypatch, "flame01", "artist")
    assert enabled(hook, monkeypatch, "FLAME01.local", "artist")      # case and domain ignored
    assert not enabled(hook, monkeypatch, "flame02", "artist")
    assert not enabled(hook, monkeypatch, "flame01", "guest")


def test_empty_lists_mean_any(tmp_path, monkeypatch):
    cfg = tmp_path / "firestorm_config.json"
    cfg.write_text(json.dumps({"hosts": [], "users": ["artist"]}))
    hook = load_hook(cfg)
    assert enabled(hook, monkeypatch, "any-host", "artist")
    assert not enabled(hook, monkeypatch, "any-host", "guest")


def test_a_broken_config_is_ignored(tmp_path, monkeypatch):
    cfg = tmp_path / "firestorm_config.json"
    cfg.write_text("{ not json")
    hook = load_hook(cfg)
    assert enabled(hook, monkeypatch, "anywhere", "anyone")


def test_example_config_is_valid_json():
    with open(os.path.join(REPO, "firestorm_config.example.json")) as f:
        cfg = json.load(f)
    assert cfg["hosts"] == [] and cfg["users"] == [] and cfg["read_only_default"] is True
