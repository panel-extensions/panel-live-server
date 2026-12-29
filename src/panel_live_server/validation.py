"""Code validation pipeline for panel-live-server.

Provides four static validation layers that run before code is stored:

- Layer 1  ``ast_check``       — syntax via ``ast.parse()``
- Layer 2  ``ruff_check``      — security rules via ``ruff`` (raises ``SecurityError``)
- Layer 3  ``check_packages``  — all imports are installed
- Formatting  ``ruff_format``  — autoformat via ``ruff format``

Runtime execution (Layer 5) lives in ``utils.validate_code``.
"""

import ast
import importlib.machinery
import importlib.util
import json
import logging
import os
import subprocess
import sys

from fastmcp.exceptions import ToolError

logger = logging.getLogger(__name__)

_RUFF_TIMEOUT_SECONDS = 5

_RUFF_SELECT = "F821,S102,S103,S104,S108,S113,S202,S301,S302,S306,S307,S310,S323,S501,S506,S602,S605,S608"

# Import name → PyPI install name.
# Key   = top-level name used in `import <key>` or `from <key> import ...`
# Value = the package name to show in error messages / pip install instructions.
IMPORT_TO_PACKAGE: dict[str, str] = {
    "PIL": "Pillow",
    "sklearn": "scikit-learn",
    "cv2": "opencv-python",
    "skimage": "scikit-image",
    "bs4": "beautifulsoup4",
    "yaml": "PyYAML",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "gi": "PyGObject",
    "wx": "wxPython",
    "Crypto": "pycryptodome",
    "OpenSSL": "pyOpenSSL",
    "usb": "pyusb",
    "serial": "pyserial",
    "magic": "python-magic",
    "attr": "attrs",
}


class ValidationError(ToolError):
    """Raised by show() when code fails a non-security validation check.

    Covers syntax errors, missing packages, and missing Panel extension declarations.
    The message always begins with the layer name in brackets, e.g.
    ``[syntax] invalid syntax`` so the LLM can identify the failing check at a glance.
    """


class SecurityError(ToolError):
    """Raised by show() when code contains a security violation.

    Given a special class (separate from ValidationError) to signal seriousness —
    security violations are never auto-fixable and should not be retried without
    a substantive code rewrite. Particularly relevant in enterprise contexts where
    security policy enforcement is audited.
    """


# Imports that are categorically blocked regardless of how they are used.
# These modules enable deserialization, low-level system access, or network
# operations that have no place in a visualization snippet.
BLOCKED_IMPORTS: frozenset[str] = frozenset(
    {
        "pickle",
        "marshal",
        "shelve",
        "subprocess",
        "multiprocessing",
        "threading",
        "socket",
        "ctypes",
        "ftplib",
        "smtplib",
        "telnetlib",
        "webbrowser",
        "xmlrpc",
    }
)

# Comma-separated module names removed from BLOCKED_IMPORTS, e.g.
# ``PANEL_LIVE_SERVER_ALLOW_IMPORTS=subprocess``. Opt-in for trusted local use.
# The list keeps snippets tidy rather than sandboxing them: ``importlib`` or
# ``__import__`` reach any module whatever it says.
ALLOW_IMPORTS_ENV = "PANEL_LIVE_SERVER_ALLOW_IMPORTS"


def blocked_imports() -> frozenset[str]:
    """Return BLOCKED_IMPORTS minus any modules allowed via the env var.

    Read at call time so the setting can change without a restart.

    Examples
    --------
    >>> "pickle" in blocked_imports()
    True
    """
    allowed = {m.strip() for m in os.environ.get(ALLOW_IMPORTS_ENV, "").split(",") if m.strip()}
    return BLOCKED_IMPORTS - allowed


def ast_check(code: str) -> str | None:
    r"""Return an error string if *code* has a syntax error, else ``None``.

    Parameters
    ----------
    code : str
        Python source to check.

    Returns
    -------
    str | None
        Human-readable error with line/col info, or ``None`` if syntax is valid.

    Examples
    --------
    >>> ast_check("x = 1")
    >>> ast_check("if True")
    'expected \':\' (line 1, col 8)'
    """
    try:
        ast.parse(code)
    except SyntaxError as exc:
        return f"{exc.msg} (line {exc.lineno}, col {exc.offset})"
    return None


def has_servable_call(code: str) -> bool:
    """Look for a .servable(...) call in syntactically valid source, ignoring comments and strings."""
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "servable" for node in ast.walk(ast.parse(code)))


def ruff_check(code: str) -> None:
    """Run import blocklist and ruff security checks on *code*.

    First performs a fast AST-based blocked-import scan (does not depend on
    ruff being installed), then runs ruff for deeper static analysis.

    Raises ``SecurityError`` if any violations are found.
    Returns ``None`` silently if the code is clean or ruff is not installed.

    Parameters
    ----------
    code : str
        Python source to check.

    Raises
    ------
    SecurityError
        If a blocked import is found or ruff reports any violations.

    Examples
    --------
    >>> ruff_check("x = 1")
    >>> ruff_check("import pickle")  # doctest: +SKIP
    SecurityError: ...
    """
    # --- AST blocked-import scan (always runs, no ruff dependency) -----------
    blocked = blocked_imports()
    try:
        tree = ast.parse(code)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in blocked:
                        raise SecurityError(f"line {node.lineno}: import '{alias.name}' is not allowed in visualization code.")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in blocked:
                    raise SecurityError(f"line {node.lineno}: 'from {node.module} import ...' is not allowed in visualization code.")
    except SecurityError:
        raise
    except SyntaxError:
        pass  # Layer 1 handles syntax errors

    # --- ruff static analysis -------------------------------------------------
    try:
        result = subprocess.run(  # noqa: S603
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--select",
                _RUFF_SELECT,
                "--no-fix",
                "--output-format",
                "json",
                "--stdin-filename",
                "snippet.py",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            input=code,
            timeout=_RUFF_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        logger.warning("ruff not found — security check skipped")
        return
    except subprocess.TimeoutExpired:
        logger.warning("ruff timed out after %ss — security check skipped", _RUFF_TIMEOUT_SECONDS)
        return

    if "No module named ruff" in (result.stderr or ""):
        logger.warning("ruff not found — security check skipped")
        return

    if result.returncode == 0 or not result.stdout.strip():
        return

    try:
        diagnostics: list[dict] = json.loads(result.stdout)
    except json.JSONDecodeError:
        return

    errors: list[str] = []
    for diag in diagnostics:
        loc = diag.get("location", {})
        errors.append(f"line {loc.get('row', '?')}: {diag.get('message', '')}")

    if errors:
        raise SecurityError("\n".join(errors))


def check_packages(code: str) -> str | None:
    r"""Check that all packages imported by *code* are installed.

    Parses imports via AST and calls ``importlib.util.find_spec()`` for each
    top-level module name. Stdlib modules are skipped, and so are modules found
    in folders the code itself adds with ``sys.path.insert``/``append`` (local
    source). Returns an error string for the first missing package, or ``None``
    if everything is available.

    Parameters
    ----------
    code : str
        Python source to analyse.

    Returns
    -------
    str | None
        Error string with install hint, or ``None`` if all packages are available.

    Examples
    --------
    >>> check_packages("import os\\nimport json") is None
    True
    >>> check_packages("import numpy") is None  # doctest: +SKIP
    True
    >>> "HoloViz" in (check_packages("import _totally_fake_pkg_xyz") or "")
    True
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None  # Layer 1 handles syntax errors

    stdlib: frozenset[str] = frozenset(sys.stdlib_module_names)

    top_level: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level.add(node.module.split(".")[0])

    added_paths = _sys_path_additions(tree)
    for import_name in sorted(top_level):
        if import_name in stdlib:
            continue
        if importlib.util.find_spec(import_name) is None:
            # Local source the code makes importable itself, e.g. sys.path.insert(0, "repo/src")
            # PathFinder searches only the folders given, so an empty list finds nothing
            if importlib.machinery.PathFinder.find_spec(import_name, added_paths) is not None:
                continue
            package_name = IMPORT_TO_PACKAGE.get(import_name, import_name)
            return (
                f"Package '{package_name}' is not installed in this environment, nor in any folder the code "
                f"adds to sys.path. Do NOT attempt to install packages. If '{import_name}' is local source "
                f"code, add its folder before importing it: sys.path.insert(0, '/path/to/folder'). Otherwise "
                f"rewrite the code using a HoloViz package (hvPlot, HoloViews, Panel) "
                f"or another well-known installed library."
            )

    return None


def _sys_path_additions(tree: ast.AST) -> list[str]:
    """Return the literal folders the code adds to the import path.

    Covers ``sys.path.insert(i, "...")`` and ``sys.path.append("...")``, so a
    module imported from one of them is not reported as missing.
    """
    paths = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("insert", "append")
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "path"
            and isinstance(node.func.value.value, ast.Name)
            and node.func.value.value.id == "sys"
        ):
            continue
        arg = node.args[-1] if node.args else None
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            paths.append(os.path.expanduser(arg.value))
    return paths


def ruff_format(code: str) -> str:
    r"""Autoformat *code* via ``ruff format`` and return the result.

    Returns *code* unchanged if ruff is not installed or formatting fails.

    Parameters
    ----------
    code : str
        Python source to format.

    Returns
    -------
    str
        Formatted source, or original source on failure.

    Examples
    --------
    >>> ruff_format("x=1+2") == "x = 1 + 2\\n"  # doctest: +SKIP
    True
    """
    try:
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "ruff", "format", "--stdin-filename", "snippet.py", "-"],  # noqa: S603 S607
            capture_output=True,
            text=True,
            encoding="utf-8",
            input=code,
            timeout=_RUFF_TIMEOUT_SECONDS,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return code
    return result.stdout if result.returncode == 0 else code
