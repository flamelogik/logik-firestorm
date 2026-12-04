"""
Logik Firestorm Tools — Assistant skills shared through the site
"""

from mcp_server.server import mcp, _call


@mcp.tool()
def get_skills() -> dict:
    """List the user's Claude Code skills (~/.claude/skills on the Flame workstation),
    the site's shared skills and the skills that come with their Anthropic account.

    Each skill has folder, name, description and source: 'personal' (the user's own),
    'shared' (from the site's shared skills folder; linked says whether it is linked
    into ~/.claude/skills) or 'account'. A personal skill with conflict set has the same
    name as a shared one, which therefore isn't linked. flame says whether the skill's
    SKILL.md is about Flame (mentions Flame, Firestorm, Logik, Wiretap or Autodesk, or
    uses the Firestorm tools); the dashboard shows only those and the shared skills.
    """
    return _call("get_skills")


@mcp.tool()
def share_skill(name: str) -> dict:
    """Share one of the user's own skills with everyone at the site: move it into the
    shared skills folder (firestorm_config.json "skills_folder") and leave a link in
    its place. Every other user gets it the next time their bridge syncs (Flame start
    or the dashboard's Skills Refresh). The original is kept in
    ~/.config/logik_firestorm/skills_backup. Ask the user before sharing.

    Args:
        name: The skill's folder name in ~/.claude/skills.
    """
    return _call("share_skill", {"name": name})


@mcp.tool()
def sync_skills() -> dict:
    """Link every skill in the site's shared skills folder into the user's
    ~/.claude/skills, and remove links to shared skills that have been deleted.
    Returns the folders linked, removed, and left alone because the user has their
    own skill of that name (conflicts)."""
    return _call("sync_skills")
