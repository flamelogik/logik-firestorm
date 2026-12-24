"""get_node_params and set_node_params, with a stand-in OFX node whose save_node_setup
writes a .params.xml in the layout of a second-hand sample from Flame 2027.2 (one line,
no trailing newline, a Float at its default stored without a value) and whose
load_node_setup reads it back with its own parser, not the bridge's."""

import os
import sys
import xml.etree.ElementTree as ET

import pytest

from conftest import call


class Attr:
    def __init__(self, value):
        self.value = value

    def get_value(self):
        return self.value

    def set_value(self, v):
        self.value = v
        return True

    def __str__(self):
        return f"'{self.value}'"


# name -> [type, value, default]; Float values are floats, the rest text
PARAMS = {
    "snEnable": ["Toggle", "0", None],
    "view": ["Popup", "0", None],
    "nodeId": ["TextField", "abc123", None],
    "snDetail": ["Float", 0.5, 0.5],
    "snRadius": ["Float", 3.0, 1.0],
}


class OfxNode:
    def __init__(self, batch, name):
        self.batch, self.name = batch, Attr(name)
        self.pos_x, self.pos_y = Attr(100), Attr(200)
        self.input_sockets, self.output_sockets = ["Front"], ["Result"]
        self.params = {k: list(v) for k, v in PARAMS.items()}
        self.saves, self.loads = [], []
        self.load_mode = "apply"        # apply | false | raise | ignore | rename | reset_other
        self.save_mode = "ofx"          # ofx | native | fail_second

    @property
    def sockets(self):
        return {"input": {"Front": ["plate.Result"]}, "output": {"Result": []}}

    def _xml(self):
        out = ["<OFXParameters>"]
        for k, (kind, v, default) in self.params.items():
            if kind == "Float":
                inner = "<Uncollapsed/>" if v == default else f"<Extrap>constant</Extrap><Value>{v}</Value><Uncollapsed/>"
                out.append(f'<Parameter Name="{k}" Type="Float"><Data><Channel Name="{k[2:]}">{inner}</Channel></Data></Parameter>')
            elif kind == "TextField":
                out.append(f'<Parameter Name="{k}" Type="TextField"><value><![CDATA[{v}]]></value></Parameter>')
            else:
                out.append(f'<Parameter Name="{k}" Type="{kind}"><value>{v}</value></Parameter>')
        return "".join(out) + "</OFXParameters>"

    def save_node_setup(self, base):
        self.saves.append(base)
        if self.save_mode == "native":
            open(base + ".matchGrain_node", "w").write("native")
            return True
        if self.save_mode == "fail_second" and len(self.saves) > 1:
            raise RuntimeError("disk full")
        with open(base + ".params.xml", "w") as f:
            f.write(self._xml())                 # one line, no trailing newline
        with open(base + ".openfx_node", "w") as f:
            f.write("<Setup><Base/><State/></Setup>")
        return True

    def load_node_setup(self, base):
        self.loads.append(base)
        if self.load_mode == "raise":
            raise RuntimeError("cannot load setup")
        if self.load_mode in ("false", "ignore"):
            return self.load_mode == "ignore"
        root = ET.parse(base + ".params.xml").getroot()
        for el in root:
            kind = el.get("Type")
            if kind == "Float":
                v = el.find("./Data/Channel/Value")
                default = self.params[el.get("Name")][2]
                value = float(v.text) if v is not None else default
            else:
                value = el.find("value").text
            self.params[el.get("Name")][1] = value
        if self.load_mode == "rename":
            self.name.value = "matteRefine2"
        if self.load_mode == "reset_other":
            self.params["snRadius"][1] = 1.0
        return True


class Batch:
    def __init__(self):
        self.opened, self.name = True, Attr("shot010")
        self.ofx = OfxNode(self, "matteRefine")
        self.nodes = [self.ofx]


@pytest.fixture
def scene(bridge):
    flame = sys.modules["flame"]
    batch = Batch()
    flame.batch = batch
    yield bridge, batch.ofx
    flame.batch = None


def run(bridge, action, params):
    _, port, token = bridge
    status, body, _ = call(port, "/execute", {"action": action, "params": params}, token=token)
    return status, body


def temp_dirs_left(node):
    return [os.path.dirname(b) for b in node.saves if os.path.exists(os.path.dirname(b))]


def test_get_returns_only_matching_params_and_leaves_no_files(scene):
    bridge, node = scene
    status, body = run(bridge, "get_node_params", {"node": "matteRefine", "filter": "^sn"})
    assert status == 200, body
    r = body["result"]
    assert r["count"] == 5 and r["matched"] == 3 and r["truncated"] is False
    assert r["params"] == {"snEnable": {"type": "Toggle", "value": "0"},
                           "snDetail": {"type": "Float", "value": None, "default": True},
                           "snRadius": {"type": "Float", "value": "3.0"}}
    assert node.loads == [] and temp_dirs_left(node) == []
    folder = os.path.dirname(node.saves[0])
    assert os.path.basename(folder).startswith("firestorm-params-")


def test_get_is_cut_at_max_chars(scene):
    bridge, node = scene
    for i in range(200):
        node.params[f"extra{i:03d}"] = ["TextField", "x" * 20, None]
    r = run(bridge, "get_node_params", {"node": "matteRefine", "max_chars": 500})[1]["result"]
    assert r["truncated"] is True and 0 < r["returned"] < r["matched"]


def test_get_works_while_read_only_is_on_and_set_does_not(scene):
    bridge, node = scene
    fb = bridge[0]
    fb.set_read_only(True)
    try:
        assert run(bridge, "get_node_params", {"node": "matteRefine"})[0] == 200
        status, body = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snEnable": True}})
        assert status == 403 and node.saves == [node.saves[0]] and node.loads == []
    finally:
        fb.set_read_only(False)


def test_set_patches_only_the_named_keys_and_reads_them_back(scene):
    bridge, node = scene
    status, body = run(bridge, "set_node_params", {"node": "matteRefine", "params": {
        "snEnable": True, "view": 2, "nodeId": "new id", "snDetail": 0.7, "snRadius": 2.5}})
    assert status == 200, body
    r = body["result"]
    assert r["ok"] is True and r["loaded"] is True and r["node_changed"] == []
    assert r["params"]["snDetail"] == {"requested": 0.7, "before": None, "after": "0.7", "status": "ok"}
    assert r["params"]["snEnable"]["status"] == "ok" and r["params"]["snEnable"]["after"] == "1"
    assert r["params"]["nodeId"]["after"] == "new id"
    assert node.params["snDetail"][1] == 0.7 and node.params["view"][1] == "2"
    assert len(node.loads) == 1 and len(node.saves) == 2       # saved, loaded, saved again
    assert temp_dirs_left(node) == []


def test_the_file_loaded_differs_from_the_saved_one_only_in_the_patched_value(scene, bridge):
    fb = bridge[0]
    text = OfxNode(None, "n")._xml()
    patched = fb._params_patch(text, "snRadius", 2.5)
    assert patched == text.replace("<Value>3.0</Value>", "<Value>2.5</Value>")
    patched = fb._params_patch(text, "snDetail", 0.7)      # at its default: a value is added
    assert patched == text.replace('<Channel Name="Detail"><Uncollapsed/>',
                                   '<Channel Name="Detail"><Extrap>constant</Extrap><Value>0.7</Value><Uncollapsed/>')
    assert not patched.endswith("\n")


def test_a_value_set_to_the_default_reads_back_as_default_not_ok(scene):
    bridge, node = scene
    r = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snRadius": 1.0}})[1]["result"]
    assert r["params"]["snRadius"]["status"] == "default" and r["ok"] is False


@pytest.mark.parametrize("params, message", [
    ({"missing": 1}, "missing: found 0 times"),
    ({"snEnable": "yes"}, "a Toggle takes true/false"),
    ({"view": -1}, "a Popup takes the index"),
    ({"nodeId": "a]]>b"}, "without ']]>'"),
    ({"snDetail": "big"}, "a Float takes a number"),
    ({"snEnable": True, "nope": 1}, "nope: found 0 times"),
])
def test_a_key_that_cannot_be_set_refuses_everything_and_loads_nothing(scene, params, message):
    bridge, node = scene
    before = {k: list(v) for k, v in node.params.items()}
    status, body = run(bridge, "set_node_params", {"node": "matteRefine", "params": params})
    assert status == 500 and message in body["error"] and "Nothing was changed" in body["error"]
    assert node.loads == [] and node.params == before and temp_dirs_left(node) == []


@pytest.mark.parametrize("text, message", [
    ('<OFXParameters><Parameter Name="a" Type="Toggle"><value>0</value></Parameter>'
     '<Parameter Name="a" Type="Toggle"><value>1</value></Parameter></OFXParameters>', "found 2 times"),
    ('<OFXParameters><Parameter Name="a" Type="Color"><Data><Channel Name="r"/></Data></Parameter></OFXParameters>',
     "type 'Color' is not one"),
    ('<OFXParameters><Parameter Name="a" Type="Float"><Data><Channel Name="x"><Uncollapsed/></Channel>'
     '<Channel Name="y"><Uncollapsed/></Channel></Data></Parameter></OFXParameters>', "more than one channel"),
    ('<OFXParameters><Parameter Name="a" Type="Float"><Data><Channel Name="x"><Key><Frame>1</Frame></Key>'
     '<Uncollapsed/></Channel></Data></Parameter></OFXParameters>', "animated"),
    ('<OFXParameters><Parameter Name="ab" Type="Toggle"><value>0</value></Parameter></OFXParameters>', "found 0 times"),
])
def test_layouts_not_known_are_refused_never_guessed(bridge, text, message):
    fb = bridge[0]
    with pytest.raises(fb._ParamRefused, match=message):
        fb._params_patch(text, "a", 1)


def test_a_failed_load_is_reported_loudly_with_what_the_node_holds(scene):
    bridge, node = scene
    for mode in ("raise", "false"):
        node.load_mode = mode
        r = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snRadius": 2.5}})[1]["result"]
        assert r["ok"] is False and r["loaded"] is False and r["load_error"]
        assert "half-state" in r["warning"]
        assert r["params"]["snRadius"]["status"] == "failed" and r["params"]["snRadius"]["after"] == "3.0"
    assert temp_dirs_left(node) == []


def test_a_load_that_says_true_but_changes_nothing_is_failed(scene):
    bridge, node = scene
    node.load_mode = "ignore"
    r = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snEnable": True}})[1]["result"]
    assert r["loaded"] is True and r["ok"] is False and r["params"]["snEnable"]["status"] == "failed"


def test_a_load_that_renames_the_node_or_resets_another_value_is_reported(scene):
    bridge, node = scene
    node.load_mode = "rename"
    r = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snEnable": True}})[1]["result"]
    assert r["node_changed"] == ["name"] and r["ok"] is False
    assert r["node_changed_detail"]["name"] == {"before": "matteRefine", "after": "matteRefine2"}
    node.load_mode = "reset_other"
    r = run(bridge, "set_node_params", {"node": "matteRefine2", "params": {"snEnable": False}})[1]["result"]
    assert r["other_params_changed"] == ["snRadius"]


def test_a_failed_read_back_is_reported_and_no_files_are_left(scene):
    bridge, node = scene
    node.save_mode = "fail_second"
    r = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snEnable": True}})[1]["result"]
    assert r["ok"] is False and "disk full" in r["readback_error"]
    assert r["params"]["snEnable"]["status"] == "unknown"
    assert node.params["snEnable"][1] == "1"           # it was loaded
    assert temp_dirs_left(node) == []


def test_a_node_without_params_xml_is_refused_naming_what_it_wrote(scene):
    bridge, node = scene
    node.save_mode = "native"
    status, body = run(bridge, "get_node_params", {"node": "matteRefine"})
    assert status == 500 and ".matchGrain_node" in body["error"] and "Only OFX nodes" in body["error"]
    status, body = run(bridge, "set_node_params", {"node": "matteRefine", "params": {"snEnable": True}})
    assert status == 500 and node.loads == [] and temp_dirs_left(node) == []


def test_bad_arguments(scene):
    bridge, node = scene
    assert "params must be an object" in run(bridge, "set_node_params", {"node": "matteRefine", "params": {}})[1]["error"]
    assert "No node 'x'" in run(bridge, "get_node_params", {"node": "x"})[1]["error"]
    assert "not a valid regular" in run(bridge, "get_node_params", {"node": "matteRefine", "filter": "("})[1]["error"]
