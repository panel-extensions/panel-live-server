"""Exercise display recovery against a real temporary server."""

import json
import socket

import pytest
from fastmcp.client import Client

from panel_live_server import server
from panel_live_server.config import get_config


@pytest.mark.asyncio
async def test_fallback_updates_visualization_and_app_policy(tmp_path, monkeypatch):
    config = get_config()
    original = config.port
    monkeypatch.delenv("PANEL_LIVE_SERVER_PORT", raising=False)
    monkeypatch.setattr(config, "host", "127.0.0.1")
    monkeypatch.setattr(config, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(server, "_cleaned_up", False)
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        monkeypatch.setattr(config, "port", occupied.getsockname()[1])
        try:
            async with Client(server.mcp) as client:
                assert config.port != occupied.getsockname()[1]
                assert server._client.is_healthy()
                other = server.PanelServerManager(config.db_path, occupied.getsockname()[1], config.host, allow_fallback=True)
                assert other.start()
                assert other.process is None
                assert other.port == config.port
                assert not server._manager.allow_fallback
                result = await client.call_tool("show", {"code": "1 + 1"})
                assert f":{config.port}/" in json.loads(result.content[0].text)["url"]
                resource = await server.mcp.get_resource(server.SHOW_RESOURCE_URI)
                for key in ("frameDomains", "connectDomains"):
                    assert server._manager.get_base_url() in resource.meta["ui"]["csp"][key]
        finally:
            await server._sync_display_port(server.PanelServerManager(config.db_path, original))
