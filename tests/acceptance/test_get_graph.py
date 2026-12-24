"""get_graph, with a stand-in batch whose nodes report their connections the way the
bridge assumes (node.sockets, as checked on 2027.2), and one that doesn't."""

import sys

import pytest

from conftest import call


class Attr:
    def __init__(self, value, log=None):
        self.value, self.log = value, log

    def get_value(self):
        return self.value

    def set_value(self, v):
        self.log.append(v)       # get_graph must never set anything
        self.value = v
        return True

    def __str__(self):
        return f"'{self.value}'"


class Broken:
    def get_value(self):
        raise RuntimeError("not in this mode")


class Node:
    def __init__(self, batch, name, x, y, inputs=(), outputs=("Result",), extra=None):
        log = batch.sets
        self.batch, self.name = batch, Attr(name, log)
        self.type = Attr(type(self).__name__.replace("Py", ""), log)
        self.pos_x, self.pos_y = Attr(x, log), Attr(y, log)
        self.bypass = Attr(False, log)
        self.schematic_colour = Attr((0.0, 0.0, 0.0), log)
        self.schematic_colour_label = Attr("", log)
        self.input_sockets, self.output_sockets = list(inputs), list(outputs)
        self.attributes = ["name", "pos_x", "pos_y", "bypass"]
        for k, v in (extra or {}).items():
            setattr(self, k, v if isinstance(v, Broken) else Attr(v, log))
            self.attributes.append(k)

    @property
    def sockets(self):
        if not self.batch.reports_links:
            return None
        return {"input": {s: [src.name.value for src, dst, ds in self.batch.links
                              if dst is self and ds == s] for s in self.input_sockets},
                "output": {s: [dst.name.value for src, dst, _ in self.batch.links if src is self]
                           for s in self.output_sockets}}


class PyClipNode(Node):
    pass


class PyNode(Node):
    pass


class PyWriteFileNode(Node):
    pass


class Batch:
    def __init__(self):
        self.sets = []
        self.opened, self.name, self.reports_links = True, Attr("shot010", self.sets), True
        self.clip = PyClipNode(self, "plate", 0, 0)
        self.blur = PyNode(self, "blur", 200, 50, inputs=("Front", "Matte"),
                           extra={"width": 12.5, "height": 12.5, "mode": Broken()})
        self.comp = PyNode(self, "comp", 400, 100, inputs=("Front", "Back"))
        self.write = PyWriteFileNode(self, "", 600, 100, inputs=("Front",), outputs=(),
                                     extra={"media_path": "/renders/out", "range_start": 1001})
        self.write.bypass.value = True
        self.write.schematic_colour.value = (0.5, 0.25, 0.0)
        self.write.schematic_colour_label.value = "precomp"
        self.nodes = [self.clip, self.blur, self.comp, self.write]
        self.links = [(self.clip, self.blur, "Front"), (self.clip, self.comp, "Back"),
                      (self.blur, self.comp, "Front"), (self.comp, self.write, "Front")]


@pytest.fixture
def scene(bridge):
    flame = sys.modules["flame"]
    batch = Batch()
    flame.batch = batch

    def no_delete(obj):
        raise AssertionError("get_graph must never delete")
    flame.delete = no_delete
    yield bridge, batch
    flame.batch = None


def graph(bridge, params=None):
    _, port, token = bridge
    status, body, _ = call(port, "/execute", {"action": "get_graph", "params": params or {}}, token=token)
    return status, body


def by_name(result):
    return {n["name"]: n for n in result["nodes"]}


def test_every_node_with_links_positions_and_state_and_nothing_changed(scene):
    bridge, batch = scene
    status, body = graph(bridge)
    assert status == 200, body
    r = body["result"]
    assert r["batch_group"] == "shot010" and r["node_count"] == 4 and r["returned"] == 4
    assert r["truncated"] is False and r["links_known"] is True
    nodes = by_name(r)
    comp = nodes["comp"]
    assert comp["pos"] == [400.0, 100.0] and comp["bypass"] is False
    assert comp["input_sockets"] == ["Front", "Back"] and comp["output_sockets"] == ["Result"]
    assert comp["inputs"] == {"Front": [{"node": "blur", "socket": "Result"}],
                              "Back": [{"node": "plate", "socket": "Result"}]}
    assert "params" not in comp and "id" not in comp
    write = nodes[""]
    assert write["id"] == "3:Write File:600:100" and write["bypass"] is True
    assert write["colour"] == [0.5, 0.25, 0.0] and write["colour_label"] == "precomp"
    assert nodes["plate"]["inputs"] == {}
    assert nodes["blur"]["inputs"] == {"Front": [{"node": "plate", "socket": "Result"}]}   # Matte is empty
    assert batch.sets == []                       # a read: nothing was set


def test_parameters_by_name_and_by_pattern_and_one_that_cannot_be_read(scene):
    bridge, batch = scene
    r = graph(bridge, {"attributes": ["media_path"], "filter": "^(width|mode)$"})[1]["result"]
    nodes = by_name(r)
    assert nodes[""]["params"] == {"media_path": "/renders/out"}
    assert nodes["blur"]["params"]["width"] == "12.5"
    assert nodes["blur"]["params"]["mode"].startswith("<cannot read: not in this mode")
    assert "height" not in nodes["blur"]["params"]
    assert nodes["plate"]["params"] == {}


def test_a_big_batch_is_cut_at_max_chars_and_says_so(scene):
    bridge, batch = scene
    for i in range(40):
        batch.nodes.append(PyNode(batch, f"extra{i:02d}", 1000 + i, 0, inputs=("Front",)))
    r = graph(bridge, {"max_chars": 2000})[1]["result"]
    assert r["truncated"] is True and r["node_count"] == 44
    assert 0 < r["returned"] < 44 and len(r["nodes"]) == r["returned"]
    assert "left out" in r["note"]


def test_without_connection_info_inputs_are_null(scene):
    bridge, batch = scene
    batch.reports_links = False
    r = graph(bridge)[1]["result"]
    assert r["links_known"] is False and "links_note" in r
    assert all(n["inputs"] is None for n in r["nodes"])
    assert by_name(r)["comp"]["input_sockets"] == ["Front", "Back"]


def test_duplicate_names_are_flagged(scene):
    bridge, batch = scene
    batch.comp.name.value = "blur"
    r = graph(bridge)[1]["result"]
    flagged = [n for n in r["nodes"] if n.get("duplicate_name")]
    assert [n["name"] for n in flagged] == ["blur", "blur"]


@pytest.mark.parametrize("params, message", [
    ({"filter": "(["}, "not a valid regular expression"),
    ({"max_chars": 10}, "max_chars must be"),
    ({"attributes": "width"}, "attributes must be a list"),
])
def test_bad_arguments_are_refused(scene, params, message):
    bridge, batch = scene
    status, body = graph(bridge, params)
    assert status == 500 and message in body["error"]


def test_works_while_read_only_is_on(scene):
    bridge, batch = scene
    fb = bridge[0]
    fb.set_read_only(True)
    try:
        status, body = graph(bridge)
        assert status == 200, body
    finally:
        fb.set_read_only(False)


def test_a_node_name_with_a_dot_is_one_name_and_the_socket_comes_from_the_source(scene):
    bridge, batch = scene
    batch.clip.name.value = "beauty.v01"
    r = graph(bridge)[1]["result"]
    assert by_name(r)["comp"]["inputs"]["Back"] == [{"node": "beauty.v01", "socket": "Result"}]
