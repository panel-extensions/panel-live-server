## Description

I hit these while using `evaluate` and `screenshot` against a real project for a few days. Each is its own commit, and they can be reviewed or dropped one at a time.

- `utils.extract_last_expression` split the code at the start of the last expression's line, which sent all of `print(x); x` to `eval` and raised a SyntaxError. It now splits where the expression node starts.
- `validation.check_packages` refused `import mypkg` as an uninstalled package even after `sys.path.insert(0, "/repo/src")`. It now also looks in literal folders the code adds with `sys.path.insert`/`append`, and the refusal says how to import local source rather than claiming the environment can't change.
- In a full-window app with side-by-side scrolling panes (a chat next to a long document), `screenshot._SCROLLER_JS` picked the document pane as the page and reported dozens of screens below the fold of a page that doesn't scroll. A pane now only stands in for the page when it is at least half the window tall and a third of it wide, and two such panes side by side mean the page fits one screen.
- `evaluate` ran code on the IOLoop, and a `time.sleep` or a slow query froze the display server: health checks stopped answering and the MCP client's 60 s read timed out. It now runs on a 4-thread pool and answers with a TimeoutError after `evaluate_timeout_s` (45 s, `PANEL_LIVE_SERVER_EVALUATE_TIMEOUT_S`), returning the output so far. Each evaluation writes to its own stdout/stderr buffer. A thread can't be killed, and timed-out code keeps its worker until it ends. Once all four are held that way, `evaluate` refuses straight away and says to restart the server, instead of queueing a call that would time out without starting. Module names now carry a uuid because two evaluations of the same code can run at once.
- `PANEL_LIVE_SERVER_ALLOW_IMPORTS` is a new comma-separated list of modules to lift off the blocked-import list, for trusted local setups that need, say, `subprocess` to run a test suite from `evaluate`. Nothing changes by default; `subprocess` stays blocked. The docs say the list keeps snippets tidy and is not a sandbox: `importlib` or `__import__` reach any module.
- `psutil.net_connections()` needs root on macOS and raised AccessDenied in `manager.py`, which broke recovering a stale server there. It now falls back to scanning processes one by one and skips those it may not inspect.

New config is documented in `docs/how-to/configure-server.md`.

### How to test

```bash
PYTHONPATH=src python -m pytest -q -p no:cacheprovider
PYTHONPATH=src python -m pytest -q -p no:cacheprovider --ui tests/ui/test_screenshot_ui.py
```

I ran both on this branch: 477 passed and 35 skipped, and the UI file 26 passed. `ruff check` and `ruff format --check` pass on the changed files.

Against a running server, through the MCP `evaluate` tool:

```python
import time
print("started")
time.sleep(60)
```

On `main` the call hangs until the client gives up, and `/api/health` stops answering meanwhile. On this branch it returns after 45 s with `TimeoutError: still running after 45 s` and `started` in the output. `print(1); 2` returns `2` here and a SyntaxError on `main`.

## AI Disclosure

- Tool & Model: Claude Code + Claude Opus 5.5
- Usage: wrote the fixes and tests from bugs I reported, split them into commits and drafted this description.
- [ ] I have tested all AI-generated content in my PR.
- [ ] I take responsibility for all AI-generated content in my PR.

## Checklist

- [ ] Tests added and are passing
- [ ] Added documentation

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PrrBqiBMegHBrk9SKfwTDr
