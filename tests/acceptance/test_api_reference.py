"""The API reference read from the running flame module, describe_node_type, and
run_python's printed output, errors and timeout, with a stand-in Flame."""

import os
import sys

import pytest

from conftest import REPO, call

# Shaped like Boost.Python's docstrings in Flame: a signature line, the text, then a
# C++ signature block that the reference leaves out
CREATE_NODE_DOC = """
create_node( (PyStandIn)arg1, (str)node_type) -> object :
    Create a node of the given type in the batch.
    Keyword arguments:
    node_type -- The type of node.

    C++ signature :
        boost::python::api::object create_node(PyStandIn {lvalue},std::string)
"""


class PyStandIn:
    """A stand-in for a Flame class."""

    def create_node(self, node_type):
        return StandInNode(node_type)
    create_node.__doc__ = CREATE_NODE_DOC

    @property
    def name(self):
        """The object's name."""
        return "standin"

    opened = True


class StandInNode:
    """A stand-in for a batch node."""

    def __init__(self, node_type):
        self.type = node_type
        self.saturation = Attribute(1.0)
        self.input_sockets, self.output_sockets = ["Front"], ["Result"]
        # As in Flame: the names are listed here, not in dir(), and some can't be read
        self.attributes = ["type", "saturation", "duration"]

    @property
    def duration(self):
        raise RuntimeError("This attribute is only available when using the Duration mode.")


class Attribute:
    """A stand-in for PyAttribute: str() adds quotes, get_value() doesn't."""

    def __init__(self, value):
        self.value = value

    def get_value(self):
        return self.value

    def __str__(self):
        return repr(self.value)


@pytest.fixture(scope="module")
def flame_api(bridge):
    flame = sys.modules["flame"]
    deleted = []
    flame.PyStandIn = PyStandIn
    flame.standin = PyStandIn()
    flame.batch = PyStandIn()
    flame.delete = deleted.append
    bridge[0]._api_index_cache.clear()
    yield bridge, deleted


def run(port, token, action, params):
    status, body, _ = call(port, "/execute", {"action": action, "params": params}, token=token)
    return status, body


def test_introspect_a_class_lists_members_with_signatures(flame_api):
    (_, port, token), _ = flame_api
    status, body = run(port, token, "introspect", {"path": "flame.PyStandIn"})
    assert status == 200
    r = body["result"]
    assert r["kind"] == "class" and r["doc"] == "A stand-in for a Flame class."
    members = {m["name"]: m for m in r["members"]}
    assert members["create_node"]["kind"] == "method"
    assert members["create_node"]["signature"] == "create_node( (PyStandIn)arg1, (str)node_type) -> object"
    assert members["create_node"]["summary"] == "Create a node of the given type in the batch."
    assert members["name"] == {"name": "name", "kind": "property", "summary": "The object's name."}
    assert "create_node" in r["attrs"]                       # kept for older callers


def test_introspect_a_method_gives_its_docstring_without_cpp(flame_api):
    (_, port, token), _ = flame_api
    r = run(port, token, "introspect", {"path": "flame.PyStandIn.create_node"})[1]["result"]
    assert r["signature"].startswith("create_node(")
    assert "node_type -- The type of node." in r["doc"]
    assert "C++" not in r["doc"] and "boost" not in r["doc"]


def test_introspect_an_objects_property_reads_the_class_doc(flame_api):
    (_, port, token), _ = flame_api
    r = run(port, token, "introspect", {"path": "flame.standin.name"})[1]["result"]
    assert r["value"] == "standin"
    assert r["kind"] == "property" and r["doc"] == "The object's name."
    r = run(port, token, "introspect", {"path": "flame.standin"})[1]["result"]
    assert r["type"] == "PyStandIn" and r["doc"] == "A stand-in for a Flame class."
    assert any(m["name"] == "create_node" for m in r["members"])
    # An attribute on the object, not its class, as a clip's name is in Flame
    flame = sys.modules["flame"]
    flame.standin.label = "x"
    r = run(port, token, "introspect", {"path": "flame.standin"})[1]["result"]
    assert {"name": "label", "kind": "attribute"} in r["members"]


def test_search_api_puts_an_exact_name_first(flame_api):
    (_, port, token), _ = flame_api
    first = run(port, token, "search_api", {"query": "name"})[1]["result"]["results"][0]
    assert first["path"] == "flame.PyStandIn.name"


def test_search_api_finds_names_first(flame_api):
    (_, port, token), _ = flame_api
    status, body = run(port, token, "search_api", {"query": "create node"})
    assert status == 200
    first = body["result"]["results"][0]
    assert first["path"] == "flame.PyStandIn.create_node" and first["kind"] == "method"
    assert first["signature"].startswith("create_node(")
    # Docstring text is searched too
    paths = [r["path"] for r in run(port, token, "search_api", {"query": "keyword type of node"})[1]["result"]["results"]]
    assert "flame.PyStandIn.create_node" in paths
    status, body = run(port, token, "search_api", {"query": "  "})
    assert status == 500 and "Give a query" in body["error"]


def test_search_api_is_allowed_while_read_only(flame_api):
    (fb, _, _), _ = flame_api
    assert "search_api" in fb._READ_ACTIONS and "introspect" in fb._READ_ACTIONS
    assert "describe_node_type" not in fb._READ_ACTIONS     # it creates a node


def test_describe_node_type_lists_node_attributes_and_deletes_the_node(flame_api):
    (_, port, token), deleted = flame_api
    status, body = run(port, token, "describe_node_type", {"type": "Colour Correct"})
    assert status == 200
    r = body["result"]
    assert r["attributes"]["saturation"] == "1.0" and r["attributes"]["type"] == "Colour Correct"
    assert r["attributes"]["duration"].startswith("<cannot read: This attribute is only available")
    assert "input_sockets" not in r["attributes"]
    assert r["input_sockets"] == ["Front"] and r["output_sockets"] == ["Result"]
    assert len(deleted) == 1 and deleted[0].type == "Colour Correct"


def test_run_python_returns_what_it_printed(flame_api):
    (_, port, token), _ = flame_api
    status, body = run(port, token, "run_python", {"code": "print('hello')\nresult = 6 * 7"})
    assert status == 200
    assert body["result"] == {"ok": True, "result": "42", "stdout": "hello\n"}
    r = run(port, token, "run_python", {"code": "result = 1"})[1]["result"]
    assert "stdout" not in r


def test_run_python_error_says_where_and_what_was_printed(flame_api):
    (_, port, token), _ = flame_api
    status, body = run(port, token, "run_python", {"code": "print('before')\nx = 1\nundefined_name"})
    assert status == 500
    assert body["error"].startswith("NameError: name 'undefined_name' is not defined")
    assert 'File "<string>", line 3' in body["error"]
    assert body["error"].count("is not defined") == 1          # said once, not again in Where
    assert "Printed before the error:\nbefore" in body["error"]
    assert body["traceback"] == ""                           # not the bridge's own frames
    log = call(port, "/log", token=token)[1]["log"]
    assert log[-1]["error"] == "NameError: name 'undefined_name' is not defined"


def test_run_python_timeout_stops_a_loop_that_catches_everything(flame_api):
    (_, port, token), _ = flame_api
    code = "print('start')\nwhile True:\n    try:\n        pass\n    except Exception:\n        pass\n"
    status, body = run(port, token, "run_python", {"code": code, "timeout": 0.3})
    assert status == 500
    assert body["error"].startswith("Stopped after the 0.3 s timeout.")
    assert "Printed before the error:\nstart" in body["error"]
    # The trace is gone and printing is back to normal afterwards
    r = run(port, token, "run_python", {"code": "import sys\nprint('x')\nresult = sys.gettrace() is None"})[1]["result"]
    assert r == {"ok": True, "result": "True", "stdout": "x\n"}


def test_run_python_timeout_must_stay_below_the_request_limit(flame_api):
    (fb, port, token), _ = flame_api
    for bad in (0, -1, fb._DISPATCH_TIMEOUT):
        status, body = run(port, token, "run_python", {"code": "result = 1", "timeout": bad})
        assert status == 500 and "timeout must be between" in body["error"]


def test_the_guide_ships_with_the_server():
    with open(os.path.join(REPO, "mcp_server", "flame_api_guide.md"), encoding="utf-8") as f:
        text = f.read()
    assert text.startswith("# ") and "PyAttribute" in text


def test_run_python_says_when_the_code_swallowed_its_timeout(flame_api):
    # Python drops the trace function once it raises, so a bare except runs on
    (_, port, token), _ = flame_api
    code = ("import time\ndef spin():\n    t = time.time()\n    while time.time() - t < 0.8:\n"
            "        pass\ntry:\n    spin()\nexcept:\n    pass\nresult = 1")
    status, body = run(port, token, "run_python", {"code": code, "timeout": 0.2})
    assert status == 500
    assert body["error"].startswith("The 0.2 s timeout fired, but the code caught it")


def test_sys_exit_in_run_python_is_an_error_and_the_bridge_carries_on(flame_api):
    # SystemExit isn't an Exception: let through, it ended the drain and no action ran again
    (_, port, token), _ = flame_api
    status, body = run(port, token, "run_python", {"code": "import sys\nsys.exit(3)"})
    assert status == 500 and body["error"].startswith("SystemExit: 3")
    status, body = run(port, token, "run_python", {"code": "result = 2"})
    assert status == 200 and body["result"]["result"] == "2"
