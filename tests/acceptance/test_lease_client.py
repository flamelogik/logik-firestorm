"""The MCP server's side of the lease: every tool takes an `agent` name, sent with that
call only, so subagents sharing one server process are told apart; acquire_flame asks
again while the bridge says "waiting"."""

import asyncio
import os
import subprocess
import sys
import threading

import pytest

from conftest import REPO


@pytest.fixture
def client(bridge, monkeypatch):
    fb, port, token = bridge
    from mcp_server import server, tools_lease, tools_python
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("FIRESTORM_TOKEN", token)
    for name in ("FIRESTORM_REMOTE_DIR", "FIRESTORM_AGENT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(server, "_bridge_cache", {"url": None, "expires": 0})
    monkeypatch.setattr(fb, "_ACQUIRE_POLL", 0.3)

    def reset():
        fb._lease = None
        fb._waiters.clear()
        fb._booted.clear()
        fb._outcomes.clear()
        fb._audit_log.clear()
        with fb._render_jobs_lock:
            fb._render_jobs.clear()
    reset()
    yield fb, server, tools_lease, tools_python
    reset()


def test_the_agent_argument_goes_with_that_call(client):
    fb, server, lease, py = client
    assert lease.acquire_flame("build", "long build")["state"] == "granted"
    assert py.run_python("result = 2", agent="build")["ok"] is True     # let through as the holder
    with pytest.raises(server.BridgeError, match="leased to 'build'"):
        py.run_python("result = 3", agent="other")
    assert server.flame_status(agent="build")["agent"] == "build"
    assert server.flame_status()["lease"]["holder"] == "build"
    assert lease.release_flame("build")["released"] is True and fb._lease is None


def test_a_call_without_a_name_is_refused_with_the_hint(client):
    fb, server, lease, py = client
    lease.acquire_flame("build", "long build")
    with pytest.raises(server.BridgeError, match=r"pass agent='<your name>' on every Firestorm call"):
        py.run_python("result = 1")


def test_two_names_from_one_process_hold_and_queue_like_two_processes(client):
    fb, server, lease, py = client
    assert lease.acquire_flame("sub-a", "shot010")["state"] == "granted"
    with pytest.raises(server.BridgeError, match="wait is false"):
        lease.acquire_flame("sub-b", "shot020", wait=False)
    lease.release_flame("sub-a")
    assert lease.acquire_flame("sub-b", "shot020")["lease"]["holder"] == "sub-b"
    assert py.run_python("result = 1", agent="sub-b")["ok"] is True
    with pytest.raises(server.BridgeError, match="leased to 'sub-b'"):
        py.run_python("result = 1", agent="sub-a")


def test_overlapping_calls_never_see_each_others_name(client, monkeypatch):
    fb, server, lease, py = client
    lease.acquire_flame("sub-a", "shot010")
    results = {}
    # Widen the gap between a call starting and its header being made, where a name
    # shared across threads would be overwritten by another call's
    find = server._find_bridge
    gate = threading.Barrier(20, timeout=10)

    def slow_find():
        try:
            gate.wait()
        except threading.BrokenBarrierError:
            pass
        return find()
    monkeypatch.setattr(server, "_find_bridge", slow_find)

    def work(name, i):
        code = f"import time; time.sleep(0.01); result = '{name}-{i}'"
        try:
            results[(name, i)] = py.run_python(code, agent=name)["result"]
        except server.BridgeError as exc:
            results[(name, i)] = f"refused: {exc}"

    threads = [threading.Thread(target=work, args=(n, i)) for i in range(10) for n in ("sub-a", "sub-b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    for (name, i), r in results.items():
        if name == "sub-a":
            assert r == f"sub-a-{i}"
        else:
            assert r.startswith("refused:") and "leased to 'sub-a'" in r
    assert len(results) == 20
    # The bridge saw each call under the name it was made with
    for e in fb._audit_log:
        if e["action"] == "run_python":
            who = e["agent"]
            assert who in e["args"]["code"] or e.get("error") == "blocked: lease"
            assert (e["status"] == "ok") is (who == "sub-a")


def test_firestorm_agent_is_the_default_and_the_argument_wins(client, monkeypatch):
    fb, server, lease, py = client
    monkeypatch.setenv("FIRESTORM_AGENT", "builder")
    assert lease.acquire_flame("", "x")["lease"]["holder"] == "builder"
    assert py.run_python("result = 1")["ok"] is True                 # FIRESTORM_AGENT
    with pytest.raises(server.BridgeError, match="leased to 'builder'"):
        py.run_python("result = 1", agent="someone")
    assert lease.hand_over("review", agent="builder")["lease"]["holder"] == "user"
    assert lease.release_flame("user")["released"] is True


def test_malformed_and_reserved_names_are_refused_before_sending(client):
    fb, server, lease, py = client
    for bad in ("two words", "x" * 65, "user"):
        with pytest.raises(server.BridgeError, match="agent"):
            py.run_python("result = 1", agent=bad)
    with pytest.raises(server.BridgeError, match="pass agent="):
        lease.hand_over("review")
    assert all(e["action"] != "run_python" for e in fb._audit_log)  # nothing sent


def test_acquire_keeps_asking_while_waiting_and_fails_at_max_wait(client):
    fb, server, lease, py = client
    lease.acquire_flame("build", "long build")
    with fb._render_jobs_lock:
        fb._render_jobs["job1"] = {"job_id": "job1", "state": "running"}
    with pytest.raises(server.BridgeError, match="max_wait"):
        lease.acquire_flame("urgent", "fix", klass="priority", max_wait=1)
    assert fb._lease["holder"] == "build"


SCHEMA = """
import asyncio, json
from mcp_server import server
tools = asyncio.run(server.mcp.list_tools())
with_arg = [t.name for t in tools if "agent" in t.input_schema.get("properties", {})]
print(json.dumps({"tools": len(tools), "with_agent": len(with_arg),
                  "missing": sorted(t.name for t in tools if t.name not in with_arg),
                  "agent_schema": next(t.input_schema["properties"]["agent"] for t in tools if t.name == "get_batch_nodes")}))
"""


@pytest.mark.parametrize("tool_set, count", [("all", 138), ("core", 32)])
def test_every_tool_takes_agent_in_both_tool_sets(tool_set, count):
    import json
    env = dict(os.environ, FIRESTORM_TOOLS=tool_set)
    out = subprocess.run([sys.executable, "-c", SCHEMA], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r["tools"] == count and r["with_agent"] == count, r["missing"]
    assert r["agent_schema"]["description"].startswith("Your agent name, for the Flame lease")
