# Troubleshoot Panel Live Server

Use this guide when Panel Live Server fails to install, an MCP client cannot connect, or a
visualization or screenshot does not display correctly. Commands apply to Windows, macOS, and
Linux unless an operating system is specified.

## Installation and PATH

Panel Live Server requires Python 3.12 or later. Verify your installation from the environment
where you installed it.

```bash
pls --version
pls list packages fastmcp
```

If you installed with pixi, prefix these commands with `pixi run` from your project.
If you installed with pip, activate the virtual environment first. With uv, you can select the
Python version when installing with `uv tool install --python 3.12 "panel-live-server[pydata]"`.

### The `pls` command is not found

Find the executable using the command for your operating system.

**macOS / Linux:**

```bash
command -v pls
```

**Windows (PowerShell or Command Prompt):**

```powershell
where.exe pls
```

If no path is returned:

- **uv:** Run `uv tool list` to confirm the tool is installed and `uv tool dir --bin` to find
  its executable directory. Run `uv tool update-shell`, then reopen your terminal and AI client.
- **pixi:** Run `pixi run which pls` on macOS/Linux or `pixi run where.exe pls` on Windows
  from the project directory.
- **pip:** Activate the environment used during installation. The executable is typically in
  the environment's `bin` directory on macOS/Linux or `Scripts` directory on Windows.

If you have multiple installations, check their versions using the full paths to their executables.
Choose the environment containing the Python packages you want your visualizations to use.

### FastMCP import error

If `pls mcp` exits with `ModuleNotFoundError: No module named 'fastmcp.server.apps'` or
a similar error referring to `fastmcp.tools.tool`, run `pls list packages fastmcp` to check
the installed version.

FastMCP 4 removed module paths used by affected Panel Live Server releases. Until your installed
release supports FastMCP 4, constrain FastMCP to the 3.x series in the same environment. For
example, with uv:

```bash
uv tool install "panel-live-server[pydata]" --with "fastmcp<4.0" --reinstall
```

With pixi, run `pixi add --pypi "fastmcp>=3.0,<4.0"` from your project. With pip, activate
the server's environment and run `python -m pip install "fastmcp>=3.0,<4.0"`.

Verify the version again, then restart the MCP server. See
[issue #77](https://github.com/panel-extensions/panel-live-server/issues/77) for the status
of FastMCP 4 compatibility.

## MCP Client Cannot Connect

### The server works in a terminal but fails to start in the client

A graphical application may have a different PATH from your terminal, especially when it is
launched from the desktop. Register the absolute path to `pls` from the correct environment.
For VS Code, open a terminal in the project you want to use and run:

```bash
pls install vscode
```

This writes the server entry to that project's `.vscode/mcp.json`. For other supported clients,
run `pls install --help` to see the available registration commands.

If you configure VS Code manually, the entry goes under `servers`. For example, on Windows:

```json
{
  "servers": {
    "panel-live-server": {
      "type": "stdio",
      "command": "C:\\Users\\your-name\\venv\\Scripts\\pls.exe",
      "args": ["mcp"]
    }
  }
}
```

Replace the example path with the actual path from [the PATH checks above](#the-pls-command-is-not-found).
On macOS the executable might be `/Users/your-name/venv/bin/pls`, and on Linux
`/home/your-name/venv/bin/pls`. Escape backslashes in Windows JSON paths as shown above
and retain any other server entries in your configuration.

For pixi, run `pixi run pls install vscode` from your project to register its environment.
See the [installation tutorial](../tutorials/installation.md#connect-to-your-mcp-client) for the
configuration format and location used by other clients.

### The server is connected but its tools are unavailable

1. Check the MCP server configuration and verify that the server is enabled in the client.
   In VS Code, open your project's `.vscode/mcp.json` and check the server status and output.
   If prompted about configuration scope, select the workspace for a project-specific setup.
2. Restart the MCP server from your client. If it still cannot discover the tools, reload the
   editor window or restart the desktop application, then open a new chat.
3. Ask the assistant to list the available MCP tools. Panel Live Server exposes `show`,
   `screenshot`, `edit`, and `evaluate`.

To diagnose startup errors outside the client, stop the client-managed MCP server and run
`pls mcp --verbose` in the same environment. On successful startup, the process remains
running and prints the Panel server's feed URL. Inspect its output for exceptions, press
Ctrl+C when finished, and restart it from the client.

## Server Not Responding

The Panel display server starts automatically when the MCP server starts. Check its health with:

```bash
pls status
```

Run the command using the same `pls` executable and settings configured in the MCP client.
The default Panel port is derived from the Python environment, so it can differ between
installations. If you configured a custom port, pass it explicitly, for example
`pls status --port 5077`.

You can also query the health endpoint directly. Replace `5077` in the examples below with
the actual Panel port, and use the configured host if it differs from `localhost`.

**macOS / Linux:**

```bash
curl http://localhost:5077/api/health
```

**Windows (PowerShell):**

```powershell
Invoke-WebRequest http://localhost:5077/api/health -UseBasicParsing
```

**Windows (Command Prompt):**

```bat
curl.exe http://localhost:5077/api/health
```

A healthy server returns HTTP 200 with `"status": "healthy"` in its JSON response.
The `prefix` and `executable` fields identify the Python environment serving visualizations.
If the request fails or times out, check the MCP server's startup output and restart it.

### Port Already in Use

For standalone mode, choose an available port.

```bash
pls serve --port 5078
```

For MCP mode, set the Panel port in the MCP server's environment, for example
`"env": {"PANEL_LIVE_SERVER_PORT": "5078"}` in its configuration, and restart the MCP
server. The `--port` option of `pls mcp` controls the MCP HTTP/SSE listener.
See [Configure the Server](configure-server.md#configure-via-environment-variables).

If you want to reuse an occupied port, identify the listening process before stopping it.
Replace `5077` below with the port reported by your server.

**macOS / Linux:**

```bash
lsof -nP -iTCP:5077 -sTCP:LISTEN
```

If `lsof` is unavailable on Linux, try `ss -ltnp 'sport = :5077'`.

**Windows (PowerShell):**

```powershell
Get-NetTCPConnection -LocalPort 5077 -State Listen
```

**Windows (Command Prompt):**

```bat
netstat -ano | findstr ":5077"
```

Find the process ID in the output (on Windows, look for the local address and listening
state). If it belongs to an old Panel Live Server instance you no longer need, stop
that instance through its terminal or MCP client first. If it is stale, terminate the
identified process with `kill PID` on macOS/Linux, `Stop-Process -Id PID` in PowerShell,
or `taskkill /PID PID` in Command Prompt, replacing `PID` with its numeric process ID.

## Screenshots Fail or Chromium Is Missing

The `screenshot` tool uses Playwright's Chromium, which must be downloaded separately from
the Python package. Install it with the same `pls` executable that the MCP client uses:

```bash
pls install-browser
```

For pixi, use `pixi run pls install-browser`. Run the command again if a Playwright upgrade
requires a different Chromium version. Restart the MCP server and try taking a screenshot.

On Linux, if Chromium fails to launch because system libraries are missing, install the
required libraries using Playwright in the environment where Panel Live Server is installed.
For an activated virtual environment, run:

```bash
python -m playwright install-deps chromium
```

For pixi, use `pixi run python -m playwright install-deps chromium`. For a uv tool installation,
use its Python interpreter from the directory reported by `uv tool dir`, for example:

```bash
"$(uv tool dir)/panel-live-server/bin/python" -m playwright install-deps chromium
```

Installing system libraries may require administrator privileges. If a download fails because
of a proxy or network restrictions, see the [Playwright browser installation guide](https://playwright.dev/python/docs/browsers)
for supported platforms, proxy settings, and system dependencies.

## Visualizations Not Displaying

### A generated visualization is blank inside the chat

1. Run `pls status` and open the feed URL it reports in your browser.
2. Open the URL returned by `show` directly in the browser. If it works there, check whether your
   MCP client supports embedding local web pages. Claude Desktop and Cowork provide an
   **Open in browser** button because they restrict inline access to the local server.
3. If the visualization also fails in the browser, inspect its error message and the server's
   logs. Ask the assistant to use `screenshot` to inspect the rendered output and browser diagnostics.
4. For a remote environment such as JupyterHub or GitHub Codespaces, verify the visualization URL
   is reachable from your browser. See [External URL and Remote Environments](run-as-mcp-server.md#external-url-and-remote-environments).

### An import fails in generated Python code

List the packages installed in the server's environment. You can filter by distribution name:

```bash
pls list packages plotly
```

If a package is missing, install it into the environment running Panel Live Server as described
in [Add packages to the server environment](../tutorials/installation.md#add-packages-to-the-server-environment).
If it is already installed in another environment, register the `pls` executable from that
environment with your MCP client and restart the server.

### An evaluation times out

The `evaluate` tool returns a timeout after 45 seconds by default. The Python code can keep
running in the background after the timeout. Use shorter evaluations and let existing work finish.
If all evaluation workers are busy with timed-out code, restart the display server to release them.

## Reporting a Problem

If the problem persists, open an [issue on GitHub](https://github.com/panel-extensions/panel-live-server/issues)
and include:

- Operating system, Python version, and installation method (uv, pixi, or pip).
- Panel Live Server version, FastMCP version, and the MCP client in use.
- The failing command or a small example that reproduces the problem.
- The error message or relevant server logs and the output of `pls status`.

---

## Next Steps

- [Installation](../tutorials/installation.md)
- [Run as MCP Server](run-as-mcp-server.md)
- [Architecture](../explanation/architecture.md)
