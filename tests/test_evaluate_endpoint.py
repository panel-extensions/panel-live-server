"""Tests for POST /api/evaluate — running code for its text output, not a picture."""

import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

from panel_live_server import diagnostics, endpoints
from panel_live_server.config import get_config
from panel_live_server.database import Snippet
from panel_live_server.endpoints import EvaluateEndpoint, HealthEndpoint
from panel_live_server.pages.view_page import _execute_capturing_output


def test_render_and_evaluation_keep_their_own_output():
    snippet = Snippet(app="", method="inline")
    evaluation_output = io.StringIO()
    with ThreadPoolExecutor(max_workers=1) as pool:

        def render(_snippet):
            sys.stdout.write("render stdout\n")
            code = "import sys\nprint('evaluate stdout')\nprint('evaluate stderr', file=sys.stderr)"
            pool.submit(endpoints._evaluate, code, evaluation_output).result(timeout=5)
            sys.stderr.write("render stderr\n")

        with mock.patch("panel_live_server.pages.view_page._execute_code", side_effect=render):
            _execute_capturing_output(snippet)

    assert diagnostics.pop(snippet.id) == "render stdout\nrender stderr\n"
    assert evaluation_output.getvalue() == "evaluate stdout\nevaluate stderr\n"


class TestEvaluateEndpoint(AsyncHTTPTestCase):
    """The endpoint returns stdout and the last expression, and never renders."""

    def get_app(self) -> Application:
        return Application([(r"/api/evaluate", EvaluateEndpoint)])

    def _post(self, body: dict):
        return self.fetch(
            "/api/evaluate",
            method="POST",
            body=json.dumps(body),
            headers={"Content-Type": "application/json"},
        )

    def _json(self, body: dict) -> dict:
        response = self._post(body)
        assert response.code == 200, response.body
        return json.loads(response.body)

    def test_returns_the_last_expression(self) -> None:
        """A trailing expression is the answer, so no print should be required."""
        payload = self._json({"code": "x = 6 * 7\nx"})
        assert payload["result"] == "42"
        assert payload["error"] == ""

    def test_captures_print_output(self) -> None:
        payload = self._json({"code": "print('hello')\nprint('again')\n1 + 1"})
        assert payload["stdout"] == "hello\nagain\n"
        assert payload["result"] == "2"

    def test_captures_stderr(self) -> None:
        payload = self._json({"code": "import sys\nsys.stderr.write('warned\\n')"})
        assert "warned" in payload["stdout"]

    def test_none_result_is_not_reported(self) -> None:
        """Reporting ``None`` for a statement-like final line would be noise."""
        payload = self._json({"code": "y = 1"})
        assert payload["result"] == ""

    def test_exception_returns_error_and_keeps_prior_output(self) -> None:
        """Whatever was printed before the failure is the useful context."""
        payload = self._json({"code": "print('before boom')\nraise ValueError('kaboom')"})
        assert "before boom" in payload["stdout"]
        assert payload["error"] == "ValueError: kaboom"
        assert "ValueError: kaboom" in payload["traceback"]

    def test_syntax_error_is_a_400(self) -> None:
        """Caught statically so it comes back fixable rather than as a traceback."""
        response = self._post({"code": "def broken(:"})
        assert response.code == 400
        assert json.loads(response.body)["error"] == "SyntaxError"

    def test_missing_code_is_a_400(self) -> None:
        response = self._post({})
        assert response.code == 400

    def test_non_json_body_is_a_400(self) -> None:
        response = self.fetch("/api/evaluate", method="POST", body="not json")
        assert response.code == 400

    def test_evaluations_do_not_share_state(self) -> None:
        """Each call gets a fresh module, so one snippet cannot see another's names."""
        assert self._json({"code": "secret = 99\nsecret"})["result"] == "99"
        assert self._json({"code": "secret"})["error"].startswith("NameError")

    def test_module_is_not_left_in_sys_modules(self) -> None:
        self._json({"code": "z = 1\nz"})
        assert not [name for name in sys.modules if name.startswith("pls_eval_")]

    def test_raising_statements_do_not_leak_the_module(self) -> None:
        """The cleanup must cover the exec, not just the trailing eval.

        ``execute_in_module`` is called with ``cleanup=False`` so its namespace
        survives for the eval, which means it does not unregister the module when
        the statements themselves raise. Without a ``finally`` around the exec,
        every failing evaluation left a ``pls_eval_*`` module behind for the life
        of the process.
        """
        payload = self._json({"code": "raise ValueError('kaboom')"})
        assert payload["error"] == "ValueError: kaboom"
        assert not [name for name in sys.modules if name.startswith("pls_eval_")]


class TestEvaluateDoesNotBlockTheServer(AsyncHTTPTestCase):
    """Slow code must not freeze the IOLoop: health checks and other calls keep answering."""

    def get_app(self) -> Application:
        return Application([(r"/api/evaluate", EvaluateEndpoint), (r"/api/health", HealthEndpoint)])

    def setUp(self) -> None:
        super().setUp()
        self._config = get_config()
        self._old_timeout = self._config.evaluate_timeout_s
        self._config.evaluate_timeout_s = 0.5

    def tearDown(self) -> None:
        self._config.evaluate_timeout_s = self._old_timeout
        super().tearDown()

    def _post(self, code: str):
        return self.http_client.fetch(self.get_url("/api/evaluate"), method="POST", body=json.dumps({"code": code}), raise_error=False)

    def test_slow_code_times_out_with_partial_output(self) -> None:
        response = self.io_loop.run_sync(lambda: self._post("print('started')\nimport time\ntime.sleep(3)"), timeout=5)
        payload = json.loads(response.body)
        assert payload["error"].startswith("TimeoutError")
        assert "started" in payload["stdout"]

    def test_health_answers_while_code_runs(self) -> None:
        async def both():
            slow = self._post("import time\ntime.sleep(2)")
            health = await self.http_client.fetch(self.get_url("/api/health"), request_timeout=0.4)
            return health.code, await slow

        code, slow = self.io_loop.run_sync(both, timeout=5)
        assert code == 200
        assert json.loads(slow.body)["error"].startswith("TimeoutError")

    def test_concurrent_evaluations_keep_their_own_stdout(self) -> None:
        async def both():
            a = self._post("import time\nfor _ in range(5):\n    print('a')\n    time.sleep(0.02)")
            b = self._post("import time\nfor _ in range(5):\n    print('b')\n    time.sleep(0.02)")
            return await a, await b

        a, b = self.io_loop.run_sync(both, timeout=5)
        assert json.loads(a.body)["stdout"] == "a\n" * 5
        assert json.loads(b.body)["stdout"] == "b\n" * 5

    def test_refuses_at_once_when_every_worker_is_stuck(self) -> None:
        """Stuck code holds its worker; a call queued behind it must say so, not wait out its timeout."""
        pool = ThreadPoolExecutor(max_workers=1)
        with (
            mock.patch.object(endpoints, "_EVALUATE_POOL", pool),
            mock.patch.object(endpoints, "_EVALUATE_WORKERS", 1),
            mock.patch.object(endpoints, "_stuck", set()),
        ):
            stuck = json.loads(self.io_loop.run_sync(lambda: self._post("import time\ntime.sleep(1.5)"), timeout=5).body)
            refused = json.loads(self.io_loop.run_sync(lambda: self._post("1 + 1"), timeout=5).body)
        pool.shutdown(wait=True)
        assert stuck["error"].startswith("TimeoutError: still running")
        assert refused["error"].startswith("BusyError")
        assert "Restart the display server" in refused["error"]

    def test_busy_workers_queue_rather_than_refuse(self) -> None:
        """Workers busy with code that has not timed out are not stuck: a new call waits for one instead."""
        pool = ThreadPoolExecutor(max_workers=1)
        with (
            mock.patch.object(endpoints, "_EVALUATE_POOL", pool),
            mock.patch.object(endpoints, "_EVALUATE_WORKERS", 1),
            mock.patch.object(endpoints, "_stuck", set()),
        ):

            async def both():
                first = self._post("import time\ntime.sleep(0.2)\n'first'")
                second = self._post("'second'")
                return await first, await second

            first, second = (json.loads(r.body) for r in self.io_loop.run_sync(both, timeout=5))
        pool.shutdown(wait=True)
        assert (first["error"], first["result"]) == ("", "'first'")
        assert (second["error"], second["result"]) == ("", "'second'")
