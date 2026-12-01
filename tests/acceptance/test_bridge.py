"""The bridge's HTTP layer, auth, Read-only mode and helpers, with a stand-in Flame."""

import json
import os
import stat
import struct
import zlib

from conftest import call


def test_status_is_open_and_names_the_bridge(bridge):
    _, port, _ = bridge
    status, body, _ = call(port, "/status")
    assert status == 200
    assert body["bridge"] == "firestorm_bridge"
    assert body["read_only"] is False


def test_actions_need_the_token(bridge):
    _, port, token = bridge
    assert call(port, "/execute", {"action": "get_version"})[0] == 401
    assert call(port, "/execute", {"action": "get_version"}, token="wrong")[0] == 401
    status, body, _ = call(port, "/execute", {"action": "get_version"}, token=token)
    assert status == 200 and body["result"] == {"version": "stand-in"}


def test_token_file_is_private(bridge):
    fb, _, _ = bridge
    assert stat.S_IMODE(os.stat(fb.TOKEN_PATH).st_mode) == 0o600


def test_web_pages_and_foreign_hosts_are_refused(bridge):
    _, port, token = bridge
    status, _, hdrs = call(port, "/execute", {"action": "get_version"}, token=token, method="OPTIONS")
    assert status == 403
    assert "Access-Control-Allow-Origin" not in hdrs
    status, _, _ = call(port, "/execute", {"action": "get_version"}, token=token,
                        headers={"Host": "evil.example:80"})
    assert status == 403


def test_run_python_and_unknown_actions(bridge):
    _, port, token = bridge
    status, body, _ = call(port, "/execute", {"action": "run_python", "params": {"code": "result = 6 * 7"}}, token=token)
    assert status == 200 and "42" in json.dumps(body["result"])
    status, body, _ = call(port, "/execute", {"action": "no_such_action"}, token=token)
    assert status == 500 and "Unknown action" in body["error"]


def test_read_only_refuses_changes_but_allows_reads(bridge):
    fb, port, token = bridge
    assert call(port, "/read_only", {"enabled": True})[0] == 401          # needs the token
    status, body, _ = call(port, "/read_only", {"enabled": True}, token=token)
    assert status == 200 and body["read_only"] is True and os.path.exists(fb.READ_ONLY_PATH)
    try:
        status, body, _ = call(port, "/execute", {"action": "run_python", "params": {"code": "result = 1"}}, token=token)
        assert status == 403 and "read-only" in body["error"]
        assert call(port, "/execute", {"action": "get_version"}, token=token)[0] == 200
        status, body, _ = call(port, "/log", token=token)
        assert any(e.get("error") == "blocked: read-only" for e in body["log"])
    finally:
        call(port, "/read_only", {"enabled": False}, token=token)
    assert not os.path.exists(fb.READ_ONLY_PATH)


def test_every_read_only_action_exists(bridge):
    fb, _, _ = bridge
    assert fb._READ_ACTIONS <= set(fb._ACTIONS)


def test_thumb_refuses_paths_that_are_not_clip_nodes(bridge):
    _, port, token = bridge
    status, body, _ = call(port, "/thumb?node=/etc/passwd", token=token)
    assert status == 400 and "clip node" in body["error"]
    assert call(port, "/thumb?node=/etc/passwd")[0] == 401


def test_png_encoder_writes_a_valid_png(bridge):
    fb, _, _ = bridge
    w, h = 3, 2
    rgb = bytes(range(w * h * 3))
    png = fb._png(w, h, rgb)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", png[16:24]) == (w, h)
    idat_len = struct.unpack(">I", png[33:37])[0]
    raw = zlib.decompress(png[41:41 + idat_len])
    assert raw == b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))


def test_colour_labels_found_through_sysconfig(bridge, tmp_path, monkeypatch):
    fb, _, _ = bridge
    coding = tmp_path / "colour_coding.cfg"
    coding.write_text(json.dumps({"Batch": [{"Name": "Final Comp", "Colour": {"r": 0.1, "g": 0.2, "b": 0.3}}]}))
    shared = tmp_path / "shared_sysconfig.cfg"
    shared.write_text(json.dumps({"configuration": {"settings": {"configuration_files": {"colour_coding": str(coding)}}}}))
    local = tmp_path / "sysconfig.cfg"
    local.write_text(json.dumps({"configuration": {"versions": {"<VERSION>": str(shared)}}}))
    monkeypatch.setattr(fb, "_SYSCONFIG", str(local))
    monkeypatch.delenv("FIRESTORM_COLOUR_CODING", raising=False)
    assert fb._colour_coding_path() == str(coding)
    assert fb._preset_labels() == [{"name": "Final Comp", "colour": [0.1, 0.2, 0.3]}]


def test_read_only_starts_on_for_a_new_user_unless_the_site_says_no(bridge, tmp_path, monkeypatch):
    fb, _, _ = bridge
    for site, expected in (({}, True), ({"read_only_default": False}, False)):
        d = tmp_path / str(expected)
        monkeypatch.setattr(fb, "TOKEN_PATH", str(d / "token"))
        monkeypatch.setattr(fb, "READ_ONLY_PATH", str(d / "read_only"))
        monkeypatch.setattr(fb, "_site_config", lambda site=site: site)
        fb._load_or_create_token()
        assert fb.read_only() is expected
        fb.set_read_only(False)
        fb._load_or_create_token()            # a later start leaves the user's choice alone
        assert fb.read_only() is False
