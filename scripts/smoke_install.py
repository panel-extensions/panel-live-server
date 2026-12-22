"""Smoke-test an installed wheel through its stdio entry point."""

import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(directory: str) -> None:
    """Use an isolated database and communicate only through the installed CLI."""
    executable = shutil.which("pls")
    assert executable and Path(executable).is_relative_to(sys.prefix), (executable, sys.prefix)
    subprocess.run([executable, "--version"], cwd=directory, check=True)
    env = dict(os.environ, PANEL_LIVE_SERVER_DB_PATH=str(Path(directory) / "smoke.db"))
    settings = StdioServerParameters(command=executable, args=["mcp"], env=env, cwd=directory)
    async with stdio_client(settings) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = {tool.name for tool in (await session.list_tools()).tools}
        assert {"evaluate", "show", "edit", "screenshot"} <= tools, tools
        result = await session.call_tool("evaluate", {"code": "6 * 7"})
        assert not result.isError and "42" in result.content[0].text, result
        result = await session.call_tool("show", {"code": "import panel as pn\npn.pane.Markdown('# Smoke test').servable()"})
        assert not result.isError, result
        payload = json.loads(result.content[0].text)
        assert payload["status"] == "success", payload
        shot = await session.call_tool("screenshot", {"snippet_id": payload["id"]})
        assert not shot.isError, shot
        assert any(item.type == "image" and base64.b64decode(item.data).startswith(b"\x89PNG") for item in shot.content), shot.content[:1]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(check(directory))
