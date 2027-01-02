"""Utilities for inferring required packages and Panel extensions from code."""

import ast
import concurrent.futures
import importlib.util
import logging
import os
import sys
import traceback
import types
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_EXECUTION_TIMEOUT = 30  # seconds

# Keep os.add_dll_directory handles alive for process lifetime on Windows.
_DLL_DIR_HANDLES: dict[str, Any] = {}

# Check for pandas availability once at module level
_PANDAS_AVAILABLE = importlib.util.find_spec("pandas") is not None


def prepend_env_dll_paths(env: dict[str, str]) -> dict[str, str]:
    """Prepend conda/pixi environment DLL directories to ``env["PATH"]``.

    On Windows, compiled extensions such as numpy require
    ``<env>/Library/bin`` and ``<env>/DLLs`` to be on PATH so Windows can
    locate the native DLLs at import time.  These entries are added
    automatically when a shell activates the environment (e.g. via
    ``conda activate`` or ``pixi run``), but external launchers such as
    MCP clients typically do not activate the environment.

    This function is idempotent: if the entries are already present in
    ``env["PATH"]`` they are not duplicated.

    It operates on any ``str → str`` mapping so it can patch both
    ``os.environ`` (for the current process) and a freshly copied dict
    (for a subprocess ``env=`` argument).

    Parameters
    ----------
    env : dict[str, str]
        Environment mapping to update in-place.  Normally ``os.environ``
        or a copy of it.

    Returns
    -------
    dict[str, str]
        The same *env* mapping, updated in-place (returned for convenience).
    """
    if sys.platform != "win32":
        return env

    # Assumes conda/pixi layout where python.exe is at the environment root.
    env_root = Path(sys.executable).resolve().parent
    candidate_dirs = [
        env_root,
        env_root / "Scripts",
        env_root / "Library" / "bin",
        env_root / "DLLs",
    ]

    existing_path = env.get("PATH", "")
    existing_entries: set[str] = set(existing_path.split(os.pathsep)) if existing_path else set()

    new_prefixes = [str(d) for d in candidate_dirs if d.exists() and str(d) not in existing_entries]
    if new_prefixes:
        env["PATH"] = os.pathsep.join(new_prefixes + ([existing_path] if existing_path else []))

    # Python 3.8+ explicit DLL search path (independent of PATH).
    add_dll = getattr(os, "add_dll_directory", None)
    if add_dll is not None:
        for d in candidate_dirs:
            resolved = str(d.resolve())
            if d.exists() and resolved not in _DLL_DIR_HANDLES:
                try:
                    _DLL_DIR_HANDLES[resolved] = add_dll(str(d))
                except OSError:
                    pass

    return env


def find_extensions(code: str, namespace: dict[str, Any] | None = None) -> list[str]:
    """Infer Panel extensions required for code execution.

    Maps common packages/types to their Panel extensions:
    - pandas DataFrame/Series -> "tabulator"
    - plotly figures -> "plotly"
    - bokeh models -> (none, default)
    - matplotlib figures -> (none, uses pngpane)
    - altair charts -> "vega"
    - deck.gl -> "deckgl"

    Parameters
    ----------
    code : str
        Python code to analyze
    namespace : dict[str, Any] | None
        Namespace from code execution (optional)

    Returns
    -------
    list[str]
        List of required Panel extension names
    """
    code = code.lower()
    extensions = []

    # Check imports in code
    if "plotly" in code:
        extensions.append("plotly")
    if "altair" in code or "vega" in code:
        extensions.append("vega")
    if "pydeck" in code or "deck" in code:
        extensions.append("deckgl")
    if "tabulator" in code:
        extensions.append("tabulator")
    if "echarts" in code:
        extensions.append("echarts")
    if "ipywidgets" in code:
        extensions.append("ipywidgets")
    if "perspective" in code:
        extensions.append("perspective")
    if "terminal" in code or "textual" in code:
        extensions.append("terminal")
    if "vtk" in code:
        extensions.append("vtk")
    if "vizzu" in code:
        extensions.append("vizzu")

    return list(set(extensions))


class ExtensionError(Exception):
    """Custom exception for missing Panel extensions."""


def _extract_extension_calls(code: str) -> set[str]:
    """Extract extension names from pn.extension() or panel.extension() calls using AST.

    Parameters
    ----------
    code : str
        Python code to analyze

    Returns
    -------
    set[str]
        Set of declared extension names
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()

    declared = set()

    for node in ast.walk(tree):
        # Look for: pn.extension(...) or panel.extension(...)
        if isinstance(node, ast.Call):
            # Check if it's a .extension() call
            if isinstance(node.func, ast.Attribute) and node.func.attr == "extension":
                # Check if called on 'pn' or 'panel'
                if isinstance(node.func.value, ast.Name) and node.func.value.id in ("pn", "panel"):
                    # Extract string arguments
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            declared.add(arg.value)

    return declared


def validate_extension_availability(code: str) -> None:
    """Validate that required Panel Javascript extensions are loaded in the code.

    Parameters
    ----------
    code : str
        Python code to analyze

    Raises
    ------
    ExtensionError
        If a required extension is not loaded.

    # Example
    --------

    # This code will raise an ExtensionError because 'tabulator' extension is not available:

    code = '''
    import pandas as pd
    import panel as pn
    pn.extension()

    df = pd.DataFrame({'A': [1, 2], 'B': [3, 4]})
    pn.widgets.Tabulator(df).servable()
    '''

    validate_extension_availability(code)

    # This code will pass as 'tabulator' extension is included:

    code = '''
    import pandas as pd
    import panel as pn
    pn.extension('tabulator')
    df = pd.DataFrame({'A': [1, 2], 'B': [3, 4]})
    pn.widgets.Tabulator(df).servable()
    '''

    validate_extension_availability(code)

    # Note
    -----

    pn.extension("tabulator", "plotly")

    and

    pn.extension("tabulator")
    pn.extension("plotly")

    will both work correctly.
    """
    extensions = find_extensions(code)

    if not extensions:
        return  # No extensions required

    # Extract all declared extensions from pn.extension() calls
    declared = _extract_extension_calls(code)

    # Check if all required extensions are declared
    missing = set(extensions) - declared

    if missing:
        missing_sorted = sorted(missing)
        missing_args = ", ".join(f"'{ext}'" for ext in missing_sorted)
        missing_list = ", ".join(f"'{ext}'" for ext in missing_sorted)
        raise ExtensionError(f"Required Panel extension(s) not loaded: {missing_list}. Add pn.extension({missing_args}) to your code.")


def find_requirements(code: str) -> list[str]:
    """Find package requirements from code.

    Uses Panel's built-in find_requirements function to detect package dependencies.

    Parameters
    ----------
    code : str
        Python code to analyze

    Returns
    -------
    list[str]
        List of required package names
    """
    try:
        # noqa: this module must not import panel at module level. On Windows,
        # cli.py imports it to fix the DLL search path *before* any heavy import,
        # so panel's native extensions would fail to load if pulled in here.
        from panel.io.mime_render import find_requirements as panel_find_requirements  # noqa: PLC0415

        return panel_find_requirements(code)
    except (ImportError, AttributeError):
        # Fallback to simple AST-based parsing if panel function not available
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return []

        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module.split(".")[0])

        return list(imports)


def execute_in_module(
    code: str,
    module_name: str,
    *,
    cleanup: bool = True,
    initial_globals: dict[str, Any] | None = None,
) -> dict[str, Any]:
    r"""Execute Python code in a proper module namespace.

    Creates a types.ModuleType following Bokeh's pattern, registers it in
    sys.modules, executes code, and optionally cleans up. This ensures
    Panel decorators (@pn.cache, @pn.depends) and function references work
    properly by using module.__dict__ as a single namespace for both globals
    and locals.

    Parameters
    ----------
    code : str
        Python code to execute
    module_name : str
        Unique name for the module (should be a valid Python identifier)
    cleanup : bool, default=True
        Whether to remove module from sys.modules after execution.
        Set to False if you need to keep the module registered (e.g., for
        later eval calls), but remember to clean up manually.
    initial_globals : dict, optional
        Names to make available before executing the code.

    Returns
    -------
    dict[str, Any]
        The module's namespace (module.__dict__) after execution

    Raises
    ------
    Exception
        Any exception raised during code execution

    Notes
    -----
    This pattern is critical for Panel decorators and code that uses function
    introspection or cross-references. It follows Bokeh's CodeRunner pattern.

    Examples
    --------
    >>> namespace = execute_in_module(
    ...     "x = 1\ny = 2\nz = x + y",
    ...     "my_module"
    ... )
    >>> namespace['z']
    3
    """
    module = types.ModuleType(module_name)
    module.__dict__["__file__"] = f"<{module_name}>"
    if initial_globals:
        module.__dict__.update(initial_globals)
    sys.modules[module_name] = module

    try:
        exec(code, module.__dict__)
        return module.__dict__
    except Exception:
        if cleanup:
            sys.modules.pop(module_name, None)
        raise
    finally:
        if cleanup:
            sys.modules.pop(module_name, None)


def extract_last_expression(code: str) -> tuple[str, str]:
    """Extract the last expression from code for jupyter method.

    Parameters
    ----------
    code : str
        Python code

    Returns
    -------
    tuple[str, str]
        (statements_code, last_expression_code)
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ValueError(f"Syntax error in code: {e}") from e

    if not tree.body:
        return "", ""

    last_node = tree.body[-1]
    if not isinstance(last_node, ast.Expr):
        return code, ""

    # Split at the last node's own position, not at its line: in `print(a); a` the
    # `print(a)` is a statement on the same line. col_offset counts UTF-8 bytes.
    lines = code.split("\n")
    line = lines[last_node.lineno - 1]
    before = line.encode()[: last_node.col_offset].decode()
    statements = "\n".join([*lines[: last_node.lineno - 1], before]).rstrip().rstrip(";").rstrip()
    last_expr = ast.get_source_segment(code, last_node) or ""
    return statements, last_expr


def get_relative_view_url(id: str) -> str:
    """Generate a relative URL for viewing a visualization by ID.

    Parameters
    ----------
    id : str
        Visualization ID

    Returns
    -------
    str
        Relative URL to view the visualization
    """
    return f"./view?id={id}"


def _isolated_curdoc():
    """Pin this thread to a throwaway Bokeh document for the duration (issue #44).

    Bokeh resolves ``curdoc()`` from process-global state, not thread-local
    state, so a validation thread that asks for the current document while the
    server happens to be rendering a ``/view`` session gets *that session's*
    document back. ``.servable()`` then writes to it (``doc.title``, roots) from
    a thread holding none of the session's locks, and Bokeh rejects the change
    with "_pending_writes should be non-None when we have a document lock".

    Panel checks its own ``state._curdoc`` ContextVar before falling back to
    Bokeh's global, and a ContextVar set inside this thread is invisible to
    every other thread. Setting it to a fresh document therefore stops the
    fallback without disturbing a live session. The document has no
    ``session_context``, which is the condition ``.servable()`` requires before
    it writes anything, so it quietly becomes a no-op here.
    """
    # noqa on both: same reason as find_requirements above. This module is imported
    # by cli.py on Windows to fix the DLL search path before any heavy import, so
    # bokeh and panel must not be pulled in at module level.
    from bokeh.document import Document  # noqa: PLC0415
    from panel.io.state import set_curdoc  # noqa: PLC0415

    return set_curdoc(Document())


def _run_execution(code: str) -> str:
    """Execute *code* in an isolated module namespace. Returns error string or ``""``."""
    try:
        # Use a bokeh_app_ prefix so pn.state.served returns True during
        # validation, allowing ``if pn.state.served:`` blocks to be exercised.
        with _isolated_curdoc():
            execute_in_module(code, module_name="bokeh_app_validation", cleanup=True)
        return ""
    except Exception as e:
        tb = e.__traceback__.tb_next if e.__traceback__ is not None else None
        return "".join(traceback.format_exception(type(e), e, tb)).strip()


def validate_code(code: str) -> str:
    """Execute *code* in a thread with a timeout to catch runtime errors.

    Runs code in a separate thread so the caller is not blocked indefinitely
    by long-running or hanging code. The thread is a daemon — on timeout it
    continues running until the process exits (threads cannot be forcibly killed).

    Parameters
    ----------
    code : str
        Python code to validate as a string.

    Returns
    -------
    str
        Empty string if the code runs without error, otherwise the traceback
        or a timeout message.
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_run_execution, code)
        try:
            return future.result(timeout=_EXECUTION_TIMEOUT)
        except concurrent.futures.TimeoutError:
            logger.warning("Code execution timed out after %ss", _EXECUTION_TIMEOUT)
            return f"Code execution timed out after {_EXECUTION_TIMEOUT}s."
        except Exception as e:
            return f"Execution failed: {e}"
