"""Browser disconnect handling during capture."""

from unittest.mock import AsyncMock, Mock

import pytest

from panel_live_server.screenshot import Capture, _BrowserManager

OPTIONS = {"width": 400, "height": 300, "full_page": False, "settle_ms": 10, "timeout_ms": 5000}


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "disconnect", "action", "render"])
async def test_interrupted_capture(monkeypatch, outcome):
    manager = _BrowserManager()
    browsers = []
    drivers = []

    async def launch():
        browser = Mock(is_connected=Mock(return_value=outcome == "render"), close=AsyncMock())
        manager._browser = browser
        manager._playwright = Mock(stop=AsyncMock())
        browsers.append(browser)
        drivers.append(manager._playwright)
        return browser

    monkeypatch.setattr(manager, "_ensure_browser", launch)
    failure = RuntimeError("page error")
    capture = AsyncMock(side_effect=[failure, Capture() if outcome == "success" else failure])
    monkeypatch.setattr(manager, "_capture_once", capture)
    if outcome == "success":
        assert isinstance(await manager.capture("same-draft", **OPTIONS), Capture)
        assert [call.args[1] for call in capture.await_args_list] == ["same-draft"] * 2
    else:
        match = {"disconnect": "one retry", "action": "not replayed", "render": "page error"}[outcome]
        with pytest.raises(RuntimeError, match=match):
            await manager.capture("same-draft", do=[{"click": "Save"}] if outcome == "action" else None, **OPTIONS)
    assert len(browsers) == (2 if outcome in ("success", "disconnect") else 1)
    for browser, driver in zip(browsers, drivers, strict=True):
        expected = int(browser is not manager._browser)
        assert browser.close.await_count == driver.stop.await_count == expected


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
