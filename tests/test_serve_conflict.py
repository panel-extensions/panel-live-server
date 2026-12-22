"""Check standalone server collision handling."""

import errno
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from panel_live_server import app, cli, config


@pytest.mark.parametrize("explicit,compatible", [(True, True), (True, False), (False, False)])
def test_serve_collision(monkeypatch, explicit, compatible):
    monkeypatch.setenv("PANEL_LIVE_SERVER_PORT", "")
    monkeypatch.setenv("PANEL_LIVE_SERVER_HOST", "localhost")
    monkeypatch.setattr(config, "_config", None)
    monkeypatch.setattr(cli, "default_panel_port", lambda: 5077)
    main = Mock(side_effect=[OSError(errno.EADDRINUSE, "busy"), None])
    monkeypatch.setattr(app, "main", main)
    payload = {"status": "healthy", "prefix": sys.prefix} if compatible else {"service": "unrelated"}
    monkeypatch.setattr(cli.requests, "get", lambda *a, **kw: SimpleNamespace(status_code=200, json=lambda: payload))
    result = CliRunner().invoke(cli.app, ["serve", "--port", "5077"] if explicit else ["serve"])
    assert result.exit_code == int(explicit and not compatible), result.output
    if explicit:
        assert main.call_count == 1
    else:
        assert main.call_count == 2
        assert main.call_args.kwargs["port"] == config.get_config().port != 5077
