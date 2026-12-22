"""The MCP server's side of the lease: the agent name it sends with every call, one name
per server process, and acquire_flame asking again while the bridge says "waiting"."""

import pytest


@pytest.fixture
def client(bridge, monkeypatch):
    fb, port, token = bridge
    from mcp_server import server, tools_lease
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("FIRESTORM_TOKEN", token)
    for name in ("FIRESTORM_REMOTE_DIR", "FIRESTORM_AGENT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(server, "_bridge_cache", {"url": None, "expires": 0})
    monkeypatch.setattr(fb, "_ACQUIRE_POLL", 0.3)
    server._agent["name"] = None
    fb._lease = None
    fb._waiters.clear()
    fb._booted.clear()
    yield fb, server, tools_lease
    server._agent["name"] = None
    fb._lease = None
    fb._waiters.clear()
    with fb._render_jobs_lock:
        fb._render_jobs.clear()


def test_the_name_from_acquire_goes_with_every_call(client):
    fb, server, lease = client
    r = lease.acquire_flame("build", "long build")
    assert r["state"] == "granted" and fb._lease["holder"] == "build"
    assert server._call("run_python", {"code": "result = 2"})["ok"] is True     # let through as the holder
    assert server.flame_status()["agent"] == "build"
    assert server.flame_status()["lease"]["holder"] == "build"
    assert lease.release_flame()["released"] is True
    assert server._agent["name"] is None and fb._lease is None


def test_one_server_process_has_one_name(client):
    fb, server, lease = client
    lease.acquire_flame("build", "long build")
    with pytest.raises(server.BridgeError, match="already acts as 'build'"):
        lease.acquire_flame("other", "something else")
    assert fb._lease["holder"] == "build"


def test_firestorm_agent_names_the_server_and_a_different_name_is_refused(client, monkeypatch):
    fb, server, lease = client
    monkeypatch.setenv("FIRESTORM_AGENT", "builder")
    with pytest.raises(server.BridgeError, match="registered as agent 'builder'"):
        lease.acquire_flame("other", "x")
    fb._lease = None
    lease.acquire_flame("builder", "x")
    assert fb._lease["holder"] == "builder"
    r = lease.hand_over("review")
    assert r["lease"]["holder"] == "user"


def test_acquire_keeps_asking_while_waiting_and_a_refusal_drops_the_name(client):
    fb, server, lease = client
    fb._lease = None
    lease.acquire_flame("build", "long build")
    server._agent["name"] = None          # stand in for a second server process
    with fb._render_jobs_lock:
        fb._render_jobs["job1"] = {"job_id": "job1", "state": "running"}
    with pytest.raises(server.BridgeError, match="max_wait"):
        lease.acquire_flame("urgent", "fix", klass="priority", max_wait=1)
    assert server._agent["name"] is None and fb._lease["holder"] == "build"
