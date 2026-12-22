"""Read-only diagnostics for local MCP startup."""

import json
import os
import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import requests

from panel_live_server import __version__
from panel_live_server.config import default_panel_port
from panel_live_server.install import SERVER_NAME, InstallError, resolve_pls_command, vscode_config_path
from panel_live_server.manager import compatible_health, port_in_use
from panel_live_server.screenshot import is_browser_installed


def _check_mcp() -> str:
    try:
        installed = version("fastmcp")
    except PackageNotFoundError:
        return 'FAIL FastMCP missing. Install with python -m pip install "fastmcp>=3,<4".'
    try:
        probe = subprocess.run(
            [sys.executable, "-c", "from panel_live_server.server import mcp"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"FAIL MCP import probe failed ({exc}). Run pls mcp to inspect startup."
    if probe.returncode:
        detail = (probe.stderr.strip() or "import failed").splitlines()[-1]
        return f'FAIL FastMCP {installed}: {detail}. Check python -m pip check and use python -m pip install "fastmcp>=3,<4" for affected versions.'
    return f"OK FastMCP {installed}, MCP server imports successfully"


def _check_display() -> str:
    host = os.getenv("PANEL_LIVE_SERVER_HOST", "localhost")
    try:
        port = default_panel_port()
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        return "FAIL Set PANEL_LIVE_SERVER_PORT to a number between 1 and 65535."
    url = f"http://{host}:{port}"
    try:
        response = requests.get(f"{url}/api/health", timeout=2, allow_redirects=False)
        if compatible_health(response):
            return f"OK Display server {url} matches this environment"
    except requests.ConnectionError:
        if not port_in_use(host, port):
            return f"INFO No display server at {url}. Run pls mcp to start one."
    except requests.RequestException:
        pass
    return f"FAIL {url} is unresponsive or incompatible. Check PANEL_LIVE_SERVER_HOST and set PANEL_LIVE_SERVER_PORT to a free port."


def _check_command() -> list[str]:
    try:
        command = Path(resolve_pls_command())
    except InstallError:
        return ["FAIL Cannot locate pls. Activate the installation environment or run uv tool update-shell."]
    lines = [f"INFO Executable {command}"]
    found = shutil.which("pls")
    if not found or Path(found).resolve() != command.resolve():
        lines.append(f"WARN PATH selects {found or 'no pls'}. Use {command} in your MCP client.")
    path = vscode_config_path()
    if path.is_file():
        try:
            entry = json.loads(path.read_text(encoding="utf-8-sig")).get("servers", {}).get(SERVER_NAME)
            if entry and entry.get("command") and Path(entry["command"]).name.lower() in ("pls", "pls.exe"):
                if Path(entry["command"]) != command:
                    lines.append(f"WARN {path} selects another executable. Run pls install vscode from this environment.")
        except (OSError, ValueError, AttributeError, TypeError):
            lines.append(f"WARN Could not read {path} as JSON. Check its servers entry in VS Code.")
    return lines


def diagnose() -> list[str]:
    """Report local startup checks without importing FastMCP in the CLI process."""
    return [
        f"Panel Live Server {__version__} | Python {sys.version.split()[0]} | {sys.executable}",
        f"Environment {sys.prefix}",
        *_check_command(),
        _check_mcp(),
        "OK Chromium installed" if is_browser_installed() else "WARN Chromium unavailable. Run pls install-browser for screenshots.",
        _check_display(),
    ]
