"""Skills: listing, sharing a user's skill and linking shared skills, all in temporary folders."""

import os

from conftest import call


def make_skill(folder, name, description):
    os.makedirs(folder)
    with open(os.path.join(folder, "SKILL.md"), "w") as f:
        f.write(f"---\nname: {name}\ndescription: >\n  {description}\n---\nBody.\n")


def test_share_and_sync_skills(bridge, tmp_path):
    fb, port, token = bridge
    shared = tmp_path / "shared"
    saved = fb._site_config
    fb._site_config = lambda: {"read_only_default": False, "skills_folder": str(shared)}
    try:
        make_skill(os.path.join(fb.SKILLS_DIR, "my-tool"), "my-tool", "Does a thing.")
        status, body, _ = call(port, "/execute", {"action": "get_skills"}, token=token)
        assert status == 200
        mine = [s for s in body["result"]["skills"] if s["folder"] == "my-tool"]
        assert mine and mine[0]["source"] == "personal" and mine[0]["description"] == "Does a thing."
        assert mine[0]["flame"] is False
        make_skill(os.path.join(fb.SKILLS_DIR, "conform-check"), "conform-check", "Checks a Flame conform.")
        status, body, _ = call(port, "/execute", {"action": "get_skills"}, token=token)
        assert [s["flame"] for s in body["result"]["skills"] if s["folder"] == "conform-check"] == [True]

        status, body, _ = call(port, "/execute", {"action": "share_skill", "params": {"name": "my-tool"}}, token=token)
        assert status == 200
        assert os.path.isfile(shared / "my-tool" / "SKILL.md")
        assert os.path.realpath(os.path.join(fb.SKILLS_DIR, "my-tool")) == os.path.realpath(shared / "my-tool")
        assert os.path.isdir(body["result"]["backup"])

        # Another user's shared skill gets linked; a deleted one loses its link
        make_skill(str(shared / "their-tool"), "their-tool", "Theirs.")
        status, body, _ = call(port, "/execute", {"action": "sync_skills"}, token=token)
        assert body["result"]["linked"] == ["their-tool"]
        os.remove(shared / "their-tool" / "SKILL.md")
        os.rmdir(shared / "their-tool")
        status, body, _ = call(port, "/execute", {"action": "sync_skills"}, token=token)
        assert body["result"]["removed"] == ["their-tool"]

        status, body, _ = call(port, "/execute", {"action": "share_skill", "params": {"name": "../etc"}}, token=token)
        assert status == 500 and "Not a skill folder name" in body["error"]
    finally:
        fb._site_config = saved


def test_skills_reads_work_in_read_only_but_sharing_does_not(bridge):
    fb, port, token = bridge
    call(port, "/read_only", {"enabled": True}, token=token)
    try:
        assert call(port, "/execute", {"action": "get_skills"}, token=token)[0] == 200
        assert call(port, "/execute", {"action": "share_skill", "params": {"name": "x"}}, token=token)[0] == 403
        assert call(port, "/execute", {"action": "sync_skills"}, token=token)[0] == 403
    finally:
        call(port, "/read_only", {"enabled": False}, token=token)
