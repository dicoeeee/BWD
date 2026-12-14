"""Index production code, unpackaged pytest helpers and scripts in one grimp graph."""

import ast
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import grimp

from .changes import Diff
from .plugins import registrations

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
REFLECTION = {
    "getattr",
    "setattr",
    "delattr",
    "hasattr",
    "vars",
    "globals",
    "locals",
    "exec",
    "eval",
    "__import__",
    "import_module",
    "getfixturevalue",
}


def module(path: str) -> str:
    stem = path.removeprefix("backend/src/").removeprefix("backend/")
    return stem.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def dynamic(tree: ast.AST) -> bool:
    if any(
        isinstance(n, ast.Name)
        and n.id in REFLECTION
        or isinstance(n, ast.Attribute)
        and n.attr in REFLECTION
        or isinstance(n, ast.alias)
        and n.name in REFLECTION
        for n in ast.walk(tree)
    ):
        return True
    indirect = {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and isinstance(n.value, (ast.Subscript, ast.IfExp)):
            indirect.update(t.id for t in n.targets if isinstance(t, ast.Name))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, (ast.Subscript, ast.Call)):
                return True
            if isinstance(node.func, ast.Name) and node.func.id in indirect:
                return True
        if isinstance(node, ast.Attribute) and node.attr in {"__dict__", "__getattribute__"}:
            return True
    return False


def bound_names(tree: ast.Module) -> Counter[str]:
    names: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, DEFINITIONS):
            names[node.name] += 1
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            names[node.id] += 1
        elif isinstance(node, ast.arg):
            names[node.arg] += 1
        elif isinstance(node, ast.alias):
            names[node.asname or node.name.split(".")[0]] += 1
    return names


def unambiguous(tree: ast.Module, symbol: str) -> bool:
    return bound_names(tree)[symbol] == 1 and not any(
        isinstance(n, ast.alias)
        and n.name == "*"
        or isinstance(n, DEFINITIONS)
        and n.name in {"__getattr__", "__getattribute__"}
        for n in ast.walk(tree)
    )


def symbols(diff: Diff, path: str, old: ast.Module, new: ast.Module) -> list[str]:
    """A zero-width half of a hunk never implicates an adjacent definition."""
    names: set[str] = set()
    for tree, ranges in zip((old, new), diff.lines(path), strict=True):
        for lines in ranges:
            for node in tree.body:
                if not isinstance(node, DEFINITIONS):
                    continue
                if lines.start < node.lineno or lines[-1] > (node.end_lineno or node.lineno):
                    continue
                if (
                    not unambiguous(tree, node.name)
                    or dynamic(node)
                    or any(
                        isinstance(child, DEFINITIONS)
                        and child.decorator_list
                        or isinstance(child, ast.ClassDef)
                        and child.keywords
                        for child in ast.walk(node)
                    )
                ):
                    return []
                names.add(node.name)
                break
            else:
                return []
    # Another local definition, registry or assignment can expose the changed behavior.
    for tree in (old, new):
        if any(
            isinstance(n, ast.Name) and n.id in {"globals", "locals", "vars"}
            for n in ast.walk(tree)
        ):
            return []
        for stmt in tree.body:
            if any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(stmt)):
                return []
    return sorted(names)


@dataclass(frozen=True)
class Binding:
    symbol: str | None  # None represents import of a module object
    local: str
    top_level: bool


def imports(tree: ast.Module, package: str) -> Iterator[tuple[str, Binding]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                yield item.name, Binding(None, item.asname or item.name, node in tree.body)
        if isinstance(node, ast.ImportFrom):
            owner = node.module or ""
            if node.level:
                prefix = package.split(".")
                if node.level > len(prefix):
                    raise ValueError(f"unbounded relative import from {package}")
                owner = ".".join(prefix[: len(prefix) + 1 - node.level] + [owner]).rstrip(".")
            for item in node.names:
                yield owner, Binding(item.name, item.asname or item.name, node in tree.body)


def attribute(node: ast.expr) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else ""


class Graph:
    def __init__(self, files: dict[str, ast.Module]):
        self.warnings: list[str] = []
        self.opaque: set[str] = set()
        self.files = files
        self.paths = {module(p): p for p in files}
        if len(self.paths) != len(files):
            raise ValueError("ambiguous module paths")
        self.graph = grimp.ImportGraph()
        self.edges: dict[tuple[str, str], list[Binding]] = defaultdict(list)
        aliases: dict[str, set[str]] = defaultdict(set)
        for name in self.paths:
            self.graph.add_module(name)
            if name.startswith(("tests.", "scripts.")):
                aliases[name.split(".", 1)[1]].add(name)
                aliases[name.split(".")[-1]].add(name)
        for name, path in self.paths.items():
            tree = files[path]
            opaque = {"__import__", "import_module", "exec", "eval"}
            opaque.update(
                n.asname
                for n in ast.walk(tree)
                if isinstance(n, ast.alias) and n.asname and n.name in opaque
            )
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and attribute(node.func).split(".")[-1] in opaque:
                    self.opaque.add(name)
                    self.warnings.append(
                        f"ANALYSIS_FAILED unbounded dynamic import or execution in {path}"
                    )
            if path.startswith("backend/tests/"):
                try:
                    plugins = list(registrations(tree, path))
                except ValueError as exc:
                    self.warnings.append(f"ANALYSIS_FAILED {exc}")
                    plugins = []
                for plugin in plugins:
                    providers = ({plugin} | aliases[plugin]) & self.paths.keys()
                    if not providers:
                        self.warnings.append(
                            f"ANALYSIS_FAILED unresolved pytest_plugins {plugin} in {path}"
                        )
                    for provider in providers:
                        self.link(name, provider, Binding("*", "*", False))
            package = name if path.endswith("/__init__.py") else name.rpartition(".")[0]
            for owner, binding in imports(tree, package):
                for dep in {owner, *aliases[owner]}:
                    child = f"{dep}.{binding.symbol}"
                    if binding.symbol and child in self.paths:
                        self.link(name, child, Binding(None, binding.local, binding.top_level))
                    if dep in self.paths:
                        self.link(name, dep, binding)
                    # Importing a submodule executes each package initializer.
                    while "." in dep:
                        dep = dep.rpartition(".")[0]
                        if dep in self.paths:
                            self.link(name, dep, Binding("*", "*", False))

    def link(self, name: str, owner: str, binding: Binding) -> None:
        if name != owner:
            self.graph.add_import(importer=name, imported=owner)
            self.edges[owner, name].append(binding)

    def consumers(self, name: str) -> list[str]:
        return sorted(self.graph.find_modules_that_directly_import(name))

    def follow(self, name: str, target: str, symbol: str) -> set[str]:
        """Empty set proves independence. '*' propagates module scope irreversibly."""
        if symbol == "*" or name in self.opaque or target in self.opaque:
            return {"*"}
        tree = self.files[self.paths[target]]
        result = set()
        for binding in self.edges[name, target]:
            key, local = binding.symbol, binding.local
            if key == "*" or not unambiguous(tree, local.split(".")[0]):
                return {"*"}
            if key is not None:
                if key != symbol:
                    continue
                # A string lookup may invoke the imported object without an ast.Name load.
                # Only a demonstrably static importer can forward a symbol as an alias.
                if (
                    not binding.top_level
                    or dynamic(tree)
                    or any(isinstance(n, ast.Name) and n.id == local for n in ast.walk(tree))
                ):
                    return {"*"}
                result.add(local)  # explicit, unique re-export
                continue
            # A module object can be fetched by its binding name without an
            # explicit load. Otherwise check every use of that exact object
            # below, including getattr, dispatch tables and escapes.
            if any(
                isinstance(n, (ast.Name, ast.alias, ast.Attribute))
                and (
                    n.id
                    if isinstance(n, ast.Name)
                    else n.name
                    if isinstance(n, ast.alias)
                    else n.attr
                )
                in {"globals", "locals", "vars"}
                for n in ast.walk(tree)
            ):
                return {"*"}
            # A module used anywhere except as a known attribute owner escapes.
            parents = {child: n for n in ast.walk(tree) for child in ast.iter_child_nodes(n)}
            for ref, parent in parents.items():
                if isinstance(ref, ast.Name) and ref.id == local.split(".")[0]:
                    expr: ast.expr = ref
                    while attribute(expr) != local and isinstance(parent, ast.Attribute):
                        expr = parent
                        parent = parents[expr]
                    if (
                        attribute(expr) != local
                        or not isinstance(parent, ast.Attribute)
                        or parent.attr in {symbol, "__dict__", "__getattribute__"}
                    ):
                        return {"*"}
            # A module alias can itself be imported from the consumer.
            if any(
                b.symbol in {None, "*", local}
                for importer in self.consumers(target)
                for b in self.edges[target, importer]
            ):
                return {"*"}
            if not any(isinstance(n, ast.Name) and n.id == local for n in parents):
                return {"*"}
        return result

    def test_scope(self, name: str) -> str:
        path = self.paths[name].removeprefix("backend/")
        if Path(path).name in {"conftest.py", "__init__.py"}:
            return str(Path(path).parent) + "/"
        return path + "::"
