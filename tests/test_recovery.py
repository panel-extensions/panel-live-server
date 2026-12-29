"""Exercise display recovery against a real temporary server."""

import asyncio
import json
import socket
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import requests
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


@pytest.mark.asyncio
async def test_crash_recovers_in_same_session(tmp_path, monkeypatch):
    config = get_config()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        monkeypatch.setattr(config, "port", sock.getsockname()[1])
    monkeypatch.setattr(config, "host", "127.0.0.1")
    monkeypatch.setattr(config, "db_path", tmp_path / "crash.db")
    async with Client(server.mcp) as client:
        result = await client.call_tool("show", {"code": "1 + 1"})
        payload = json.loads(result.content[0].text)
        manager = server._manager
        assert manager.process is not None
        manager.process.kill()
        manager.process.wait(timeout=10)
        with patch.object(manager, "restart", wraps=manager.restart) as restart:
            results = await asyncio.gather(*(client.call_tool("evaluate", {"code": "6 * 7"}) for _ in range(3)))
            assert all("42" in result.content[0].text for result in results)
            restart.assert_called_once()
        assert manager.get_base_url() in payload["url"]
        saved = requests.get(f"{manager.get_base_url()}/api/snippet", params={"id": payload["id"]}, timeout=5)
        assert saved.json()["code"].strip() == "1 + 1"


@pytest.mark.asyncio
async def test_failed_recovery_stops_at_limit(tmp_path, monkeypatch):
    manager = server.PanelServerManager(tmp_path / "db", max_restarts=1)
    monkeypatch.setattr(server, "_manager", manager)
    monkeypatch.setattr(server, "_client", SimpleNamespace(is_healthy=lambda: False))
    with patch.object(manager, "start", return_value=False) as start:
        for _ in range(2):
            with pytest.raises(server.ToolError, match="PANEL_LIVE_SERVER_PORT"):
                await server._ensure_client_ready(None)
        start.assert_called_once()


@pytest.mark.asyncio
async def test_slow_render_gets_longer_probe(monkeypatch):
    manager = SimpleNamespace(process=SimpleNamespace(poll=lambda: None), restart=Mock())
    client = SimpleNamespace(is_healthy=Mock(side_effect=[False, True]))
    monkeypatch.setattr(server, "_manager", manager)
    monkeypatch.setattr(server, "_client", client)
    await server._ensure_client_ready(None)
    assert client.is_healthy.call_args.kwargs["timeout"] > 2
    manager.restart.assert_not_called()


def test_short_lived_success_does_not_reset_budget(tmp_path, monkeypatch):
    manager = server.PanelServerManager(tmp_path / "db", max_restarts=1)
    monkeypatch.setattr(manager, "_is_port_in_use", lambda: True)
    monkeypatch.setattr(manager, "_try_recover_stale_server", lambda: True)
    assert manager.restart()
    assert not manager.restart()
    manager.last_restart -= 61
    assert manager.restart()
