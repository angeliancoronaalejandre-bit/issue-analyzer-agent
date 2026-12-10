"""A quick static check for Python edits, using only the standard library.

Catches the two mistakes that break a fix before any test runs:
  1. Syntax errors.
  2. Names that are used but never defined or imported anywhere in the file
     (e.g. using `itemgetter` without `from operator import itemgetter`).

It is module-wide and deliberately simple: a name counts as defined if it is bound
anywhere in the file, so it never flags correct code just because of scoping. That
means it can miss some scoping mistakes, but false alarms are rare.

Only problems that an edit INTRODUCES are reported (see new_problems), so existing
quirks in a project never block a fix.
"""

import ast
import builtins

# Names Python provides in every module without importing them.
MODULE_NAMES = {"__name__", "__file__", "__doc__", "__spec__", "__loader__", "__package__",
                "__builtins__", "__path__", "__annotations__", "__dict__", "__module__",
                "__qualname__", "__class__", "__debug__", "WindowsError", "reveal_type"}
KNOWN = set(dir(builtins)) | MODULE_NAMES


def _bound_names(tree: ast.AST) -> set[str]:
    """Every name that gets a value anywhere in the file."""
    bound = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, ast.alias):
            pass
        # match statements (3.10+)
        elif type(node).__name__ in ("MatchAs", "MatchStar") and getattr(node, "name", None):
            bound.add(node.name)
        elif type(node).__name__ == "MatchMapping" and getattr(node, "rest", None):
            bound.add(node.rest)
        # type parameters (3.12+): def f[T](...), class C[T]: ...
        elif type(node).__name__ in ("TypeVar", "ParamSpec", "TypeVarTuple"):
            bound.add(node.name)
        elif type(node).__name__ == "TypeAlias":
            bound.add(node.name.id)
    return bound


def check_python(source: str, filename: str = "<file>") -> list[str]:
    """Return a list of problems found in the source (empty list = looks fine)."""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as e:
        return [f"{filename}:{e.lineno}: syntax error: {e.msg}"]

    # `from x import *` makes undefined names impossible to know: don't guess.
    if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree)):
        return []

    bound = _bound_names(tree)
    problems, seen = [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            name = node.id
            if name not in bound and name not in KNOWN and name not in seen:
                seen.add(name)
                problems.append(f"{filename}:{node.lineno}: undefined name '{name}' "
                                f"(used but never defined or imported in this file)")
    return problems


def _key(problem: str) -> str:
    """Compare problems without line numbers, which shift when code is edited."""
    parts = problem.split(":", 2)
    return parts[2] if len(parts) == 3 else problem


def new_problems(old_source: str, new_source: str, filename: str) -> list[str]:
    """Problems in the edited file that were not already in the original."""
    before = {_key(p) for p in check_python(old_source, filename)}
    return [p for p in check_python(new_source, filename) if _key(p) not in before]
