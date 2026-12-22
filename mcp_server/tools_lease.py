"""
Logik Firestorm Tools — the lease: one agent at a time changes Flame
"""

import os
import time

from mcp_server.server import mcp, _call, _agent, _agent_name, BridgeError

# How long acquire_flame waits again when Flame is too busy to answer at all
_BUSY_RETRY = 3.0


def _claim_name(agent: str):
    """Use `agent` as this server's name, unless it already has another one."""
    env = os.environ.get("FIRESTORM_AGENT", "").strip()
    if env and agent != env:
        raise BridgeError(f"This MCP server is registered as agent '{env}' (FIRESTORM_AGENT), so it "
                          f"can't acquire as '{agent}'. Use '{env}', or another registration.")
    if _agent["name"] and _agent["name"] != agent:
        raise BridgeError(f"This MCP server already acts as '{_agent['name']}'. Every agent using one MCP "
                          "server sends the same name, so the lease can't tell them apart. Call "
                          f"release_flame('{_agent['name']}') first, or give each agent its own registration "
                          "with FIRESTORM_AGENT set.")
    had = _agent["name"]
    _agent["name"] = agent
    return had


def _ask(action: str, params: dict, max_wait: float) -> dict:
    """Ask the bridge until it grants, refuses or max_wait (plus a margin) has passed.
    Each request waits up to 20 s in the bridge; a Flame too busy to answer is asked again."""
    end = time.time() + max_wait + 30
    while True:
        try:
            r = _call(action, params)
        except BridgeError as exc:
            if str(exc).startswith("Flame is busy") and time.time() < end:
                time.sleep(_BUSY_RETRY)
                continue
            raise
        if r.get("state") != "waiting" or time.time() >= end:
            return r


@mcp.tool()
def acquire_flame(agent: str, purpose: str, klass: str = "standard", ttl: int = 600,
                  wait: bool = True, max_wait: int = 300, queued_calls: str = "reject",
                  restore_context: bool = False, strict_context: bool = False) -> dict:
    """Take the lease on Flame, so other agents' changes are refused while you work.

    Without any lease Flame works for everyone as usual; take one before a run of changes
    other agents must not interleave with. Reads are never refused. This is protection
    against mistakes between cooperating agents, not security: each agent names itself and
    declares its own class honestly.
    Args:
        agent: Your name, e.g. "build-shot010". Every later call from this MCP server
            carries it. Agents sharing one MCP server share one name.
        purpose: What you need Flame for, shown to anyone refused.
        klass: "standard" (default), or "priority" for short urgent work: a priority agent
            takes Flame from a standard holder once the holder's running call and any render
            it started have ended (never mid-work). Two priority agents queue.
        ttl: Seconds the lease lasts without a call from you (default 600); each call renews it.
        wait: False to fail at once instead of waiting when Flame is held.
        max_wait: Seconds to wait for Flame (default 300). On expiry this fails, saying what
            it was waiting on.
        queued_calls: When you take Flame from a standard holder, what happens to its calls
            after the break point: "reject" (default: they fail at once, saying who took
            Flame and why) or "hold" (they wait, up to 100 s each, and the lease goes back to
            it when you release).
        restore_context: Record the batch group you work in and, when you acquire again
            after another agent held Flame, switch back to it. It never switches projects and
            never discards unsaved changes: where it can't switch safely it says so
            (context.restored false, with the reason) and you still get the lease.
        strict_context: With restore_context, give the lease up again if the group can't
            be restored.
    Returns state "granted" with the lease, and `context` with restore_context.
    """
    had = _claim_name(agent)
    params = {"agent": agent, "purpose": purpose, "klass": klass, "ttl": ttl, "wait": wait,
              "max_wait": max_wait, "queued_calls": queued_calls,
              "restore_context": restore_context, "strict_context": strict_context}
    try:
        r = _ask("acquire_flame", params, max_wait)
    except BridgeError:
        if had is None:
            _agent["name"] = None
        raise
    return r


@mcp.tool()
def release_flame(agent: str = "") -> dict:
    """Give the lease back, or stop waiting for it. Release as soon as your run of
    changes is done, so others don't wait for it to expire.

    Args:
        agent: Whose lease: default your own. "user" ends a hand_over (the person is done).
    """
    name = agent or _agent_name() or ""
    if not name:
        raise BridgeError("No agent name: give agent, or acquire_flame first.")
    r = _call("release_flame", {"agent": name})
    if (r.get("released") or r.get("withdrawn")) and _agent["name"] == name:
        _agent["name"] = None
    return r


@mcp.tool()
def hand_over(purpose: str, ttl: int = 7200, max_wait: int = 300, queued_calls: str = "reject") -> dict:
    """Hand Flame over to the person: take the lease as a priority agent (a standard holder
    is let finish its running call and render first), then it belongs to "user" and every
    agent's changes are refused, with your purpose as the reason, until
    release_flame("user") or ttl seconds (default 7200). Call acquire_flame first (or have
    FIRESTORM_AGENT set) so the bridge knows who is asking.

    Args:
        purpose: Why the person needs Flame, shown to agents refused meanwhile.
        ttl: Seconds the hand-over lasts at most (default 7200).
        max_wait: Seconds to wait for the holder's break point (default 300).
        queued_calls: "reject" (default) or "hold" for the booted agent's calls, as in
            acquire_flame.
    """
    if not _agent_name():
        raise BridgeError("hand_over needs a name for this MCP server: call acquire_flame first, or set "
                          "FIRESTORM_AGENT.")
    return _ask("hand_over", {"purpose": purpose, "ttl": ttl, "max_wait": max_wait,
                              "queued_calls": queued_calls}, max_wait)


@mcp.tool()
def get_audit_log(agent: str = "", limit: int = 100) -> dict:
    """The audit log: every lease event (acquire, release, boot, hand over, expiry, context
    restore) and every call that could change Flame, with the caller's agent name, the
    action, its key arguments (secrets and file contents left out; run_python's code as
    its length and first line) and the result. The bridge keeps the last 500, in memory.

    Args:
        agent: Only this agent's entries. Default all.
        limit: At most this many, newest last (default 100).
    """
    params = {"limit": limit}
    if agent:
        params["agent"] = agent
    return _call("get_audit_log", params)
