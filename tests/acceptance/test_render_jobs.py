"""render_frames and get_render_job, with a stand-in Flame whose render() writes one
file per frame into each Write File node's folder and then counts its version up, as
production users report Flame does."""

import hashlib
import os
import sys
import time

import pytest

from conftest import call, flame_blocked


class Attr:
    """A stand-in for PyAttribute. `ignore` imitates Flame answering a set without
    changing anything."""

    def __init__(self, value, ignore=False):
        self.value, self.ignore = value, ignore

    def get_value(self):
        return self.value

    def set_value(self, v):
        if not self.ignore:
            self.value = v
        return True


class PyWriteFileNode:
    def __init__(self, name, x, media_path="/old/renders", version=3, start=1, end=100, bypass=False):
        self.name = Attr(name)
        self.pos_x, self.pos_y = Attr(x), Attr(0)
        self.media_path = Attr(media_path)
        self.version_number = Attr(version)
        self.range_start, self.range_end = Attr(start), Attr(end)
        self.bypass = Attr(bypass)
        # Refuse a range that ends before it starts, which a careless order of sets makes
        start_set, end_set = self.range_start.set_value, self.range_end.set_value

        def set_start(v):
            if v > self.range_end.value:
                raise RuntimeError("range_start after range_end")
            start_set(v)

        def set_end(v):
            if v < self.range_start.value:
                raise RuntimeError("range_end before range_start")
            end_set(v)
        self.range_start.set_value, self.range_end.set_value = set_start, set_end

    def get_resolved_media_path(self):
        return f"{self.media_path.value}/{self.name.value}.v{self.version_number.value}"

    def state(self):
        return (self.media_path.value, self.version_number.value, self.range_start.value,
                self.range_end.value, self.bypass.value)


class PyRenderNode:
    def __init__(self, x, bypass=False):
        self.name, self.pos_x, self.pos_y = Attr("render1"), Attr(x), Attr(0)
        self.bypass = Attr(bypass)


class Batch:
    def __init__(self, nodes):
        self.nodes, self.name, self.opened = nodes, Attr("shot010"), True
        self.renders, self.files_short, self.fail = [], 0, None

    def render(self, render_option="Foreground"):
        if self.fail:
            raise RuntimeError(self.fail)
        seen = []
        for n in self.nodes:
            if isinstance(n, PyWriteFileNode) and not n.bypass.value:
                seen.append(n.state())
                last = n.range_end.value - self.files_short
                for f in range(n.range_start.value, last + 1):
                    path = os.path.join(n.media_path.value, f"{n.name.value}.{f:04d}.exr")
                    with open(path, "wb") as fh:
                        fh.write(f"frame {f}".encode() * 10)
                with open(os.path.join(n.media_path.value, f"{n.name.value}.clip"), "wb") as fh:
                    fh.write(b"<clip/>")         # Flame writes a .clip beside the frames (seen live, 2027.2)
                n.version_number.value += 1      # Flame counts the version up after a render
        self.renders.append((render_option, seen, [n.bypass.value for n in self.nodes]))
        return True


@pytest.fixture
def scene(bridge):
    fb = bridge[0]
    write = PyWriteFileNode("comp", 100)
    other = PyWriteFileNode("precomp", 200, media_path="/old/pre", bypass=True)
    render = PyRenderNode(300)
    batch = Batch([write, other, render])
    sys.modules["flame"].batch = batch
    ids = [i for i, _ in fb._render_nodes(batch)]
    yield bridge, batch, write, other, render, ids
    sys.modules["flame"].batch = None


def run(bridge, action, params):
    _, port, token = bridge
    status, body, _ = call(port, "/execute", {"action": action, "params": params}, token=token)
    return status, body


def wait_for(bridge, job_id, states=("done", "failed")):
    deadline = time.time() + 5
    while time.time() < deadline:
        status, body = run(bridge, "get_render_job", {"job_id": job_id})
        assert status == 200, body
        if body["result"]["state"] in states:
            return body["result"]
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} still {body['result']['state']}")


def test_a_range_past_the_current_end_is_set_end_first_and_put_back(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    before = write.state()                       # range 1-100
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1001-1002", "folder": str(tmp_path / "late"), "version": 4})
    assert status == 200, body
    job = wait_for(bridge, body["result"]["job_id"])
    assert job["state"] == "done" and job["restore_problems"] == []
    assert batch.renders[-1][1] == [(str(tmp_path / "late"), 4, 1001, 1002, False)]
    assert write.state() == before


def test_frames_are_one_frame_or_a_range(bridge):
    fb = bridge[0]
    assert fb._parse_frames(1001) == (1001, 1001)
    assert fb._parse_frames("1001") == (1001, 1001)
    assert fb._parse_frames(" 1001 - 1010 ") == (1001, 1010)
    for bad in ("1010-1001", "abc", "1,2,3", None, True, -3, 1.5):
        with pytest.raises(ValueError):
            fb._parse_frames(bad)


def test_a_one_frame_render_writes_into_the_new_folder_and_puts_the_node_back(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    before, other_before = write.state(), other.state()
    folder = str(tmp_path / "v007")
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1005, "folder": folder,
                                                 "version": 7, "render_option": "Foreground"})
    assert status == 200, body
    r = body["result"]
    assert r["state"] == "queued" and r["expected"] == 1 and r["frames"] == [1005, 1005]
    job = wait_for(bridge, r["job_id"])
    assert job["state"] == "done" and job["files_written"] == 1 and job["error"] is None
    # What Flame rendered: only this node, with the asked path, version and range
    option, seen, bypass_during = batch.renders[-1]
    assert option == "Foreground"
    assert seen == [(folder, 7, 1005, 1005, False)]
    assert bypass_during == [False, True, True]
    data = open(os.path.join(folder, "comp.1005.exr"), "rb").read()
    assert job["files"] == [{"file": "comp.1005.exr", "size": len(data), "md5": hashlib.md5(data).hexdigest()}]
    assert job["version_after_render"] == "8"
    assert job["restore_problems"] == []
    # Put back: the Write's path, version (not the counted-up one) and range; every Bypass
    assert write.state() == before and other.state() == other_before and render.bypass.value is False


def test_a_setting_flame_ignores_refuses_the_render_and_changes_nothing(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    write.version_number.ignore = True         # Flame says yes and keeps 3
    before, other_before = write.state(), other.state()
    folder = str(tmp_path / "v009")
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "10-20", "folder": folder, "version": 9})
    assert status == 500
    assert "did not take the Write File settings" in body["error"] and "version_number" in body["error"]
    assert write.state() == before and other.state() == other_before
    assert not os.path.exists(folder)
    assert batch.renders == []
    jobs = run(bridge, "get_render_job", {})[1]["result"]["jobs"]
    assert all(j["folder"] != folder for j in jobs)


@pytest.mark.parametrize("change, message", [
    ({"folder": "relative/path"}, "absolute path"),
    ({"folder": "EXISTS"}, "must be a new folder"),
    ({"folder": "/no/such/parent/v001"}, "doesn't exist"),
    ({"frames": "20-10"}, "ends (10) before it starts (20)"),
    ({"version": True}, "version must be a whole number"),
    ({"version": -1}, "version must be a whole number"),
    ({"node": "RENDER"}, "is a Render node"),
    ({"node": "9:Write File:0:0"}, "has changed since its nodes were listed"),
    ({"render_option": "Later"}, "render_option must be one of"),
])
def test_bad_requests_are_refused_before_anything_changes(scene, tmp_path, change, message):
    bridge, batch, write, other, render, ids = scene
    before = write.state()
    params = {"node": ids[0], "frames": "1-2", "folder": str(tmp_path / "new"), "version": 1}
    params.update(change)
    if params["folder"] == "EXISTS":
        params["folder"] = str(tmp_path)
    if params["node"] == "RENDER":
        params["node"] = ids[2]
    status, body = run(bridge, "render_frames", params)
    assert status == 500 and message in body["error"], body
    assert write.state() == before and batch.renders == []
    assert not os.path.exists(tmp_path / "new")


def test_a_failed_render_is_reported_and_the_node_is_put_back(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    batch.fail = "Out of framestore space"
    before = write.state()
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1-3", "folder": str(tmp_path / "f"), "version": 2})
    assert status == 200
    job = wait_for(bridge, body["result"]["job_id"])
    assert job["state"] == "failed" and job["error"] == "Out of framestore space"
    assert write.state() == before and other.bypass.value is True


def test_missing_files_warn_after_a_foreground_render_and_a_background_one_waits(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    batch.files_short = 1
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1-3", "folder": str(tmp_path / "fg"), "version": 2})
    job = wait_for(bridge, body["result"]["job_id"])
    assert job["state"] == "done" and "2 files for 3 frames" in job["warning"]
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1-3", "folder": str(tmp_path / "bg"),
                                                 "version": 2, "render_option": "Background Reactor"})
    job_id = body["result"]["job_id"]
    job = wait_for(bridge, job_id, states=("running",))
    deadline = time.time() + 5
    while job["finished"] is None and time.time() < deadline:     # render() has returned
        job = wait_for(bridge, job_id, states=("running",))
    assert job["state"] == "running" and job["files_written"] == 2 and "files" not in job
    assert job["seconds_since_last_file"] >= 0
    with open(tmp_path / "bg" / "comp.0003.exr", "wb") as f:      # the reactor writes the last one
        f.write(b"late")
    assert wait_for(bridge, job_id)["state"] == "done"


def test_md5_of_a_large_job_comes_over_several_calls(scene, tmp_path, monkeypatch):
    bridge, batch, write, other, render, ids = scene
    fb = bridge[0]
    monkeypatch.setattr(fb, "_MD5_BUDGET", 150)     # each file is 70 to 80 bytes
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1-5", "folder": str(tmp_path / "m"), "version": 1})
    job = wait_for(bridge, body["result"]["job_id"])
    assert job["md5_pending"] == 3 and [f["md5"] is None for f in job["files"]] == [False, False, True, True, True]
    job = wait_for(bridge, job["job_id"])
    assert job["md5_pending"] == 1
    job = wait_for(bridge, job["job_id"])
    assert "md5_pending" not in job and all(f["md5"] for f in job["files"])


def test_render_frames_is_refused_and_get_render_job_works_while_read_only(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    fb, port, token = bridge
    assert "get_render_job" in fb._READ_ACTIONS and "render_frames" not in fb._READ_ACTIONS
    call(port, "/read_only", {"enabled": True}, token=token)
    try:
        status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1, "folder": str(tmp_path / "ro"), "version": 1})
        assert status == 403 and "read-only" in body["error"]
        assert not os.path.exists(tmp_path / "ro")
        assert run(bridge, "get_render_job", {})[0] == 200
    finally:
        call(port, "/read_only", {"enabled": False}, token=token)


def test_get_render_job_answers_while_flame_main_thread_is_busy(scene):
    bridge = scene[0]
    with flame_blocked():
        t0 = time.time()
        status, body = run(bridge, "get_render_job", {})
        assert status == 200 and "jobs" in body["result"]
        assert time.time() - t0 < 2
    status, body = run(bridge, "get_render_job", {"job_id": "nope"})
    assert status == 500 and "No render job nope" in body["error"]


def test_job_history_keeps_the_last_jobs(scene, tmp_path, monkeypatch):
    bridge, batch, write, other, render, ids = scene
    fb = bridge[0]
    monkeypatch.setattr(fb, "_RENDER_JOBS_MAX", 2)
    made = []
    for k in range(3):
        status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1, "folder": str(tmp_path / f"h{k}"), "version": 1})
        made.append(body["result"]["job_id"])
        wait_for(bridge, made[-1])
    listed = [j["job_id"] for j in run(bridge, "get_render_job", {})[1]["result"]["jobs"]]
    assert made[2] in listed and made[1] in listed and made[0] not in listed
    assert len(listed) <= 2


def test_a_file_bigger_than_the_md5_budget_is_not_hashed(scene, tmp_path, monkeypatch):
    bridge, batch, write, other, render, ids = scene
    monkeypatch.setattr(bridge[0], "_MD5_BUDGET", 10)
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1-2", "folder": str(tmp_path / "b"), "version": 1})
    job = wait_for(bridge, body["result"]["job_id"])
    assert job["md5_skipped"] == 2 and "md5_pending" not in job
    assert [f["md5"] for f in job["files"]] == [None, None]


def test_a_second_job_waits_until_the_first_has_put_its_node_back(scene, tmp_path, monkeypatch):
    bridge, batch, write, other, render, ids = scene
    flame = sys.modules["flame"]
    held, schedule = [], flame.schedule_idle_event

    def hold_renders(fn):            # the queue drain runs; the scheduled render waits
        held.append(fn) if fn.__name__ == "run" else schedule(fn)
    monkeypatch.setattr(flame, "schedule_idle_event", hold_renders)
    before = write.state()
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1, "folder": str(tmp_path / "j1"), "version": 1})
    assert status == 200 and len(held) == 1
    first = body["result"]["job_id"]
    status, body = run(bridge, "render_frames", {"node": ids[1], "frames": 1, "folder": str(tmp_path / "j2"), "version": 1})
    assert status == 500 and f"Render job {first} has not ended yet" in body["error"]
    assert not os.path.exists(tmp_path / "j2")
    held.pop()()
    assert wait_for(bridge, first)["state"] == "done"
    assert write.state() == before


def test_render_batch_nodes_and_render_frames_wait_for_each_other(scene, tmp_path, monkeypatch):
    bridge, batch, write, other, render, ids = scene
    flame = sys.modules["flame"]
    held, schedule = [], flame.schedule_idle_event

    def hold_renders(fn):
        held.append(fn) if fn.__name__ == "run" else schedule(fn)
    monkeypatch.setattr(flame, "schedule_idle_event", hold_renders)
    bypass_before = [n.bypass.value for n in batch.nodes]
    status, body = run(bridge, "render_batch_nodes", {"nodes": [ids[2]]})
    assert status == 200 and len(held) == 1
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1, "folder": str(tmp_path / "w"), "version": 1})
    assert status == 500 and "render_batch_nodes render has not ended" in body["error"]
    status, body = run(bridge, "render_batch_nodes", {"nodes": [ids[0]]})
    assert status == 500 and "has not ended" in body["error"]
    assert not os.path.exists(tmp_path / "w")
    held.pop()()
    assert [n.bypass.value for n in batch.nodes] == bypass_before
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1, "folder": str(tmp_path / "w"), "version": 1})
    assert status == 200 and len(held) == 1
    status, body = run(bridge, "render_batch_nodes", {"nodes": [ids[2]]})
    assert status == 500 and "Render job" in body["error"] and "has not ended" in body["error"]
    held.pop()()


def test_a_refused_render_batch_nodes_does_not_block_the_next_render(scene, tmp_path):
    bridge, batch, write, other, render, ids = scene
    render.bypass.ignore = True               # Flame says yes and leaves it
    status, body = run(bridge, "render_batch_nodes", {"nodes": [ids[0]]})
    assert status == 500 and "did not take the Bypass" in body["error"]
    render.bypass.ignore = False
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": 1, "folder": str(tmp_path / "n"), "version": 1})
    assert status == 200, body
    wait_for(bridge, body["result"]["job_id"])


def test_a_job_leaves_running_even_when_putting_the_node_back_raises(scene, tmp_path, monkeypatch):
    bridge, batch, write, other, render, ids = scene

    def boom(*a):
        raise RuntimeError("node is gone")
    monkeypatch.setattr(bridge[0], "_restore_render_state", boom)
    status, body = run(bridge, "render_frames", {"node": ids[0], "frames": "1", "folder": str(tmp_path / "f"), "version": 2})
    assert status == 200, body
    job = wait_for(bridge, body["result"]["job_id"])
    assert job["state"] in ("done", "failed") and "node is gone" in " ".join(job["restore_problems"])
    assert bridge[0]._render_in_progress() is None      # later renders are not locked out


def test_a_render_that_cannot_be_scheduled_puts_every_bypass_back(scene, monkeypatch):
    bridge, batch, write, other, render, ids = scene
    before = (write.bypass.value, other.bypass.value, render.bypass.value)

    flame = sys.modules["flame"]
    real = flame.schedule_idle_event

    def refuse(fn):
        if fn.__name__ == "run":            # the render's own function; the drain still reschedules
            raise RuntimeError("Flame is shutting down")
        real(fn)
    monkeypatch.setattr(flame, "schedule_idle_event", refuse)
    status, body = run(bridge, "render_batch_nodes", {"nodes": [ids[0]]})
    assert status == 500 and "shutting down" in body["error"]
    assert (write.bypass.value, other.bypass.value, render.bypass.value) == before
    assert bridge[0]._render_in_progress() is None
