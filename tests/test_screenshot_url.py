"""screenshot(url=...) for apps served elsewhere, and the shorter screenshot replies."""

from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp import Client
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

import panel_live_server.server as server_module
from panel_live_server import screenshot
from panel_live_server.config import reset_config
from panel_live_server.endpoints import ScreenshotEndpoint, _url_problem
from panel_live_server.screenshot import Capture
from panel_live_server.server import _capture_report, mcp

LOCAL = ["localhost", "127.0.0.1", "::1"]


@pytest.mark.parametrize("url", ["http://localhost:5006/app", "https://127.0.0.1/x", "http://[::1]:8000/"])
def test_local_urls_are_allowed(url):
    assert _url_problem(url, LOCAL) == ""


@pytest.mark.parametrize(
    ("url", "says"),
    [
        ("https://example.com/", "not an allowed screenshot host"),
        ("file:///etc/passwd", "http(s) address"),
        ("localhost:5006/app", "http(s) address"),
    ],
)
def test_other_urls_are_refused(url, says):
    assert says in _url_problem(url, LOCAL)


def test_star_allows_any_host():
    assert _url_problem("https://example.com/", ["*"]) == ""


class TestScreenshotEndpointUrl(AsyncHTTPTestCase):
    def setUp(self) -> None:
        reset_config()
        super().setUp()

    def get_app(self) -> Application:
        return Application([(r"/api/screenshot", ScreenshotEndpoint)])

    def test_url_is_captured_as_given(self) -> None:
        seen = {}

        async def fake_capture(url, **kwargs):
            seen["url"] = url
            return Capture(images=[("", b"\x89PNG-bytes")])

        with patch("panel_live_server.screenshot.capture_pages", fake_capture):
            response = self.fetch("/api/screenshot?url=http%3A%2F%2Flocalhost%3A5006%2Fapp")

        assert response.code == 200
        assert response.body == b"\x89PNG-bytes"
        assert seen["url"] == "http://localhost:5006/app"

    def test_remote_url_is_refused_before_any_browser_starts(self) -> None:
        with patch("panel_live_server.screenshot.capture_pages") as capture:
            response = self.fetch("/api/screenshot?url=https%3A%2F%2Fexample.com%2F")

        assert response.code == 400
        assert b"not an allowed screenshot host" in response.body
        assert not capture.called

    def test_where_the_page_lands_is_checked_too(self) -> None:
        seen = {}

        async def fake_capture(url, **kwargs):
            seen.update(kwargs)
            return Capture(images=[("", b"\x89PNG-bytes")])

        with patch("panel_live_server.screenshot.capture_pages", fake_capture):
            self.fetch("/api/screenshot?url=http%3A%2F%2Flocalhost%3A5006%2Fapp")

        assert seen["url_check"]("http://localhost:5006/elsewhere") == ""
        assert "not an allowed screenshot host" in seen["url_check"]("https://example.com/")


@pytest.fixture
def fresh_session(monkeypatch):
    """A server session that has not yet sent the full draft-review advice."""
    monkeypatch.setattr(server_module, "_draft_review_given", False)
    server_module._validation_cache.clear()


@pytest.mark.asyncio
async def test_screenshot_url_goes_to_the_running_app_and_stores_nothing(fresh_session):
    image = (Capture(images=[("", b"\x89PNG")]), None, {})
    async with Client(mcp) as client:
        with (
            patch.object(server_module._client, "screenshot_url", return_value=image) as by_url,
            patch.object(server_module._client, "screenshot_code") as draft,
        ):
            result = await client.call_tool("screenshot", {"url": "http://localhost:5006/app", "width": 1400})

    assert by_url.call_args.args[0] == "http://localhost:5006/app"
    assert by_url.call_args.kwargs["width"] == 1400
    assert not draft.called
    assert result.content[0].type == "image"
    assert "no draft" in result.content[-1].text


@pytest.mark.asyncio
async def test_review_advice_is_sent_in_full_once_then_as_one_line(fresh_session):
    image = (Capture(images=[("", b"\x89PNG")]), None, {})
    async with Client(mcp) as client:
        with patch.object(server_module._client, "get_screenshot", return_value=image):
            first = await client.call_tool("screenshot", {"draft_id": "draft-1"})
            second = await client.call_tool("screenshot", {"draft_id": "draft-2"})

    assert "REVIEW THIS DRAFT" in first.content[-1].text
    later = second.content[-1].text
    assert "REVIEW THIS DRAFT" not in later
    assert "draft-2" in later and "\n" not in later


def test_controls_list_is_capped():
    report = _capture_report(Capture(images=[], controls=[f"Button {i}" for i in range(20)]))
    assert "Button 11" in report and "Button 12," not in report
    assert "+8 more" in report


class _LandsOn:
    """Just enough of a Playwright page to land on ``url`` whatever was asked for."""

    def __init__(self, url: str) -> None:
        self.url = url

    def on(self, *args) -> None:
        pass

    async def goto(self, *args, **kwargs) -> None:
        pass

    async def wait_for_selector(self, *args, **kwargs) -> None:
        pass

    async def wait_for_timeout(self, *args) -> None:
        pass


def _browser_landing_on(url: str):
    page = _LandsOn(url)
    context = MagicMock()
    context.new_page = AsyncMock(return_value=page)
    context.close = AsyncMock()
    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=context)
    return AsyncMock(return_value=browser)


async def test_redirect_off_the_allowed_hosts_is_refused():
    check = partial(_url_problem, allowed_hosts=LOCAL)
    with patch.object(screenshot._manager, "_ensure_browser", _browser_landing_on("https://example.com/landing")):
        with pytest.raises(screenshot.ActionError, match="example.com"):
            await screenshot.capture_pages("http://localhost:5006/app", settle_ms=0, url_check=check)


async def test_staying_on_an_allowed_host_is_fine():
    check = partial(_url_problem, allowed_hosts=LOCAL)
    with (
        patch.object(screenshot._manager, "_ensure_browser", _browser_landing_on("http://localhost:5006/app/next")),
        patch.object(screenshot._manager, "_shoot", AsyncMock(return_value=([b"png"], 1))),
        patch.object(screenshot._manager, "_controls", AsyncMock(return_value=[])),
    ):
        capture = await screenshot.capture_pages("http://localhost:5006/app", settle_ms=0, url_check=check)
    assert capture.png == b"png"
