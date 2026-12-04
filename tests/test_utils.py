"""Tests for display utilities."""

import concurrent.futures
import os
import sys

import pandas as pd
import panel as pn
import pytest
from bokeh.document import Document
from bokeh.io.doc import patch_curdoc
from panel.io.state import state

import panel_live_server.utils as utils_module
from panel_live_server.utils import (
    ExtensionError,
    _run_execution,
    execute_in_module,
    extract_last_expression,
    find_extensions,
    find_requirements,
    prepend_env_dll_paths,
    validate_code,
    validate_extension_availability,
)


class TestPrependEnvDllPaths:
    """Tests for prepend_env_dll_paths."""

    def test_prepends_existing_dirs_on_windows(self, tmp_path, monkeypatch):
        """On win32, known env dirs that exist should be prepended to PATH."""
        env_root = tmp_path / "env"
        scripts_dir = env_root / "Scripts"
        library_bin_dir = env_root / "Library" / "bin"
        dlls_dir = env_root / "DLLs"
        for d in (scripts_dir, library_bin_dir, dlls_dir):
            d.mkdir(parents=True)
        python_exe = env_root / "python.exe"
        python_exe.write_text("", encoding="utf-8")

        monkeypatch.setattr(sys, "executable", str(python_exe))
        monkeypatch.setattr(sys, "platform", "win32")

        env = {"PATH": "existing-path"}
        prepend_env_dll_paths(env)

        entries = env["PATH"].split(os.pathsep)
        assert entries[:4] == [str(env_root), str(scripts_dir), str(library_bin_dir), str(dlls_dir)]
        assert entries[-1] == "existing-path"

    def test_idempotent_on_windows(self, tmp_path, monkeypatch):
        """Calling twice should not duplicate entries."""
        env_root = tmp_path / "env"
        scripts_dir = env_root / "Scripts"
        scripts_dir.mkdir(parents=True)
        python_exe = env_root / "python.exe"
        python_exe.write_text("", encoding="utf-8")

        monkeypatch.setattr(sys, "executable", str(python_exe))
        monkeypatch.setattr(sys, "platform", "win32")

        env = {"PATH": "existing-path"}
        prepend_env_dll_paths(env)
        path_after_first = env["PATH"]
        prepend_env_dll_paths(env)
        assert env["PATH"] == path_after_first

    def test_retains_add_dll_directory_handles(self, tmp_path, monkeypatch):
        """Successful add_dll_directory handles should be retained globally."""
        env_root = tmp_path / "env"
        scripts_dir = env_root / "Scripts"
        scripts_dir.mkdir(parents=True)
        python_exe = env_root / "python.exe"
        python_exe.write_text("", encoding="utf-8")

        monkeypatch.setattr(sys, "executable", str(python_exe))
        monkeypatch.setattr(sys, "platform", "win32")

        handles_by_path: dict[str, object] = {}

        def _fake_add_dll_directory(path: str) -> object:
            handle = object()
            handles_by_path[path] = handle
            return handle

        monkeypatch.setattr(os, "add_dll_directory", _fake_add_dll_directory, raising=False)
        monkeypatch.setattr(utils_module, "_DLL_DIR_HANDLES", {})

        env = {"PATH": "existing-path"}
        prepend_env_dll_paths(env)
        retained = utils_module._DLL_DIR_HANDLES.copy()

        assert retained
        for path, handle in handles_by_path.items():
            assert retained[path] is handle

    def test_add_dll_directory_is_idempotent(self, tmp_path, monkeypatch):
        """add_dll_directory should not be called again for already-registered dirs."""
        env_root = tmp_path / "env"
        scripts_dir = env_root / "Scripts"
        scripts_dir.mkdir(parents=True)
        python_exe = env_root / "python.exe"
        python_exe.write_text("", encoding="utf-8")

        monkeypatch.setattr(sys, "executable", str(python_exe))
        monkeypatch.setattr(sys, "platform", "win32")

        call_count = {"value": 0}

        def _fake_add_dll_directory(path: str) -> object:
            call_count["value"] += 1
            return object()

        monkeypatch.setattr(os, "add_dll_directory", _fake_add_dll_directory, raising=False)
        monkeypatch.setattr(utils_module, "_DLL_DIR_HANDLES", {})

        env = {"PATH": "existing-path"}
        prepend_env_dll_paths(env)
        first_count = call_count["value"]
        prepend_env_dll_paths(env)

        assert call_count["value"] == first_count

    def test_add_dll_directory_ignores_oserror(self, tmp_path, monkeypatch):
        """An OSError from one directory should not abort PATH updates."""
        env_root = tmp_path / "env"
        scripts_dir = env_root / "Scripts"
        scripts_dir.mkdir(parents=True)
        python_exe = env_root / "python.exe"
        python_exe.write_text("", encoding="utf-8")

        monkeypatch.setattr(sys, "executable", str(python_exe))
        monkeypatch.setattr(sys, "platform", "win32")

        def _fake_add_dll_directory(path: str) -> object:
            raise OSError("boom")

        monkeypatch.setattr(os, "add_dll_directory", _fake_add_dll_directory, raising=False)
        monkeypatch.setattr(utils_module, "_DLL_DIR_HANDLES", {})

        env = {"PATH": "existing-path"}
        prepend_env_dll_paths(env)

        assert str(env_root) in env["PATH"]
        assert str(scripts_dir) in env["PATH"]

    def test_noop_on_non_windows(self, monkeypatch, tmp_path):
        """On non-Windows platforms the function should leave PATH unchanged."""
        monkeypatch.setattr(sys, "platform", "linux")
        env = {"PATH": "some-path"}
        prepend_env_dll_paths(env)
        assert env["PATH"] == "some-path"

    def test_returns_env_dict(self, monkeypatch):
        """Should return the same dict it was passed."""
        monkeypatch.setattr(sys, "platform", "linux")
        env = {"PATH": "x"}
        result = prepend_env_dll_paths(env)
        assert result is env


class TestUtils:
    """Tests for utility functions."""

    def test_find_extensions_plotly(self):
        """Test finding plotly extension."""
        code = "import plotly.express as px\nfig = px.scatter()"
        extensions = find_extensions(code)
        assert "plotly" in extensions

    def test_find_extensions_altair(self):
        """Test finding vega extension for altair."""
        code = "import altair as alt\nchart = alt.Chart()"
        extensions = find_extensions(code)
        assert "vega" in extensions

    def test_find_extensions_deduplicate(self):
        """Test that extensions are deduplicated."""
        code = "import plotly\nimport plotly.express"
        extensions = find_extensions(code)
        assert extensions.count("plotly") == 1

    def test_find_requirements_basic(self):
        """Test finding package requirements."""
        code = "import pandas as pd\nimport numpy as np"
        requirements = find_requirements(code)

        assert "pandas" in requirements
        assert "numpy" in requirements

    def test_find_requirements_from_import(self):
        """Test finding requirements from 'from' imports."""
        code = "from matplotlib import pyplot as plt"
        requirements = find_requirements(code)

        assert "matplotlib" in requirements

    def test_extract_last_expression_simple(self):
        """Test extracting last expression from simple code."""
        code = "x = 1\ny = 2\nx + y"
        statements, expr = extract_last_expression(code)

        assert "x = 1" in statements
        assert "y = 2" in statements
        assert expr.strip() == "x + y"

    def test_extract_last_expression_no_expression(self):
        """Test code with no final expression."""
        code = "x = 1\ny = 2"
        statements, expr = extract_last_expression(code)

        assert "x = 1" in statements
        assert "y = 2" in statements
        assert expr == ""

    def test_extract_last_expression_only_expression(self):
        """Test code that is only an expression."""
        code = "42"
        statements, expr = extract_last_expression(code)

        assert statements == ""
        assert expr == "42"

    def test_extract_last_expression_syntax_error(self):
        """Test handling of syntax errors."""
        code = "x = \n  invalid"

        with pytest.raises(ValueError, match="Syntax error"):
            extract_last_expression(code)

    def test_extract_last_expression_same_line_as_statements(self):
        """Statements before the last expression on its own line stay statements (`a; b` on one line)."""
        statements, expr = extract_last_expression("hits = [1, 2]\nprint(len(hits)); hits[:1]")

        assert expr == "hits[:1]"
        namespace = {}
        exec(statements, namespace)  # noqa: S102
        assert eval(expr, namespace) == [1]  # noqa: S307

    def test_extract_last_expression_several_on_one_line(self):
        """`a = 1; b = 2; a + b` keeps both assignments and returns only `a + b`."""
        statements, expr = extract_last_expression("a = 1; b = 2; a + b")

        assert expr == "a + b"
        namespace = {}
        exec(statements, namespace)  # noqa: S102
        assert eval(expr, namespace) == 3  # noqa: S307

    def test_extract_last_expression_multiline_expression(self):
        """A parenthesised expression spanning lines is returned whole."""
        statements, expr = extract_last_expression("x = 1\n(x +\n 2)")

        assert statements == "x = 1"
        assert expr == "(x +\n 2)"

    def test_extract_last_expression_non_ascii_before_expression(self):
        """Column offsets are UTF-8 bytes; a non-ASCII string earlier on the line must not shift the split."""
        statements, expr = extract_last_expression('s = "é→"; len(s)')

        assert statements == 's = "é→"'
        assert expr == "len(s)"

    def test_validate_code_valid(self):
        """Test validate_code with valid Python code."""
        code = "x = 1\ny = 2\nz = x + y"
        result = validate_code(code)
        assert result == ""

    def test_validate_code_invalid(self):
        """Test validate_code with invalid Python code."""
        code = "x = 1\ny = 2\nz = x + undefined_var"
        result = validate_code(code)
        assert "NameError" in result

    def test_validate_code_pn_state_served_is_true(self):
        """Test that pn.state.served is True during validation so errors inside
        ``if pn.state.served:`` blocks are caught."""
        code = "import panel as pn\nif pn.state.served:\n    raise RuntimeError('served block executed')\n"
        result = validate_code(code)
        assert "served block executed" in result


class TestExecuteInModule:
    """Tests for execute_in_module utility."""

    def test_simple_execution(self):
        """Test basic variable assignment and retrieval."""
        namespace = execute_in_module("x = 42", "test_module")
        assert namespace["x"] == 42

    def test_empty_code(self):
        """Test handling empty string input."""
        namespace = execute_in_module("", "test_module")
        assert namespace is not None
        assert isinstance(namespace, dict)

    def test_module_dict_attributes(self):
        """Test that __file__ attribute is set correctly."""
        namespace = execute_in_module("x = 1", "test_module")
        assert "__file__" in namespace
        assert namespace["__file__"] == "<test_module>"

    def test_panel_cache_decorator(self):
        """Test that @pn.cache decorator works correctly."""
        code = """import panel as pn

@pn.cache
def cached_func(x):
    return x * 2

result = cached_func(21)
"""
        namespace = execute_in_module(code, "test_cache")
        assert namespace["result"] == 42

    def test_function_module_attribute(self):
        """Test that func.__module__ is set correctly."""
        code = "def my_func(): pass"
        namespace = execute_in_module(code, "test_func_module")
        assert namespace["my_func"].__module__ == "test_func_module"

    def test_function_calls_function(self):
        """Test that functions can call each other in same namespace."""
        code = """def func1():
    return "hello"

def func2():
    return func1() + " world"

result = func2()
"""
        namespace = execute_in_module(code, "test_scoping")
        assert namespace["result"] == "hello world"

    def test_nested_functions(self):
        """Test that nested function definitions work."""
        code = """def outer(x):
    def inner(y):
        return y * 2
    return inner(x) + 10

result = outer(5)
"""
        namespace = execute_in_module(code, "test_nested")
        assert namespace["result"] == 20

    def test_class_methods(self):
        """Test that class methods can access other methods."""
        code = """class MyClass:
    def method1(self):
        return "value"

    def method2(self):
        return self.method1()

obj = MyClass()
result = obj.method2()
"""
        namespace = execute_in_module(code, "test_class")
        assert namespace["result"] == "value"

    def test_cleanup_true_removes_module(self):
        """Test that module is removed when cleanup=True."""
        module_name = "cleanup_test_remove"
        # Ensure clean state
        sys.modules.pop(module_name, None)

        execute_in_module("x = 1", module_name, cleanup=True)
        assert module_name not in sys.modules

    def test_cleanup_false_keeps_module(self):
        """Test that module persists when cleanup=False."""
        module_name = "no_cleanup_test_keep"
        # Ensure clean state
        sys.modules.pop(module_name, None)

        try:
            execute_in_module("x = 1", module_name, cleanup=False)
            assert module_name in sys.modules
        finally:
            # Manual cleanup
            sys.modules.pop(module_name, None)

    def test_cleanup_on_error(self):
        """Test that module is cleaned up on exception when cleanup=True."""
        module_name = "error_test_cleanup"
        # Ensure clean state
        sys.modules.pop(module_name, None)

        with pytest.raises(NameError):
            execute_in_module("x = undefined_var", module_name, cleanup=True)
        assert module_name not in sys.modules

    def test_no_cleanup_on_error_when_false(self):
        """Test that module persists on error when cleanup=False."""
        module_name = "error_no_cleanup_test"
        # Ensure clean state
        sys.modules.pop(module_name, None)

        try:
            with pytest.raises(NameError):
                execute_in_module("x = undefined_var", module_name, cleanup=False)
            assert module_name in sys.modules
        finally:
            sys.modules.pop(module_name, None)

    def test_syntax_error(self):
        """Test that syntax errors are raised properly."""
        with pytest.raises(SyntaxError):
            execute_in_module("def invalid syntax", "syntax_error_test")

    def test_runtime_error(self):
        """Test that runtime errors are raised with proper messages."""
        with pytest.raises(NameError, match="undefined_var"):
            execute_in_module("x = undefined_var", "runtime_error_test")

    def test_import_error(self):
        """Test that import errors are handled correctly."""
        with pytest.raises(ModuleNotFoundError):
            execute_in_module("import nonexistent_package_xyz123", "import_error_test")


class TestRegressions:
    """Regression tests for previously broken patterns."""

    def test_param_parameterized_class(self):
        """Test that param.Parameterized classes work correctly."""
        code = """import param

class MyClass(param.Parameterized):
    value = param.Number(default=42)

obj = MyClass(value=75)
"""
        namespace = execute_in_module(code, "test_param_class")
        assert namespace["obj"].value == 75

    def test_multiple_imports(self):
        """Test that multiple imports are visible in functions."""
        code = """import pandas as pd
import numpy as np

def use_imports():
    return pd.DataFrame(np.array([[1, 2]]))

result = use_imports()
"""
        namespace = execute_in_module(code, "test_multiple_imports")
        assert "result" in namespace
        # Verify it's a DataFrame
        assert isinstance(namespace["result"], pd.DataFrame)

    def test_complex_stock_dashboard_pattern(self):
        """Test that stock dashboard patterns work correctly."""
        code = """import panel as pn
import param

@pn.cache
def fetch_data(symbol):
    return f"Data for {symbol}"

class Dashboard(param.Parameterized):
    symbols = param.List(default=['AAPL', 'META'])

    @pn.cache
    def get_data(self):
        return [fetch_data(s) for s in self.symbols]

dashboard = Dashboard()
result = dashboard.get_data()
"""
        namespace = execute_in_module(code, "test_dashboard_pattern")
        assert namespace["result"] == ["Data for AAPL", "Data for META"]

    def test_panel_depends_decorator(self):
        """Test that @pn.depends decorator works correctly."""
        code = """import panel as pn
import param

class MyClass(param.Parameterized):
    value = param.Number(default=10)

obj = MyClass()

@pn.depends(obj.param.value)
def dependent_func(value):
    return value * 2

result = dependent_func(obj.value)
"""
        namespace = execute_in_module(code, "test_depends_decorator")
        assert namespace["result"] == 20

    def test_closure_variables(self):
        """Test that closures work correctly."""
        code = """def make_multiplier(factor):
    def multiply(x):
        return x * factor
    return multiply

times_three = make_multiplier(3)
result = times_three(7)
"""
        namespace = execute_in_module(code, "test_closures")
        assert namespace["result"] == 21

    def test_global_keyword(self):
        """Test that global keyword works in functions."""
        code = """counter = 0

def increment():
    global counter
    counter += 1
    return counter

result1 = increment()
result2 = increment()
"""
        namespace = execute_in_module(code, "test_global_keyword")
        assert namespace["result1"] == 1
        assert namespace["result2"] == 2
        assert namespace["counter"] == 2


class TestValidateExtensionAvailability:
    """Tests for validate_extension_availability function."""

    def test_no_extensions_required(self):
        """Test code with no extension requirements passes."""
        code = "import panel as pn\\npn.extension()\\nx = 42"
        validate_extension_availability(code)  # Should not raise

    def test_extension_properly_declared_single(self):
        """Test code with properly declared extension passes."""
        code = """
import panel as pn
pn.extension('tabulator')
pn.widgets.Tabulator(df)
"""
        validate_extension_availability(code)  # Should not raise

    def test_extension_properly_declared_multiple(self):
        """Test code with multiple extensions declared together."""
        code = """
import panel as pn
pn.extension('tabulator', 'plotly')
import pandas as pd
import plotly.express as px
"""
        validate_extension_availability(code)  # Should not raise

    def test_extension_declared_multiple_calls(self):
        """Test extensions declared in separate calls."""
        code = """
import panel as pn
pn.extension('tabulator')
pn.extension('plotly')
import pandas as pd
import plotly.express as px
"""
        validate_extension_availability(code)  # Should not raise

    def test_missing_extension_raises_error(self):
        """Test missing extension raises ExtensionError."""
        code = """
import panel as pn
pn.extension()
import pandas as pd
df = pd.DataFrame()
pn.widgets.Tabulator(df)
"""
        with pytest.raises(ExtensionError, match="tabulator"):
            validate_extension_availability(code)

    def test_missing_multiple_extensions(self):
        """Test error when multiple extensions are missing."""
        code = """
import panel as pn
pn.extension()
import pandas as pd
import plotly.express as px
pn.widgets.Tabulator(df)
"""
        with pytest.raises(ExtensionError) as exc_info:
            validate_extension_availability(code)

        # Check that both extensions are mentioned
        error_msg = str(exc_info.value)
        assert "plotly" in error_msg and "tabulator" in error_msg

    def test_partial_missing(self):
        """Test error when one of multiple extensions is missing."""
        code = """
import panel as pn
pn.extension('plotly')
import pandas as pd
import plotly.express as px
pn.widgets.Tabulator(df)
"""
        with pytest.raises(ExtensionError, match="tabulator"):
            validate_extension_availability(code)

    def test_double_quotes(self):
        """Test extension declarations with double quotes."""
        code = """
import panel as pn
pn.extension("tabulator")
pn.widgets.Tabulator(df)
"""
        validate_extension_availability(code)  # Should not raise

    def test_mixed_quotes(self):
        """Test mixed quote styles."""
        code = """
import panel as pn
pn.extension("tabulator", 'plotly')
import pandas as pd
import plotly.express as px
"""
        validate_extension_availability(code)  # Should not raise

    def test_panel_alias(self):
        """Test validation with panel.extension() calls."""
        code = """
import panel
panel.extension('tabulator')
panel.widgets.Tabulator(df)
"""
        validate_extension_availability(code)  # Should not raise

    def test_error_message_format(self):
        """Test error message contains helpful suggestion."""
        code = """
import panel as pn
pn.extension()
pn.widgets.Tabulator(df)
"""
        with pytest.raises(ExtensionError) as exc_info:
            validate_extension_availability(code)

        error_msg = str(exc_info.value)
        assert "pn.extension('tabulator')" in error_msg
        assert "Required Panel extension(s) not loaded" in error_msg


class TestValidationDocumentIsolation:
    """Runtime validation must not reach into a live session's document (issue #44).

    ``validate_code`` executes the snippet in a worker thread while the Panel
    server may be rendering a ``/view`` session on the main thread. Bokeh
    resolves ``curdoc()`` from process-global state rather than thread-local
    state, so without isolation that worker sees the live session's document.
    ``.servable()`` then writes to it (title, roots) from a thread holding none
    of the session's locks, and Bokeh rejects the change with "_pending_writes
    should be non-None when we have a document lock".
    """

    def test_validation_thread_does_not_see_the_live_session_document(self):
        live = Document()
        # Panel only hands back a document that looks served, which is exactly
        # the case that makes .servable() write to it.
        live._session_context = lambda: object()
        pn.state.cache.pop("pls_seen_doc", None)

        # patch_curdoc is how Bokeh publishes the rendering session's document.
        # It is a process-global stack, so the worker thread below sees it too.
        code = "import panel as pn\npn.state.cache['pls_seen_doc'] = pn.state.curdoc"
        with patch_curdoc(live), concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            error = executor.submit(_run_execution, code).result(timeout=30)

        assert error == ""
        assert pn.state.cache["pls_seen_doc"] is not live

    def test_isolation_does_not_leak_into_other_threads(self):
        """The isolating ContextVar must stay inside the worker thread."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(_run_execution, "x = 1").result(timeout=30)

        assert state._curdoc.get() is None
