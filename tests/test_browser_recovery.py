"""Browser disconnect handling during capture."""

from unittest.mock import AsyncMock, Mock

import pytest

from panel_live_server.screenshot import Capture, _BrowserManager

OPTIONS = {"width": 400, "height": 300, "full_page": False, "settle_ms": 10, "timeout_ms": 5000}


@pytest.fixture
def manager(monkeypatch):
    instance = _BrowserManager()

    async def launch():
        browser = Mock(is_connected=Mock(return_value=False), close=AsyncMock())
        instance._browser = browser
        instance._playwright = Mock(stop=AsyncMock())
        return browser

    monkeypatch.setattr(instance, "_ensure_browser", launch)
    return instance


@pytest.mark.asyncio
async def test_retry_before_action(manager, monkeypatch):
    first = await manager._ensure_browser()
    driver = manager._playwright
    first.is_connected.return_value = True
    first.new_context = AsyncMock(side_effect=RuntimeError("Connection closed while reading from the driver"))
    second = Mock(new_context=AsyncMock())
    monkeypatch.setattr(manager, "_ensure_browser", AsyncMock(side_effect=[first, second]))
    perform = AsyncMock()
    monkeypatch.setattr(manager, "_perform", perform)
    monkeypatch.setattr(manager, "_shoot", AsyncMock(return_value=([b"png"], 1)))
    monkeypatch.setattr(manager, "_controls", AsyncMock(return_value=[]))
    result = await manager.capture("same-draft", do=[{"click": "Save"}], **OPTIONS)
    assert isinstance(result, Capture)
    perform.assert_awaited_once()
    first.close.assert_awaited_once()
    driver.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_interrupted_action_is_never_replayed(manager, monkeypatch):
    browser = await manager._ensure_browser()
    browser.new_context = AsyncMock()
    monkeypatch.setattr(manager, "_ensure_browser", AsyncMock(return_value=browser))
    perform = AsyncMock(side_effect=RuntimeError("disconnect"))
    monkeypatch.setattr(manager, "_perform", perform)
    with pytest.raises(RuntimeError, match="not replayed"):
        await manager.capture("draft", do=[{"click": "Save"}], **OPTIONS)
    perform.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_limit(manager, monkeypatch):
    capture = AsyncMock(side_effect=RuntimeError("disconnect"))
    monkeypatch.setattr(manager, "_capture_once", capture)
    with pytest.raises(RuntimeError, match="one retry"):
        await manager.capture("draft", **OPTIONS)
    assert [call.args[1] for call in capture.await_args_list] == ["draft", "draft"]
    assert manager._browser is manager._playwright is None


@pytest.mark.asyncio
async def test_render_error_keeps_browser(manager, monkeypatch):
    browser = await manager._ensure_browser()
    browser.is_connected.return_value = True
    monkeypatch.setattr(manager, "_ensure_browser", AsyncMock(return_value=browser))
    monkeypatch.setattr(manager, "_capture_once", AsyncMock(side_effect=RuntimeError("render failed")))
    with pytest.raises(RuntimeError, match="render failed"):
        await manager.capture("draft", **OPTIONS)
    browser.close.assert_not_awaited()


@pytest.mark.ui
@pytest.mark.asyncio
async def test_real_chromium_disconnect(monkeypatch):
    manager = _BrowserManager()
    original = manager._shoot
    calls = 0

    async def interrupt(page, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            await manager._browser.close()
        return await original(page, **kwargs)

    monkeypatch.setattr(manager, "_shoot", interrupt)
    try:
        result = await manager.capture("data:text/html,<table><tr><td>Test</td></tr></table>", **OPTIONS)
        assert result.png.startswith(b"\x89PNG")
        assert calls == 2
    finally:
        await manager._dispose_browser()
