"""Panel server subprocess management.

This module manages the Panel server as a subprocess, including
startup, health checks, and shutdown.
"""

import logging
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests  # type: ignore[import-untyped]

from panel_live_server.utils import prepend_env_dll_paths

logger = logging.getLogger(__name__)


def compatible_health(response: requests.Response) -> bool:
    """Only trust a healthy display server from this Python environment."""
    if response.status_code != 200:
        return False
    try:
        data = response.json()
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("status") == "healthy" and data.get("prefix") == sys.prefix


def candidate_ports(port: int, automatic: bool) -> range:
    """Use the same bounded search order for startup and discovery."""
    return range(port, min(65536, port + (11 if automatic else 1)))


def port_in_use(host: str, port: int) -> bool:
    """Check whether a display server can bind this address."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        # Match Tornado on POSIX so TIME_WAIT after a crash does not force a new URL.
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            s.listen(1)
            return False
        except OSError:
            return True


class PanelServerManager:
    """Manages the Panel server subprocess."""

    def __init__(
        self,
        db_path: Path,
        port: int = 5077,
        host: str = "localhost",
        max_restarts: int = 3,
        allow_fallback: bool = False,
    ):
        """Initialize the Panel server manager.

        Parameters
        ----------
        db_path : Path
            Path to SQLite database
        port : int
            Port for Panel server
        host : str
            Host address for Panel server
        max_restarts : int
            Maximum number of restart attempts
        allow_fallback : bool
            Select a free port if the automatic default is occupied.
        """
        self.db_path = db_path
        self.port = port
        self.host = host
        self.allow_fallback = allow_fallback
        self.max_restarts = max_restarts
        self.process: subprocess.Popen | None = None
        self.restart_count = 0
        self.last_restart = 0.0

    def _build_subprocess_env(self) -> dict[str, str]:
        """Build the environment for the Panel subprocess.

        On Windows, compiled packages such as numpy may require additional DLL
        directories from the active environment to be present on PATH. This can
        be missing when ``pls mcp`` is launched by external MCP clients rather
        than from an activated shell.
        """
        env = os.environ.copy()
        env["PANEL_LIVE_SERVER_DB_PATH"] = str(self.db_path)
        env["PANEL_LIVE_SERVER_PORT"] = str(self.port)
        env["PANEL_LIVE_SERVER_HOST"] = self.host
        prepend_env_dll_paths(env)
        return env

    def _log_startup_failure(self) -> None:
        """Log subprocess exit details when startup fails early."""
        if self.process is None or self.process.poll() is None:
            return  # Still running or no process — nothing to report

        returncode = self.process.returncode
        logger.error("Panel server exited during startup with return code %s. See %s", returncode, self.log_path)

    def _is_port_in_use(self) -> bool:
        """Check if the configured port is already in use."""
        return port_in_use(self.host, self.port)

    def _try_recover_stale_server(self) -> bool:
        """Reuse compatible servers. Never signal a PID discovered by port."""
        try:
            return compatible_health(requests.get(f"{self.get_base_url()}/api/health", timeout=3, allow_redirects=False))
        except requests.RequestException:
            return False

    def start(self) -> bool:
        """Start the Panel server subprocess.

        Returns
        -------
        bool
            True if started successfully, False otherwise
        """
        if self.process and self.process.poll() is None:
            if self.is_healthy():
                return True
            # Only this Popen handle proves ownership of a stale subprocess.
            self.stop()

        preferred = self.port
        for port in candidate_ports(preferred, self.allow_fallback):
            self.port = port
            if not self._is_port_in_use():
                break
            if self._try_recover_stale_server():
                self.process = None
                return True
        else:
            self.port = preferred
            logger.error("No available display port starting at %s. Set PANEL_LIVE_SERVER_PORT to a free port.", preferred)
            return False

        try:
            # Get path to app.py
            app_path = Path(__file__).parent / "app.py"

            # Set up environment — use PANEL_LIVE_SERVER_* vars to match get_config()
            env = self._build_subprocess_env()

            logger.info(f"Using database at: {env['PANEL_LIVE_SERVER_DB_PATH']}")

            # Start subprocess
            logger.info(f"Starting Panel server on {self.host}:{self.port}")
            # A pipe with no reader can block the event loop during a verbose render.
            with tempfile.NamedTemporaryFile(prefix="pls-display-", suffix=".log", delete=False) as output:
                self.log_path = output.name
                logger.info("Display server log: %s", self.log_path)
                self.process = subprocess.Popen([sys.executable, str(app_path)], env=env, stdout=output, stderr=subprocess.STDOUT)

            # Wait for server to be ready
            if self._wait_for_health():
                logger.info("Panel server started successfully")
                return True
            else:
                logger.error("Panel server failed to start (health check timed out)")
                self.stop()
                return False

        except Exception as e:
            logger.exception(f"Error starting Panel server: {e}")
            return False

    def _wait_for_health(self, timeout: int = 30, interval: float = 1.0) -> bool:
        """Wait for Panel server to be healthy.

        Parameters
        ----------
        timeout : int
            Maximum time to wait in seconds
        interval : float
            Time between checks in seconds

        Returns
        -------
        bool
            True if server is healthy, False if timeout
        """
        start_time = time.time()
        base_url = f"http://{self.host}:{self.port}"

        while time.time() - start_time < timeout:
            try:
                response = requests.get(f"{base_url}/api/health", timeout=2, allow_redirects=False)
                if compatible_health(response):
                    return True
            except requests.RequestException:
                pass  # Server not ready yet

            # Check if process died
            if self.process and self.process.poll() is not None:
                logger.error("Panel server process died during startup")
                self._log_startup_failure()
                return False

            time.sleep(interval)

        return False

    def is_healthy(self) -> bool:
        """Check if Panel server is healthy.

        Returns
        -------
        bool
            True if server is healthy, False otherwise
        """
        if not self.process or self.process.poll() is not None:
            return False

        try:
            base_url = f"http://{self.host}:{self.port}"
            response = requests.get(f"{base_url}/api/health", timeout=2, allow_redirects=False)
            return compatible_health(response)
        except requests.RequestException:
            return False

    def stop(self, timeout: int = 5) -> None:
        """Stop the Panel server subprocess.

        Parameters
        ----------
        timeout : int
            Maximum time to wait for graceful shutdown
        """
        if not self.process:
            return

        try:
            logger.info("Stopping Panel server")
            self.process.terminate()

            try:
                self.process.wait(timeout=timeout)
                logger.info("Panel server stopped gracefully")
            except subprocess.TimeoutExpired:
                logger.warning("Panel server did not stop gracefully, killing")
                self.process.kill()
                self.process.wait()

        except Exception as e:
            logger.exception(f"Error stopping Panel server: {e}")
        finally:
            self.process = None

    def restart(self) -> bool:
        """Restart the Panel server.

        Returns
        -------
        bool
            True if restarted successfully, False otherwise
        """
        now = time.monotonic()
        if self.last_restart and now - self.last_restart >= 60:
            self.restart_count = 0
        if self.restart_count >= self.max_restarts:
            logger.error(f"Maximum restart attempts ({self.max_restarts}) reached")
            return False

        self.last_restart = now
        self.restart_count += 1
        logger.info(f"Restarting Panel server (attempt {self.restart_count}/{self.max_restarts})")
        self.stop()
        return self.start()

    def get_base_url(self) -> str:
        """Get the base URL for the Panel server.

        Returns
        -------
        str
            Base URL
        """
        return f"http://{self.host}:{self.port}"
