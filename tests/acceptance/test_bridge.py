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


class _Settable:
    def __init__(self, value, accept=lambda v: True):
        self.value, self.accept = value, accept

    def get_value(self):
        return self.value

    def set_value(self, v):
        if not self.accept(v):
            raise RuntimeError("The colour label does not exist in the colour coding table.")
        self.value = v


class _WriteNode:
    """A node in a Flame whose colour labels must come from the colour coding table, as
    on 2027.2: setting the colour clears the label."""

    def __init__(self):
        self.schematic_colour_label = _Settable("", accept=lambda v: v in ("", "Red"))
        colour = _Settable((0.0, 0.0, 0.0))
        label = self.schematic_colour_label

        def set_colour(v):
            colour.value, label.value = v, ""
        colour.set_value = set_colour
        self.schematic_colour = colour


def test_a_refused_folder_name_leaves_the_node_as_it_was(bridge, monkeypatch):
    fb = bridge[0]
    node = _WriteNode()
    node.schematic_colour.value = (0.25, 0.5, 0.75)
    monkeypatch.setattr(fb, "_batch_by_name", lambda name: type("B", (), {"nodes": [node]})())
    monkeypatch.setattr(fb, "_render_nodes", lambda batch: [("0:write:0:0", node)])
    monkeypatch.setattr(fb, "_preset_labels", lambda: [{"name": "Red", "colour": [0.4, 0.05, 0.05]}])
    try:
        fb._act_set_batch_node_folder({"nodes": ["0:write:0:0"], "folder": "Comps"})
        raise AssertionError("a refused label must fail")
    except ValueError as exc:
        assert "Flame refused the folder name 'Comps'" in str(exc) and "Red." in str(exc)
    assert node.schematic_colour.value == (0.25, 0.5, 0.75)        # colour put back
    r = fb._act_set_batch_node_folder({"nodes": ["0:write:0:0"], "folder": "Red"})
    assert r["problems"] == [] and node.schematic_colour_label.value == "Red"
    assert node.schematic_colour.value == (0.4, 0.05, 0.05)        # the preset's colour


def test_a_refused_folder_name_keeps_the_folder_a_node_was_in(bridge, monkeypatch):
    # Setting the colour clears the label, so putting the colour back alone would take a
    # node out of the folder it was in
    fb = bridge[0]
    node = _WriteNode()
    node.schematic_colour.set_value((0.4, 0.05, 0.05))
    node.schematic_colour_label.set_value("Red")
    monkeypatch.setattr(fb, "_batch_by_name", lambda name: type("B", (), {"nodes": [node]})())
    monkeypatch.setattr(fb, "_render_nodes", lambda batch: [("0:write:0:0", node)])
    monkeypatch.setattr(fb, "_preset_labels", lambda: [{"name": "Red", "colour": [0.4, 0.05, 0.05]}])
    try:
        fb._act_set_batch_node_folder({"nodes": ["0:write:0:0"], "folder": "Comps"})
        raise AssertionError("a refused label must fail")
    except ValueError:
        pass
    assert node.schematic_colour_label.value == "Red"
    assert node.schematic_colour.value == (0.4, 0.05, 0.05)
