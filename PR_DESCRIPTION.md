> [!WARNING]
> Please keep this as a draft for now. I'd like the `/api` endpoints hardened first; I'll follow up with the maintainers directly about why.

## Description

This PR adds `screenshot(url=...)`, which captures a page that is already being served (`panel serve app.py --dev`, a notebook server) instead of a stored snippet. When I edit a project's app, the agent can now look at that app as it runs, rather than me pasting the app's code into `code=` and hoping it renders the same without the project's imports and state. No draft is stored.

Hosts come from `screenshot_url_hosts` (`PANEL_LIVE_SERVER_SCREENSHOT_URL_HOSTS`), which defaults to `localhost,127.0.0.1,::1`. The host is checked before the browser starts and again on the URL the page ends up at after redirects and after each `do` step, so a redirect or a clicked link that leaves the allowed hosts stops the capture before an image is taken. The second check can't undo the request that got there, and subresources (images, scripts, fetches) the page loads aren't checked. `*` allows any host; the docs spell out that this lets a prompt load pages on the local network or a cloud metadata address and read them back.

The screenshot replies also get shorter: the full draft-review advice goes out with the first draft of a session and one line with the draft id after that, and the controls list stops at 12 with a "+N more" count.

### How to test

```bash
PYTHONPATH=src python -m pytest -q -p no:cacheprovider tests/test_screenshot_url.py tests/test_server.py
PYTHONPATH=src python -m pytest -q -p no:cacheprovider
```

I ran the full suite on this branch: 474 passed and 31 skipped. `ruff check` and `ruff format --check` pass.

By hand, serve any Panel app and call the MCP tool:

```bash
panel serve app.py --port 5006
```

`screenshot(url="http://localhost:5006/app")` returns the app, and `screenshot(url="https://example.com/")` is refused with "example.com is not an allowed screenshot host".

## AI Disclosure

- Tool & Model: Claude Code + Claude Opus 5.5
- Usage: wrote the endpoint, the final-URL check and the tests, and drafted this description.
- [ ] I have tested all AI-generated content in my PR.
- [ ] I take responsibility for all AI-generated content in my PR.

## Checklist

- [ ] Tests added and are passing
- [ ] Added documentation

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PrrBqiBMegHBrk9SKfwTDr
