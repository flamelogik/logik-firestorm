"""The lease: who may change Flame while an agent holds it, priority boots at the
holder's natural break point, hand-over to the user, the per-agent batch group, and the
audit log. run_python stands in for any mutating call, get_version for a read."""

import json
import sys
import threading
import time
import types

import pytest

from conftest import call, flame_blocked, https_call


@pytest.fixture
def lease(bridge, monkeypatch):
    fb = bridge[0]

    def reset():
        fb._lease = None
        fb._waiters.clear()
        fb._booted.clear()
        fb._outcomes.clear()
        fb._contexts.clear()
        fb._audit_log.clear()
        with fb._render_jobs_lock:
            fb._render_jobs.clear()
    reset()
    monkeypatch.setattr(fb, "_ACQUIRE_POLL", 0.5)    # answer "waiting" quickly
    yield bridge
    reset()


def run(bridge, action, params=None, agent=None):
    _, port, token = bridge
    headers = {"X-Firestorm-Agent": agent} if agent else None
    status, body, _ = call(port, "/execute", {"action": action, "params": params or {}},
                           token=token, headers=headers)
    return status, body


def change(bridge, agent=None, code="result = 1"):
    return run(bridge, "run_python", {"code": code}, agent)


def acquire(bridge, agent, purpose="work", **kw):
    return run(bridge, "acquire_flame", dict({"agent": agent, "purpose": purpose}, **kw), agent)


def acquire_until(bridge, agent, timeout=5, **kw):
    """Ask again while the answer is "waiting", as the MCP server's acquire_flame does."""
    end = time.time() + timeout
    while True:
        s, body = acquire(bridge, agent, **kw)
        if s != 200 or body["result"]["state"] != "waiting" or time.time() > end:
            return s, body


def status(bridge):
    _, port, token = bridge
    return call(port, "/status", token=token)[1]


def test_status_without_the_token_does_not_say_who_holds_flame_or_why(lease):
    _, port, _ = lease
    acquire(lease, "build", purpose="shot010 comp for a client")
    plain = call(port, "/status")[1]
    assert plain["leased"] is True and "lease" not in plain and "busy_reason" not in plain
    assert "shot010" not in json.dumps(plain)
    assert status(lease)["lease"]["holder"] == "build"


def in_thread(fn, *args, **kwargs):
    out = {}
    t = threading.Thread(target=lambda: out.update(r=fn(*args, **kwargs)), daemon=True)
    t.start()
    return t, out


def until(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def fake_render_job(fb, state="running"):
    with fb._render_jobs_lock:
        fb._render_jobs["job1"] = {"job_id": "job1", "state": state}


# ---------------------------------------------------------------------------
# Without a lease, and the gate itself
# ---------------------------------------------------------------------------

def test_without_a_lease_everything_works_as_before(lease):
    assert status(lease)["lease"] is None
    assert change(lease)[0] == 200                       # no name, no lease: as today
    assert change(lease, agent="anyone")[0] == 200


def test_a_held_lease_refuses_everyone_elses_changes_and_never_reads(lease, tmp_path):
    assert acquire(lease, "build", purpose="rendering shot010")[1]["result"]["state"] == "granted"
    marker = tmp_path / "ran"
    for agent in ("other", None):
        s, body = change(lease, agent, code=f"open({str(marker)!r}, 'w').close()")
        assert s == 409
        assert "leased to 'build' (standard) for 'rendering shot010'" in body["error"]
        assert "s left" in body["error"] and "Nothing in Flame was changed" in body["error"]
        assert body["lease"]["holder"] == "build"
    assert not marker.exists()                           # a refused call changed nothing
    assert "carries no agent name" in change(lease)[1]["error"]
    assert run(lease, "get_version", agent="other")[0] == 200
    assert run(lease, "get_version")[0] == 200
    assert change(lease, "build")[0] == 200


def test_the_holders_calls_renew_it_and_an_expired_lease_frees_flame(lease):
    fb = lease[0]
    acquire(lease, "build", ttl=60)
    fb._lease["expires"] = time.time() + 5
    run(lease, "get_version", agent="build")             # any call by the holder renews it
    assert fb._lease["expires"] > time.time() + 50
    fb._lease["expires"] = time.time() - 1
    assert change(lease, "other")[0] == 200
    assert status(lease)["lease"] is None
    assert any(e["action"] == "lease: expired" and e["agent"] == "build" for e in fb._audit_log)


def test_release_frees_flame_and_only_the_holder_may_release(lease):
    acquire(lease, "build")
    s, body = run(lease, "release_flame", {"agent": "build"}, agent="other")
    assert s == 500 and "can't release the lease of 'build'" in body["error"]
    assert change(lease, "other")[0] == 409
    assert run(lease, "release_flame", {"agent": "build"}, agent="build")[1]["result"]["released"] is True
    assert change(lease, "other")[0] == 200


def test_a_malformed_agent_name_is_refused(lease):
    s, body = change(lease, agent="bad name; rm")
    assert s == 400 and "X-Firestorm-Agent" in body["error"]
    assert acquire(lease, "user")[0] == 500               # reserved for the hand-over


def test_read_only_still_refuses_first_and_the_lease_works_while_it_is_on(lease):
    fb = lease[0]
    fb.set_read_only(True)
    try:
        assert acquire(lease, "build")[1]["result"]["state"] == "granted"
        s, body = change(lease, "build")
        assert s == 403 and "read-only" in body["error"]
    finally:
        fb.set_read_only(False)


def test_a_call_let_in_before_the_lease_was_taken_does_not_run_after(lease, tmp_path):
    marker = tmp_path / "ran"
    with flame_blocked():
        t, out = in_thread(change, lease, "other", f"open({str(marker)!r}, 'w').close()")
        time.sleep(0.2)                                   # queued, waiting for Flame
        assert acquire(lease, "build", wait=False)[1]["result"]["state"] == "granted"
    t.join(5)
    s, body = out["r"]
    assert s == 500 and "leased to 'build'" in body["error"] and not marker.exists()


# ---------------------------------------------------------------------------
# Priority, boots at the natural break point
# ---------------------------------------------------------------------------

def test_a_priority_agent_boots_an_idle_standard_holder_at_once(lease):
    fb = lease[0]
    acquire(lease, "build", purpose="long build")
    s, body = acquire(lease, "urgent", purpose="fix the grade", klass="priority")
    assert s == 200 and body["result"]["lease"]["holder"] == "urgent"
    s, body = change(lease, "build")
    assert s == 409 and "taken from you by 'urgent' for 'fix the grade'" in body["error"]
    assert change(lease, "urgent")[0] == 200
    events = [e["action"] for e in fb._audit_log if e["action"].startswith("lease:")]
    assert events == ["lease: acquire", "lease: boot", "lease: acquire"]
    # Released: the booted agent may acquire again
    run(lease, "release_flame", {}, agent="urgent")
    assert acquire(lease, "build")[1]["result"]["state"] == "granted"
    assert change(lease, "build")[0] == 200


def test_a_boot_waits_for_the_holders_running_call(lease):
    acquire(lease, "build")
    t, out = in_thread(change, lease, "build", "import time; time.sleep(1.0); result = 'built'")
    assert until(lambda: (status(lease).get("running") or {}).get("action") == "run_python")
    t2, got = in_thread(acquire_until, lease, "urgent", purpose="quick fix", klass="priority")
    assert until(lambda: (status(lease)["lease"] or {}).get("pending_boot"))
    pending = status(lease)["lease"]["pending_boot"]
    assert pending["by"] == "urgent" and "run_python" in pending["waiting_on"]
    assert status(lease)["lease"]["holder"] == "build"
    t.join(5)
    assert out["r"][0] == 200 and out["r"][1]["result"]["result"] == "built"   # never interrupted
    t2.join(5)
    assert got["r"][1]["result"]["lease"]["holder"] == "urgent"


def test_a_boot_waits_for_a_render_and_the_holders_new_calls_are_rejected_meanwhile(lease):
    fb = lease[0]
    acquire(lease, "build")
    fake_render_job(fb)
    s, body = acquire(lease, "urgent", purpose="quick fix", klass="priority")
    assert s == 200 and body["result"]["state"] == "waiting"
    assert body["result"]["waiting_on"] == "render job job1"
    s, body = change(lease, "build")                     # after the boot was asked for
    assert s == 409 and "'urgent' (priority) is taking Flame for 'quick fix'" in body["error"]
    assert run(lease, "get_version", agent="build")[0] == 200     # reads still work
    fake_render_job(fb, "done")
    s, body = acquire(lease, "urgent", purpose="quick fix", klass="priority")
    assert body["result"]["state"] == "granted"


def test_max_wait_ends_the_wait_saying_what_it_waited_on_and_nothing_is_stuck(lease):
    fb = lease[0]
    acquire(lease, "build")
    fake_render_job(fb)
    s, body = acquire(lease, "urgent", klass="priority", max_wait=0.3)
    deadline = time.time() + 3
    while s == 200 and body["result"]["state"] == "waiting" and time.time() < deadline:
        s, body = acquire(lease, "urgent", klass="priority", max_wait=0.3)
    assert s == 500 and "max_wait" in body["error"] and "render job job1" in body["error"]
    assert status(lease)["lease"]["holder"] == "build" and "pending_boot" not in status(lease)["lease"]
    assert change(lease, "build")[0] == 200              # the holder carries on
    fake_render_job(fb, "done")
    time.sleep(0.1)
    assert status(lease)["lease"]["holder"] == "build"   # the timed-out boot never fires later


def test_a_boot_whose_asker_stopped_asking_is_given_up(lease):
    fb = lease[0]
    acquire(lease, "build")
    fake_render_job(fb)
    assert acquire(lease, "urgent", klass="priority")[1]["result"]["state"] == "waiting"
    fb._waiters[0]["seen"] = time.time() - fb._WAITER_STALE - 1
    st = status(lease)["lease"]
    assert st["holder"] == "build" and "pending_boot" not in st
    fake_render_job(fb, "done")
    assert status(lease)["lease"]["holder"] == "build"
    assert change(lease, "build")[0] == 200
    assert any(e["action"] == "lease: acquire given up" for e in fb._audit_log)


def test_wait_false_refuses_at_once_and_leaves_no_waiter(lease):
    fb = lease[0]
    acquire(lease, "build")
    fake_render_job(fb)
    s, body = acquire(lease, "urgent", klass="priority", wait=False)
    assert s == 500 and "wait is false" in body["error"]
    assert body["traceback"] == ""  # a refusal says why, with no bridge frames or paths
    assert fb._waiters == [] and status(lease)["lease"]["holder"] == "build"


def test_a_priority_agent_never_boots_another_they_queue(lease):
    acquire(lease, "first", klass="priority")
    s, body = acquire(lease, "second", klass="priority")
    assert body["result"]["state"] == "waiting" and "'first' (priority)" in body["result"]["waiting_on"]
    assert change(lease, "first")[0] == 200
    run(lease, "release_flame", {}, agent="first")
    s, body = acquire(lease, "second", klass="priority")
    assert body["result"]["state"] == "granted"


def test_hold_keeps_the_booted_agents_call_until_the_lease_comes_back(lease):
    acquire(lease, "build", purpose="long build")
    acquire(lease, "urgent", klass="priority", queued_calls="hold")
    t, out = in_thread(change, lease, "build", "result = 'after'")
    time.sleep(0.4)
    assert t.is_alive()                                  # held, not refused
    run(lease, "release_flame", {}, agent="urgent")
    t.join(5)
    assert out["r"][0] == 200 and out["r"][1]["result"]["result"] == "after"
    assert status(lease)["lease"]["holder"] == "build"    # given back


def test_a_held_call_gives_up_and_never_runs_later(lease, monkeypatch, tmp_path):
    fb = lease[0]
    monkeypatch.setattr(fb, "_HOLD_LIMIT", 0.3)
    marker = tmp_path / "ran"
    acquire(lease, "build")
    acquire(lease, "urgent", klass="priority", queued_calls="hold")
    s, body = change(lease, "build", f"open({str(marker)!r}, 'w').close()")
    assert s == 409 and "was held" in body["error"] and "will not run later" in body["error"]
    run(lease, "release_flame", {}, agent="urgent")
    time.sleep(0.2)
    assert not marker.exists()


# ---------------------------------------------------------------------------
# Hand-over to the user
# ---------------------------------------------------------------------------

def test_hand_over_boots_the_holder_and_gives_flame_to_the_user_until_released(lease):
    acquire(lease, "build")
    s, body = run(lease, "hand_over", {"purpose": "client review"}, agent="main")
    assert s == 200 and body["result"]["lease"]["holder"] == "user"
    st = status(lease)["lease"]
    assert st["holder"] == "user" and st["class"] == "user" and st["handed_over_by"] == "main"
    for agent in ("build", "main", None):
        s, body = change(lease, agent)
        assert s == 409
    assert "the user (handed over) for 'client review'" in change(lease, "main")[1]["error"]
    assert change(lease, "user")[0] == 200               # the dashboard sends "user"
    assert acquire(lease, "urgent", klass="priority", wait=False)[0] == 500   # the person is never booted
    assert run(lease, "release_flame", {"agent": "user"}, agent="main")[1]["result"]["released"]
    assert change(lease, "build")[0] == 200


def test_hand_over_needs_a_named_caller_and_a_holder_can_hand_over_its_own(lease):
    assert run(lease, "hand_over", {"purpose": "x"})[0] == 500
    acquire(lease, "main", klass="priority")
    s, body = run(lease, "hand_over", {"purpose": "look"}, agent="main")
    assert body["result"]["lease"]["holder"] == "user"


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

def test_the_audit_log_names_callers_and_arguments_but_never_code_or_secrets(lease):
    code = "x = 1\n" + "y = 'secret stuff'\n" * 50
    acquire(lease, "build")
    change(lease, "build", code)
    change(lease, "other")
    run(lease, "get_version", agent="build")              # reads stay out of it
    run(lease, "set_context_variable", {"name": "a", "value": "b", "api_token": "abc"}, agent="build")
    s, body = run(lease, "get_audit_log", {"agent": "build"})
    entries = body["result"]["entries"]
    actions = [e["action"] for e in entries]
    assert actions == ["lease: acquire", "run_python", "set_context_variable"]
    rp = entries[1]
    assert rp["agent"] == "build" and rp["status"] == "ok"
    assert rp["args"]["code"].startswith(f"<{len(code)} chars> x = 1") and "secret stuff" not in str(rp)
    assert entries[2]["args"]["api_token"] == "<left out>"
    other = run(lease, "get_audit_log", {"agent": "other"})[1]["result"]["entries"]
    assert other[0]["error"] == "blocked: lease"
    _, port, token = lease
    log = call(port, "/log", token=token)[1]["log"]
    assert any(e.get("agent") == "build" and e["action"] == "run_python" for e in log)


# ---------------------------------------------------------------------------
# The agent's batch group (restore_context)
# ---------------------------------------------------------------------------

class Group:
    def __init__(self, flame, name, opened=False):
        self.flame, self.name, self.opened = flame, f"'{name}'", opened
        self.batch_iterations = []

    def iterate(self):
        self.batch_iterations.append(object())

    def open(self):
        self.opened = True
        self.flame.batch = self

    def close(self):
        if self.flame.batch is self:
            raise RuntimeError("Cannot close the current batch group")
        self.opened = False


@pytest.fixture
def groups(lease):
    flame = sys.modules["flame"]
    a, b = Group(flame, "shot010", opened=True), Group(flame, "shot020")
    flame.batch = a
    project = types.SimpleNamespace(name="'proj'", current_workspace=types.SimpleNamespace(
        desktop=types.SimpleNamespace(batch_groups=[a, b])))
    flame.projects = types.SimpleNamespace(current_project=project)
    yield lease, flame, a, b, project
    flame.batch = None


def test_the_context_is_recorded_and_a_restore_that_could_lose_changes_is_refused(groups):
    lease, flame, a, b, project = groups
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r["context"]["restored"] is None and r["context"]["batch_group"] == "shot010"
    run(lease, "release_flame", {}, agent="one")
    acquire(lease, "two")
    b.open()                                             # agent two works in shot020
    run(lease, "release_flame", {}, agent="two")
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r["state"] == "granted" and r["lease"]["holder"] == "one"     # granted all the same
    assert r["context"]["restored"] is False and r["context"]["asked"] == "shot010"
    assert r["context"]["batch_group"] == "shot020" and "Nothing was changed" in r["context"]["error"]
    assert flame.batch is b


def test_a_safe_restore_switches_back(groups, monkeypatch):
    lease, flame, a, b, project = groups
    monkeypatch.setattr(lease[0], "_may_have_unsaved_changes", lambda bg: False)
    acquire(lease, "one", restore_context=True)
    run(lease, "release_flame", {}, agent="one")
    b.open()
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r["context"]["restored"] is True and r["context"]["batch_group"] == "shot010"
    assert flame.batch is a
    assert any(e["action"] == "lease: restore context" and e["to"] == "shot010" for e in lease[0]._audit_log)


def test_the_project_is_checked_never_switched_and_strict_gives_the_lease_up(groups):
    lease, flame, a, b, project = groups
    acquire(lease, "one", restore_context=True)
    run(lease, "release_flame", {}, agent="one")
    b.open()
    project.name = "'other_project'"
    s, body = acquire(lease, "one", restore_context=True, strict_context=True)
    assert s == 500 and "never switches projects" in body["error"] and "given up" in body["error"]
    assert status(lease)["lease"] is None and flame.batch is b


def test_the_context_follows_the_agents_own_changes(groups):
    lease, flame, a, b, project = groups
    fb = lease[0]
    acquire(lease, "one", restore_context=True)
    b.open()
    change(lease, "one")                                 # a change by the holder notes its group
    assert fb._contexts["one"]["batch_group"] == "shot020"


def test_status_shows_what_is_running(lease):
    fb = lease[0]
    fake_render_job(fb)
    assert status(lease)["busy_reason"] == "render job job1"
    fake_render_job(fb, "done")
    assert status(lease)["busy_reason"] is None


def test_a_priority_waiter_goes_before_a_standard_one_that_asked_first(lease):
    acquire(lease, "first", klass="priority")
    assert acquire(lease, "slow", purpose="batch work")[1]["result"]["state"] == "waiting"
    assert acquire(lease, "fast", klass="priority")[1]["result"]["state"] == "waiting"
    run(lease, "release_flame", {}, agent="first")
    assert status(lease)["lease"]["holder"] == "fast"
    assert status(lease)["lease"]["waiting"][0]["agent"] == "slow"


def test_the_remote_listener_is_gated_the_same_way(lease, remote):
    _, rport, rtoken, cert = remote
    acquire(lease, "build", purpose="long build")
    s, body, _ = https_call(rport, cert, "/execute", {"action": "run_python", "params": {"code": "result = 1"}},
                            token=rtoken)
    assert s == 409 and "leased to 'build'" in body["error"]
    s, body, _ = https_call(rport, cert, "/execute", {"action": "get_version", "params": {}}, token=rtoken)
    assert s == 200


def test_max_wait_zero_still_gets_a_free_or_idle_lease(lease):
    assert acquire(lease, "build", max_wait=0)[1]["result"]["state"] == "granted"
    assert acquire(lease, "urgent", klass="priority", max_wait=0)[1]["result"]["lease"]["holder"] == "urgent"


def test_restore_context_with_save_first_iterates_the_group_left_then_switches_back(groups):
    lease, flame, a, b, project = groups
    acquire(lease, "one", restore_context=True)
    run(lease, "release_flame", {}, agent="one")
    b.open()
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r["context"]["restored"] is False and b.batch_iterations == []     # off by default
    run(lease, "release_flame", {}, agent="one")
    # save_first covers the group left, not the one to go back to, which is open in the background
    r = acquire(lease, "one", restore_context=True, save_first=True)[1]["result"]
    assert r["context"]["restored"] is False and "discard_changes=True as well" in r["context"]["error"]
    assert b.batch_iterations == [] and flame.batch is b                      # refused before saving anything
    run(lease, "release_flame", {}, agent="one")
    r = acquire(lease, "one", restore_context=True, save_first=True, discard_changes=True)[1]["result"]
    assert r["context"]["restored"] is True and flame.batch is a
    assert len(b.batch_iterations) == 1 and a.batch_iterations == []          # the group left was saved, once


def test_a_restore_asked_for_while_waiting_still_happens_when_the_grant_came_between_requests(groups, monkeypatch):
    lease, flame, a, b, project = groups
    monkeypatch.setattr(lease[0], "_may_have_unsaved_changes", lambda bg: False)
    acquire(lease, "one", restore_context=True)
    run(lease, "release_flame", {}, agent="one")
    acquire(lease, "two")
    b.open()                                             # two leaves Flame on shot020
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r["state"] == "waiting"
    run(lease, "release_flame", {}, agent="two")         # the grant to one happens now, between requests
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r["state"] == "granted" and r["context"]["restored"] is True
    assert flame.batch is a
    r = acquire(lease, "one", restore_context=True)[1]["result"]
    assert r.get("already_held") is True and "context" not in r      # owed once, not on every ask


def test_a_restore_still_running_is_not_reported_as_nothing_done_and_strict_keeps_the_lease(groups, monkeypatch):
    lease, flame, a, b, project = groups
    fb = lease[0]
    monkeypatch.setattr(fb, "_may_have_unsaved_changes", lambda bg: False)
    monkeypatch.setattr(fb, "_CONTEXT_TIMEOUT", 0.3)
    acquire(lease, "one", restore_context=True)
    run(lease, "release_flame", {}, agent="one")
    b.open()
    real_open = a.open
    a.open = lambda: (time.sleep(1.0), real_open())     # a slow switch back
    s, body = acquire(lease, "one", restore_context=True, strict_context=True)
    assert s == 200, body
    r = body["result"]
    assert r["context"]["in_progress"] is True and "nothing was done" not in r["context"]["error"]
    assert r["lease"]["holder"] == "one" and "lease_given_up" not in r["context"]
    time.sleep(1.5)
    assert flame.batch is a                              # and it did finish


def test_the_person_at_the_dashboard_can_end_any_lease_and_an_agent_only_its_own(lease):
    acquire(lease, "build")
    s, body = run(lease, "release_flame", {"agent": "build"}, agent="other")
    assert s == 500 and "can't release the lease of 'build'" in body["error"]
    assert status(lease)["lease"]["holder"] == "build"
    s, body = run(lease, "release_flame", {"agent": "build"}, agent="user")
    assert s == 200 and body["result"]["released"] is True and status(lease)["lease"] is None
    ends = [e for e in lease[0]._audit_log if e.get("action") == "lease: release"]
    assert ends and ends[-1].get("by") == "user"
