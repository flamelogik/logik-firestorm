"""The MCP server registers its tools: all of them, or the core set."""

import os
import subprocess
import sys

from conftest import REPO

COUNT = """
import asyncio
from mcp_server import server
print(len(asyncio.run(server.mcp.list_tools())))
"""


def tool_count(tools):
    env = dict(os.environ, FIRESTORM_TOOLS=tools)
    out = subprocess.run([sys.executable, "-c", COUNT], cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return int(out.stdout.strip().splitlines()[-1])


def test_all_tools():
    assert tool_count("all") == 124


def test_core_tools():
    assert tool_count("core") == 32
