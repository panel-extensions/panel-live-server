"""Tests for Panel server subprocess management."""

import os
import socket
import sys
from types import SimpleNamespace

import pytest

import panel_live_server.manager as manager_module
from panel_live_server.manager import PanelServerManager


def test_build_subprocess_env_prepends_environment_paths(monkeypatch, tmp_path):
    """Subprocess env should include environment DLL paths before PATH."""
    env_root = tmp_path / "env"
    scripts_dir = env_root / "Scripts"
    library_bin_dir = env_root / "Library" / "bin"
    dlls_dir = env_root / "DLLs"
    for path in (scripts_dir, library_bin_dir, dlls_dir):
        path.mkdir(parents=True)

    python_exe = env_root / "python.exe"
    python_exe.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "executable", str(python_exe))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("PATH", "existing-path")

    db_path = tmp_path / "snippets.db"
    manager = PanelServerManager(db_path=db_path, port=5090, host="127.0.0.1")

    env = manager._build_subprocess_env()

    assert env["PANEL_LIVE_SERVER_DB_PATH"] == str(db_path)
    assert env["PANEL_LIVE_SERVER_PORT"] == "5090"
    assert env["PANEL_LIVE_SERVER_HOST"] == "127.0.0.1"

    path_entries = env["PATH"].split(os.pathsep)
    assert path_entries[:4] == [
        str(env_root),
        str(scripts_dir),
        str(library_bin_dir),
        str(dlls_dir),
    ]
    assert path_entries[-1] == "existing-path"


# ---------------------------------------------------------------------------
# PanelServerManager._try_recover_stale_server
# ---------------------------------------------------------------------------


def _health_response(prefix):
    """Build a fake healthy /api/health response carrying an interpreter prefix."""
    return SimpleNamespace(status_code=200, json=lambda: {"status": "healthy", "prefix": prefix})


def test_try_recover_adopts_healthy_unowned_server(monkeypatch, tmp_path):
    """A healthy same-environment server we don't own is adopted, not killed.

    Multiple MCP instances (e.g. the desktop UI client and the Cowork agent client)
    share one Panel server: only one can bind the port, so every other instance must
    adopt the running server instead of killing it and racing for the port.
    """
    manager = PanelServerManager(db_path=tmp_path / "snippets.db", port=5090, host="127.0.0.1")
    assert manager.process is None  # we did not start this server

    monkeypatch.setattr(manager_module.requests, "get", lambda *a, **kw: _health_response(sys.prefix))

    killed = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))

    assert manager._try_recover_stale_server() is True
    assert killed == []  # adopted, not killed


def test_try_recover_refuses_different_environment_server(monkeypatch, tmp_path):
    """A healthy server from a *different* interpreter must not be adopted.

    Adopting it would execute snippets against that environment's installed
    packages instead of the ones alongside this ``pls`` (issue #41).
    """
    manager = PanelServerManager(db_path=tmp_path / "snippets.db", port=5090, host="127.0.0.1")
    assert manager.process is None

    monkeypatch.setattr(manager_module.requests, "get", lambda *a, **kw: _health_response("/some/other/env"))

    killed = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))

    assert manager._try_recover_stale_server() is False
    assert killed == []  # not our env, but not force-killed either


@pytest.mark.parametrize("automatic", [True, False])
def test_unrelated_listener_is_preserved(tmp_path, monkeypatch, automatic):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        manager = PanelServerManager(tmp_path / "db", port, "127.0.0.1", allow_fallback=automatic)
        monkeypatch.setattr(manager_module.requests, "get", lambda *a, **kw: _health_response(None))
        monkeypatch.setattr(manager_module.subprocess, "Popen", lambda *a, **kw: object())
        monkeypatch.setattr(manager, "_wait_for_health", lambda: True)
        assert manager.start() is automatic
        assert (manager.port != port) is automatic
        assert manager._build_subprocess_env()["PANEL_LIVE_SERVER_PORT"] == str(manager.port)
        with socket.create_connection(listener.getsockname(), timeout=1):
            pass


def test_stale_owned_child_is_stopped(monkeypatch, tmp_path):
    manager = PanelServerManager(tmp_path / "db")
    stopped = []
    manager.process = SimpleNamespace(poll=lambda: None, terminate=lambda: stopped.append(True), wait=lambda **kw: None)
    monkeypatch.setattr(manager, "is_healthy", lambda: False)
    monkeypatch.setattr(manager, "_is_port_in_use", lambda: False)
    monkeypatch.setattr(manager_module.subprocess, "Popen", lambda *a, **kw: object())
    monkeypatch.setattr(manager, "_wait_for_health", lambda: True)
    assert manager.start()
    assert stopped == [True]


def test_wildcard_listener_blocks_loopback():
    with socket.socket() as listener:
        listener.bind(("0.0.0.0", 0))
        listener.listen()
        assert manager_module.port_in_use("127.0.0.1", listener.getsockname()[1])
