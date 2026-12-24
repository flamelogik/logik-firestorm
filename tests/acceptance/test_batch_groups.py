"""switch_batch_group and batch_iterate's group check, with stand-in batch groups that
behave as production users report Flame's do: open() on a group already open in the
background doesn't make it current, close() on the current group fails, and close() on
a background group reloads it from its last save."""

import sys
import types

import pytest

from conftest import call


class Name:
    def __init__(self, value):
        self.value = value

    def __str__(self):
        return f"'{self.value}'"      # as PyAttribute prints


class Group:
    def __init__(self, flame, name, opened=False, changes=()):
        self.flame, self.name, self.opened = flame, Name(name), opened
        self.changes, self.calls, self.iterations = list(changes), [], 0

    def open(self):
        self.calls.append("open")
        if self.flame.open_fails:
            raise RuntimeError("open refused")
        if not self.opened:
            self.opened = True
            self.flame.batch = self
        # Already open in the background: nothing changes, as reported

    def close(self):
        self.calls.append("close")
        if self.flame.batch is self:
            raise RuntimeError("Cannot close the current batch group")
        self.opened = False
        self.changes = []             # reloaded from its last save

    @property
    def batch_iterations(self):
        return [object()] * self.iterations

    def iterate(self):
        self.calls.append("iterate")
        if getattr(self, "iterate_fails", None):
            raise RuntimeError(self.iterate_fails)
        if not getattr(self, "iterate_adds_nothing", False):
            self.iterations += 1


@pytest.fixture
def groups(bridge):
    flame = sys.modules["flame"]
    flame.open_fails = False
    a = Group(flame, "shot010", opened=True, changes=["grade"])
    b = Group(flame, "shot020", opened=True, changes=["roto"])      # open in the background
    c = Group(flame, "shot030")                                     # not open
    flame.batch = a
    desktop = types.SimpleNamespace(batch_groups=[a, b, c])
    flame.projects = types.SimpleNamespace(current_project=types.SimpleNamespace(
        current_workspace=types.SimpleNamespace(desktop=desktop)))
    yield bridge, flame, a, b, c, desktop
    flame.batch = None


def run(bridge, action, params):
    _, port, token = bridge
    status, body, _ = call(port, "/execute", {"action": action, "params": params}, token=token)
    return status, body


def test_switching_needs_consent_and_changes_nothing_without_it(groups):
    bridge, flame, a, b, c, _ = groups
    for target in ("shot020", "shot030"):
        status, body = run(bridge, "switch_batch_group", {"name": target})
        assert status == 500 and body["error"].startswith("Nothing was changed.")
        assert "'shot010' stays open in the background" in body["error"]
    assert "'shot020' is open in the background" in run(bridge, "switch_batch_group", {"name": "shot020"})[1]["error"]
    assert flame.batch is a and a.calls == b.calls == c.calls == []
    assert b.changes == ["roto"] and b.opened


def test_switching_to_a_group_not_yet_open_opens_it(groups):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "switch_batch_group", {"name": "shot030", "discard_changes": True})
    assert status == 200, body
    assert body["result"] == {"current": "shot030", "previous": "shot010", "switched": True, "steps": ["open"]}
    assert flame.batch is c and a.calls == [] and a.changes == ["grade"]


def test_switching_to_a_background_group_closes_and_opens_it(groups):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "switch_batch_group", {"name": "shot020", "discard_changes": True})
    assert status == 200, body
    assert body["result"]["current"] == "shot020" and body["result"]["steps"] == ["close", "open"]
    assert flame.batch is b and a.calls == []           # the current group is never closed


def test_without_a_current_group_a_closed_group_opens_without_consent(groups):
    bridge, flame, a, b, c, _ = groups
    flame.batch = None
    status, body = run(bridge, "switch_batch_group", {"name": "shot030"})
    assert status == 200 and body["result"]["current"] == "shot030"


def test_the_current_group_is_a_no_op(groups):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "switch_batch_group", {"name": "shot010"})
    assert status == 200 and body["result"]["switched"] is False and a.calls == []


def test_a_switch_flame_does_not_make_is_an_error(groups, monkeypatch):
    bridge, flame, a, b, c, _ = groups
    monkeypatch.setattr(Group, "open", lambda self: self.calls.append("open"))   # never switches
    status, body = run(bridge, "switch_batch_group", {"name": "shot030", "discard_changes": True})
    assert status == 500 and "current batch group is 'shot010', not 'shot030', after open" in body["error"]


def test_a_failed_open_says_what_was_done(groups):
    bridge, flame, a, b, c, _ = groups
    flame.open_fails = True
    status, body = run(bridge, "switch_batch_group", {"name": "shot020", "discard_changes": True})
    assert status == 500
    assert "failed after close: open refused" in body["error"] and "now 'shot010'" in body["error"]


def test_unknown_and_ambiguous_names_are_refused(groups):
    bridge, flame, a, b, c, desktop = groups
    assert "not found" in run(bridge, "switch_batch_group", {"name": "nope"})[1]["error"]
    desktop.batch_groups.append(Group(flame, "shot030"))
    status, body = run(bridge, "switch_batch_group", {"name": "shot030", "discard_changes": True})
    assert status == 500 and "2 batch groups are named 'shot030'" in body["error"]
    assert c.calls == []


def test_switch_batch_group_is_refused_while_read_only(groups):
    fb = groups[0][0]
    assert "switch_batch_group" not in fb._READ_ACTIONS


def test_batch_iterate_checks_the_group_it_was_given(groups):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "batch_iterate", {"group": "shot020"})
    assert status == 500 and "current batch group is 'shot010', not 'shot020'" in body["error"]
    assert a.iterations == 0
    status, body = run(bridge, "batch_iterate", {"group": "shot010"})
    assert status == 200 and body["result"] == {"status": "iterated", "batch_group": "shot010"}
    status, body = run(bridge, "batch_iterate", {})
    assert status == 200 and body["result"] == {"status": "iterated"}
    assert a.iterations == 2


def test_save_first_alone_does_not_cover_a_target_open_in_the_background(groups):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "switch_batch_group", {"name": "shot020", "save_first": True})
    assert status == 500 and body["error"].startswith("Nothing was changed.")
    assert "'shot020' is open in the background" in body["error"]
    assert "never 'shot020'" in body["error"] and "discard_changes=True as well" in body["error"]
    # Refused before anything was saved: no iteration, no close, no open
    assert flame.batch is a and a.iterations == 0 and a.calls == [] and b.calls == [] and b.changes == ["roto"]


def test_save_first_with_discard_changes_iterates_the_group_left_then_reloads_the_target(groups):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "switch_batch_group", {"name": "shot020", "save_first": True, "discard_changes": True})
    assert status == 200, body
    assert body["result"]["steps"] == ["iterate", "close", "open"] and flame.batch is b
    assert a.iterations == 1 and a.calls == ["iterate"]     # the group left, once, before any close or open
    assert b.calls == ["close", "open"] and b.iterations == 0


def test_a_failed_iterate_changes_nothing(groups):
    bridge, flame, a, b, c, _ = groups
    a.iterate_fails = "disk full"
    for name, flags in (("shot030", {"save_first": True}),
                        ("shot020", {"save_first": True, "discard_changes": True})):
        status, body = run(bridge, "switch_batch_group", dict({"name": name}, **flags))
        assert status == 500
        assert body["error"].startswith("Nothing was changed: saving 'shot010' as a batch iteration first failed (disk full)")
    assert flame.batch is a and a.iterations == 0 and b.calls == c.calls == [] and b.changes == ["roto"]


def test_an_iterate_that_adds_no_iteration_is_not_taken_as_saved(groups):
    bridge, flame, a, b, c, _ = groups
    a.iterate_adds_nothing = True       # Flame said nothing, the count did not move
    status, body = run(bridge, "switch_batch_group", {"name": "shot030", "save_first": True})
    assert status == 500 and "did not add an iteration that can be read back (count 0 before, 0 after)" in body["error"]
    assert flame.batch is a and b.calls == c.calls == []


def test_an_iteration_count_flame_does_not_give_is_not_taken_as_saved(groups):
    bridge, flame, a, b, c, _ = groups
    Group.batch_iterations = property(lambda self: (_ for _ in ()).throw(RuntimeError("no")))
    try:
        status, body = run(bridge, "switch_batch_group", {"name": "shot030", "save_first": True})
    finally:
        del Group.batch_iterations
        Group.batch_iterations = property(lambda self: [object()] * self.iterations)
    assert status == 500 and "count None before" in body["error"] and flame.batch is a and c.calls == []


@pytest.mark.parametrize("flags, saved, ok", [
    ({}, 0, False),                                          # still refused by default
    ({"discard_changes": True}, 0, True),
    ({"save_first": True}, 1, True),
    ({"save_first": True, "discard_changes": True}, 1, True),
    ({"save_first": False, "discard_changes": False}, 0, False),
])
def test_save_first_and_discard_changes_combinations(groups, flags, saved, ok):
    bridge, flame, a, b, c, _ = groups
    status, body = run(bridge, "switch_batch_group", dict({"name": "shot030"}, **flags))
    assert (status == 200) is ok and a.iterations == saved
    if not ok:
        assert "save_first=True" in body["error"] and c.calls == []


def test_switching_to_the_current_group_saves_nothing(groups):
    bridge, flame, a, b, c, _ = groups
    run(bridge, "switch_batch_group", {"name": "shot010", "save_first": True})
    assert a.iterations == 0 and a.calls == []
