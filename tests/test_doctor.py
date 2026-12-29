"""Read-only startup diagnostics."""

import json
import sys
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from panel_live_server import doctor
from panel_live_server.cli import app


@pytest.fixture
def healthy(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(doctor, "version", lambda name: "3.1")
    monkeypatch.setattr(doctor, "is_browser_installed", lambda: True)
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    health = SimpleNamespace(status_code=200, json=lambda: {"prefix": sys.prefix, "status": "healthy"})
    monkeypatch.setattr(doctor.requests, "get", lambda *a, **kw: health)
    monkeypatch.setenv("PANEL_LIVE_SERVER_PORT", "5555")


def test_healthy(healthy):
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "OK FastMCP" in result.output
    assert "OK Chromium" in result.output
    assert "5555" in result.output


def test_missing_fastmcp(healthy, monkeypatch):
    def missing(name):
        raise doctor.PackageNotFoundError(name)

    monkeypatch.setattr(doctor, "version", missing)
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "FastMCP missing" in result.output
    assert "OK Display" in result.output


def test_multiple_problems(healthy, monkeypatch):
    failure = SimpleNamespace(returncode=1, stderr="No module named fastmcp.server.apps")
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **kw: failure)
    monkeypatch.setattr(doctor, "is_browser_installed", lambda: False)

    def timeout(*a, **kw):
        raise doctor.requests.Timeout

    monkeypatch.setattr(doctor.requests, "get", timeout)
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 1
    for hint in ("fastmcp.server.apps", "pls install-browser", "PANEL_LIVE_SERVER_PORT"):
        assert hint in result.output


@pytest.mark.parametrize("name", ["pls", "pls.exe"])
def test_wrong_path_is_reported_without_editing(healthy, tmp_path, name, monkeypatch):
    monkeypatch.setattr(doctor, "resolve_pls_command", lambda: str(tmp_path / name))
    path = doctor.vscode_config_path()
    path.parent.mkdir()
    contents = json.dumps({"servers": {doctor.SERVER_NAME: {"command": str(tmp_path / "old" / name)}}})
    path.write_text(contents)
    assert "pls install vscode" in CliRunner().invoke(app, ["doctor"]).output
    assert path.read_text() == contents


def test_idle_port_is_not_a_failure(healthy, monkeypatch):
    def refused(*a, **kw):
        raise doctor.requests.ConnectionError

    monkeypatch.setattr(doctor.requests, "get", refused)
    monkeypatch.setattr(doctor, "port_in_use", lambda host, port: False)
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "INFO No display server" in result.output


@pytest.mark.parametrize("explicit", [False, True])
def test_busy_port_severity(healthy, monkeypatch, explicit):
    if not explicit:
        monkeypatch.delenv("PANEL_LIVE_SERVER_PORT")
    monkeypatch.setattr(doctor.requests, "get", lambda *a, **kw: SimpleNamespace(status_code=503))
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == int(explicit)
    assert ("FAIL http" if explicit else "WARN Default port") in result.output
    assert "VS Code in this directory" in result.output
