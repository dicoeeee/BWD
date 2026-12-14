"""Model pytest plugin imports without executing conftests or loading plugins."""

import ast
from collections.abc import Iterator


def registrations(tree: ast.Module, path: str) -> Iterator[str]:
    """Only literal, unconditional declarations establish a bounded fixture scope."""
    declarations = [
        n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "pytest_plugins"
    ]
    error = ValueError(f"dynamic pytest_plugins in {path}")
    if any(
        isinstance(n, ast.alias) and (n.asname or n.name) == "pytest_plugins"
        for n in ast.walk(tree)
    ):
        raise error
    if not declarations:
        return
    if len(declarations) != 1:
        raise error
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and stmt.targets == declarations:
            value = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.target is declarations[0] and stmt.value:
            value = stmt.value
        else:
            continue
        sequence = isinstance(value, (ast.Tuple, ast.List))
        items = value.elts if isinstance(value, (ast.Tuple, ast.List)) else [value]
        for item in items:
            if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                raise error
            for module in [item.value] if sequence else item.value.split(","):
                if not all(part.isidentifier() for part in module.strip().split(".")):
                    raise error
                yield module.strip()
        return
    raise error
