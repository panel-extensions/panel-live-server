"""Tests for the visualization feed."""

import importlib

import panel as pn
import panel_material_ui as pmui

from panel_live_server.database import Snippet, SnippetDatabase

feed_module = importlib.import_module("panel_live_server.pages.feed_page")


def test_copy_code_preserves_the_displayed_source(tmp_path, monkeypatch):
    """Clipboard text should match the Python shown in the code tab."""
    code = r'path = r"C:\data\plot.csv"' + '\nlabel = "$5 `monthly`"\n'
    db = SnippetDatabase(tmp_path / "snippets.db")
    snippet = db.create_snippet(Snippet(app=code, method="inline"))
    monkeypatch.setattr(feed_module, "get_db", lambda: db)
    monkeypatch.setattr(feed_module, "ruff_format", lambda source: source)
    monkeypatch.setattr(pn.state, "add_periodic_callback", lambda *args: None)
    monkeypatch.setitem(pn.state.cache, "views", {})

    clipboard_args = {}
    js_on_click = pmui.IconButton.js_on_click

    def capture_copy_args(button, *args, **kwargs):
        if button.icon == "content_copy":
            clipboard_args.update(kwargs["args"])
        return js_on_click(button, *args, **kwargs)

    monkeypatch.setattr(pmui.IconButton, "js_on_click", capture_copy_args)

    feed_module.feed_page()

    (editor,) = pn.state.cache["views"][snippet.id].select(pn.widgets.CodeEditor)
    assert editor.value == code
    assert clipboard_args["code"] == editor.value
