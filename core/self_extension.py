"""Validate and store self-generated plugin candidates without executing them."""

from __future__ import annotations

import ast
import re
from pathlib import Path

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
_FORBIDDEN_IMPORTS = frozenset({"subprocess", "ctypes", "multiprocessing", "pty"})
_FORBIDDEN_CALLS = frozenset({"eval", "exec", "compile", "__import__"})
_FORBIDDEN_ATTRIBUTES = frozenset(
    {
        "os.system",
        "os.popen",
        "os.execv",
        "os.execve",
        "os.remove",
        "os.rmdir",
        "os.unlink",
        "shutil.rmtree",
        "subprocess.Popen",
        "subprocess.run",
        "subprocess.call",
        "subprocess.check_output",
    }
)
_MIN_SOURCE = 60
_MAX_SOURCE = 20_000


def validate_plugin_source(source: str) -> list[str]:
    """Return a list of problems with ``source``; empty means acceptable."""
    errors: list[str] = []
    if not source or not source.strip():
        return ["the source is empty"]
    if len(source) < _MIN_SOURCE:
        errors.append("the source is too short to be a real plugin")
    if len(source) > _MAX_SOURCE:
        errors.append(f"the source exceeds {_MAX_SOURCE} characters")
    try:
        tree = ast.parse(source, filename="<candidate>")
    except SyntaxError as exc:
        return [f"syntax error: {exc.msg} (line {exc.lineno})"]

    has_plugin_class = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            roots = _import_roots(node)
            forbidden = roots & _FORBIDDEN_IMPORTS
            if forbidden:
                errors.append("forbidden import: " + ", ".join(sorted(forbidden)))
        elif isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name in _FORBIDDEN_CALLS:
                errors.append(f"forbidden call: {name}")
            if name in _FORBIDDEN_ATTRIBUTES:
                errors.append(f"forbidden call: {name}")
        elif isinstance(node, ast.ClassDef):
            for base in node.bases:
                base_name = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")
                if base_name == "BasePlugin":
                    has_plugin_class = True
        elif isinstance(node, ast.Attribute):
            dotted = _call_name(node)
            if dotted in _FORBIDDEN_ATTRIBUTES:
                errors.append(f"forbidden attribute: {dotted}")
    if not has_plugin_class:
        errors.append("the source must define a class that inherits from BasePlugin")
    return errors


def write_candidate(directory: Path, name: str, source: str) -> Path:
    """Validate ``source`` and write it to ``directory/<name>.py``."""
    cleaned = name.strip().lower()
    if not _NAME_PATTERN.match(cleaned):
        raise ValueError("name must match ^[a-z][a-z0-9_]{2,40}$")
    errors = validate_plugin_source(source)
    if errors:
        raise ValueError("invalid plugin: " + "; ".join(errors))
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{cleaned}.py"
    if target.exists():
        raise ValueError(f"{target} already exists; choose another name")
    target.write_text(source, encoding="utf-8")
    return target


def _import_roots(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    if isinstance(node, ast.ImportFrom) and node.module:
        return {node.module.split(".")[0]}
    return set()


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""
