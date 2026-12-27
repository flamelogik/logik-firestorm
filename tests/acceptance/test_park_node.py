"""park_node, with a stand-in batch whose nodes report their connections the way the
bridge assumes (node.sockets, as checked on 2027.2), and one that doesn't."""

import sys

import pytest

from conftest import call


class Attr:
    def __init__(self, value, ignore=False):
        self.value, self.ignore = value, ignore

    def get_value(self):
        return self.value

    def set_value(self, v):
        if isinstance(v, float):      # Flame's setters take whole numbers (seen live, 2027.2)
            raise TypeError("No registered converter was able to produce a C++ rvalue of type int "
                            "from this Python object of type float")
        if not self.ignore:
            self.value = v
        return True

    def __str__(self):
        return f"'{self.value}'"


class Node:
    def __init__(self, batch, name, x, y, inputs=(), outputs=("Result",)):
        self.batch, self.name = batch, Attr(name)
        self.pos_x, self.pos_y = Attr(x), Attr(y)
        self.input_sockets, self.output_sockets = list(inputs), list(outputs)

    @property
    def sockets(self):
        if not self.batch.reports_links:
            return None                    # as Flame answers for a name it doesn't have
        me = self.name.value
        return {"input": {s: [src.name.value for src, dst, ds in self.batch.links
                              if dst is self and ds == s] for s in self.input_sockets},
                "output": {s: [dst.name.value for src, dst, _ in self.batch.links if src is self]
                           for s in self.output_sockets}} if me is not None else None


class PyWriteFileNode(Node):
    pass


class Batch:
    def __init__(self):
        self.opened, self.name, self.reports_links = True, Attr("shot010"), True
        self.clip = Node(self, "plate", 0, 0)
        self.grade = Node(self, "grade", 200, 50, inputs=("Front", "Matte"))
        self.comp = Node(self, "comp", 400, 100, inputs=("Front", "Back"))
        self.write = PyWriteFileNode(self, "", 600, 100, inputs=("Front",), outputs=())
        self.old = Node(self, "purge_old", 0, -300)
        self.nodes = [self.clip, self.grade, self.comp, self.write, self.old]
        self.links = [(self.clip, self.grade, "Front"), (self.clip, self.comp, "Back"),
                      (self.grade, self.comp, "Front"), (self.comp, self.write, "Front")]
        self.calls = []

    def disconnect_node(self, node, socket):
        self.calls.append((node.name.value, socket))
        self.links = [l for l in self.links if not (l[1] is node and l[2] == socket)]


@pytest.fixture
def scene(bridge):
    flame = sys.modules["flame"]
    batch = Batch()
    flame.batch = batch

    def no_delete(obj):
        raise AssertionError("park_node must never delete")
    flame.delete = no_delete
    yield bridge, batch
    flame.batch = None


def park(bridge, params):
    _, port, token = bridge
    status, body, _ = call(port, "/execute", {"action": "park_node", "params": params}, token=token)
    return status, body


def steps(result):
    return {s["step"]: s["status"] for s in result["steps"]}


def test_a_node_is_disconnected_renamed_and_moved_aside(scene):
    bridge, batch = scene
    status, body = park(bridge, {"node": "grade"})
    assert status == 200, body
    r = body["result"]
    assert r["ok"] is True and r["name"] == "purge_grade"
    assert steps(r) == {"disconnect_inputs": "ok", "disconnect_outputs": "ok", "rename": "ok", "move": "ok"}
    assert all(batch.grade not in (src, dst) for src, dst, _ in batch.links)
    assert (batch.clip, batch.comp, "Back") in batch.links          # other links kept
    # Past the lowest pos_y of the nodes in use, one step along for the node parked there
    assert (batch.grade.pos_x.value, batch.grade.pos_y.value) == (200, -300)


def test_a_taken_purge_name_is_not_reused_and_parking_twice_keeps_the_name(scene):
    bridge, batch = scene
    batch.old.name.value = "purge_comp"
    r = park(bridge, {"node": "comp"})[1]["result"]
    assert r["name"] == "purge_comp_2"
    r = park(bridge, {"node": "purge_comp_2", "steps": ["rename"]})[1]["result"]
    assert r["name"] == "purge_comp_2" and r["ok"]


def test_one_step_per_call(scene):
    bridge, batch = scene
    r = park(bridge, {"node": "grade", "steps": ["rename"]})[1]["result"]
    assert [s["step"] for s in r["steps"]] == ["rename"]
    assert batch.calls == [] and batch.grade.pos_x.value == 200
    status, body = park(bridge, {"node": "purge_grade", "steps": ["delete"]})
    assert status == 500 and "steps must be among" in body["error"]


def test_a_step_flame_ignores_is_reported_and_the_others_still_run(scene):
    bridge, batch = scene
    batch.grade.name.ignore = True
    r = park(bridge, {"node": "grade"})[1]["result"]
    assert r["ok"] is False
    assert steps(r) == {"disconnect_inputs": "ok", "disconnect_outputs": "ok", "rename": "failed", "move": "ok"}
    assert "asked 'purge_grade', Flame has 'grade'" in r["steps"][2]["detail"]


def test_a_failing_disconnect_is_reported_and_the_rest_still_runs(scene, monkeypatch):
    bridge, batch = scene

    def refuse(node, socket):
        raise RuntimeError("socket busy")
    monkeypatch.setattr(batch, "disconnect_node", refuse)
    r = park(bridge, {"node": "grade"})[1]["result"]
    assert steps(r)["disconnect_inputs"] == "failed" and "Front: socket busy" in r["steps"][0]["detail"]
    assert steps(r)["disconnect_outputs"] == "failed" and "still fed: comp.Front" in r["steps"][1]["detail"]
    assert steps(r)["rename"] == "ok" and steps(r)["move"] == "ok" and r["ok"] is False


def test_without_connection_info_inputs_are_unknown_and_outputs_skipped(scene):
    bridge, batch = scene
    batch.reports_links = False
    r = park(bridge, {"node": "grade"})[1]["result"]
    assert steps(r)["disconnect_inputs"] == "unknown"
    assert steps(r)["disconnect_outputs"] == "skipped" and r["ok"] is False
    assert batch.calls == [("grade", "Front"), ("grade", "Matte")]   # every input, none elsewhere


def test_a_write_file_node_by_id_gets_its_new_id(scene):
    bridge, batch = scene
    fb = bridge[0]
    node_id = fb._render_nodes(batch)[0][0]
    r = park(bridge, {"node": node_id, "steps": ["move"]})[1]["result"]
    assert r["ok"] and r["id"] != node_id and r["id"] == fb._render_nodes(batch)[0][0]


def test_unknown_and_shared_names_are_refused(scene):
    bridge, batch = scene
    assert "No node 'nope'" in park(bridge, {"node": "nope"})[1]["error"]
    batch.comp.name.value = "grade"
    status, body = park(bridge, {"node": "grade"})
    assert status == 500 and "2 nodes are named 'grade'" in body["error"]
    assert batch.calls == []


def test_park_node_is_refused_while_read_only(scene):
    assert "park_node" not in scene[0][0]._READ_ACTIONS


def test_a_step_that_raises_is_reported_and_the_others_still_run(scene, monkeypatch):
    bridge, batch = scene

    def refuse(v):
        raise RuntimeError("name is locked")
    monkeypatch.setattr(batch.grade.name, "set_value", refuse)
    status, body = park(bridge, {"node": "grade"})
    assert status == 200
    r = body["result"]
    assert steps(r)["rename"] == "failed" and r["steps"][2]["detail"] == "name is locked"
    assert steps(r)["move"] == "ok" and r["ok"] is False


def test_a_node_named_like_a_longer_dotted_name_is_not_taken_for_it(scene):
    bridge, batch = scene
    batch.clip.name.value = "grade.v2"          # feeds comp's Back input
    status, body = park(bridge, {"node": "grade"})
    assert status == 200, body
    assert (batch.clip, batch.comp, "Back") in batch.links       # not the link of 'grade'


def test_an_empty_node_is_refused_not_matched_to_an_unnamed_node(scene):
    bridge, batch = scene
    batch.old.name.value = ""
    for ref in ("", None):
        status, body = park(bridge, {"node": ref} if ref is not None else {})
        assert status == 500 and "Name the node" in body["error"]
    assert batch.old.name.value == ""
