"""Check naming, file size and function documentation in the scheduler package and tests."""

import ast
import re
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[2]
SOURCE_FILES = sorted(
    path for folder in ("src", "tests") for path in (SERVICE_ROOT / folder).rglob("*.py")
)


@pytest.mark.parametrize("path", SOURCE_FILES, ids=[path.name for path in SOURCE_FILES])
def test_source_conventions(path):
    """Check structural conventions without guessing the meaning of an English verb.

    :param path: Python module under the scheduler source or test directory.
    :returns: None.
    :raises AssertionError: A module, declaration or docstring violates a convention.
    :raises SyntaxError: The module cannot be parsed.
    :raises OSError: The source file cannot be read.
    """
    source = path.read_text(encoding="utf-8")
    assert len(source.splitlines()) <= 300, path
    assert "_" in path.stem.strip("_"), path
    tree = ast.parse(source, filename=str(path))
    assert ast.get_docstring(tree), path
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.TypeAlias)):
            name = node.name if isinstance(node, ast.ClassDef) else node.name.id
            assert re.search(r"[a-z][A-Z]", name), name
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("__"):
            assert "_" in node.name.strip("_"), node.name
        doc = ast.get_docstring(node) or ""
        assert ":returns:" in doc or ":yields:" in doc, node.name
        args = node.args
        for param in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
            if param and param.arg not in {"self", "cls"}:
                assert f":param {param.arg}:" in doc, (node.name, param.arg)
        for statement in ast.walk(node):
            if isinstance(statement, ast.Raise) and isinstance(statement.exc, ast.Call):
                error = ast.unparse(statement.exc.func)
                assert f":raises {error}:" in doc, (node.name, error)
