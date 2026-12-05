"""A busy Flame, seen from the bridge: an action whose caller gave up never runs
later, and /status says what the main thread is doing. Through both listeners."""

import threading
import time

import pytest

from conftest import call, flame_blocked, https_call


@pytest.fixture(params=["local", "remote"])
def send(request, bridge, remote):
    """send(path, body=None, token=True) -> (status, body) through one listener."""
    if request.param == "local":
        _, port, token = bridge
        return lambda path, body=None: call(port, path, body, token=token)[:2]
    _, rport, rtoken, cert = remote
    return lambda path, body=None: https_call(rport, cert, path, body, token=rtoken)[:2]


def wait_for(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_action_whose_caller_timed_out_never_runs(bridge, send, tmp_path, monkeypatch):
    fb = bridge[0]
    monkeypatch.setattr(fb, "_DISPATCH_TIMEOUT", 0.3)
    marker = tmp_path / "ran"
    code = f"open({str(marker)!r}, 'w').close()"
    with flame_blocked():
        status, body = send("/execute", {"action": "run_python", "params": {"code": code}})
        assert status == 500 and "was not run" in body["error"]
    # Flame is free again: the drain reaches the item and skips it
    assert wait_for(lambda: any(e["action"] == "run_python" and e.get("error") == "expired, not run"
                                for e in send("/log")[1]["log"]))
    assert not marker.exists()
    assert send("/execute", {"action": "get_version"})[0] == 200


def test_item_past_its_deadline_is_skipped_even_if_its_waiter_never_woke(bridge, tmp_path):
    # While Flame holds Python, the waiting thread can't mark its item either. The
    # deadline carried by the item covers that.
    fb = bridge[0]
    marker = tmp_path / "ran"
    item = {"action": "run_python", "params": {"code": f"open({str(marker)!r}, 'w').close()"},
            "event": threading.Event(), "log": True, "client": None,
            "state": "queued", "deadline": time.time() - 1}
    with flame_blocked():
        with fb._work_lock:
            fb._work_queue.append(item)
    assert item["event"].wait(3)
    assert item["state"] == "expired" and not marker.exists()


def test_status_reports_the_running_action_and_the_queue(send):
    results = []
    slow = threading.Thread(target=lambda: results.append(send(
        "/execute", {"action": "run_python", "params": {"code": "import time; time.sleep(0.8)"}})))
    slow.start()
    seen = {}

    def running():
        status = send("/status")[1]
        if status["running"] and status["running"]["action"] == "run_python":
            seen.update(status)
            return True
        return False

    assert wait_for(running)
    queued = threading.Thread(target=lambda: results.append(send("/execute", {"action": "get_version"})))
    queued.start()
    assert wait_for(lambda: send("/status")[1]["queued"] == 1)
    assert seen["running"]["seconds"] >= 0
    slow.join(5)
    queued.join(5)
    assert [r[0] for r in results] == [200, 200]
    status = send("/status")[1]
    assert status["running"] is None and status["queued"] == 0
