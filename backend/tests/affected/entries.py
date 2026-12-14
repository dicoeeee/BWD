"""Detect registrations from syntax, independently of the test target table."""

import ast
from collections.abc import Iterator

from .graph import attribute

HTTP = {
    "get",
    "head",
    "post",
    "put",
    "delete",
    "patch",
    "options",
    "trace",
    "websocket",
    "route",
    "api_route",
    "websocket_route",
}
ADD = {"add_api_route", "add_route", "add_api_websocket_route", "add_websocket_route"}
TASK = {"task", "shared_task", "register_task"}


def argument(call: ast.expr, key: str, default: str) -> str:
    if isinstance(call, ast.Call):
        for kw in call.keywords:
            if kw.arg == key:
                if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    return kw.value.value
                return ast.unparse(kw.value)
    return default


def prefix_map(tree: ast.Module) -> dict[str, str]:
    prefixes = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and attribute(node.value.func).endswith("APIRouter")
        ):
            for target in node.targets:
                prefixes[attribute(target)] = argument(node.value, "prefix", "")
    return prefixes


# Non-registration decorators used by the application. Unresolved decorators in
# an entry module must not silently disappear just because their names are new.
ORDINARY = {
    "cache",
    "lru_cache",
    "cached_property",
    "asynccontextmanager",
    "contextmanager",
    "staticmethod",
    "classmethod",
    "property",
    "dataclass",
    "field_validator",
    "model_validator",
    "middleware",
    "exception_handler",
}


class Aliases:
    def __init__(self, tree: ast.Module):
        self.values: dict[str, list[ast.expr]] = {}
        self.imports: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.alias) and node.asname:
                self.imports[node.asname] = node.name
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    self.record(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value:
                self.record(node.target, node.value)

    def record(self, target: ast.expr, value: ast.expr) -> None:
        if key := attribute(target):
            self.values.setdefault(key, []).append(value)

    def resolve(self, expr: ast.expr) -> tuple[str, str, bool]:
        """Resolve simple assignment chains. Do not guess across dynamic owners or rebindings."""
        seen: set[str] = set()
        while (name := attribute(expr)) in self.values:
            options = self.values[name]
            if len(options) != 1 or name in seen or name in self.imports:
                return "", name, False
            seen.add(name)
            expr = options[0]
        owner, _, method = name.rpartition(".")
        return owner, self.imports.get(method, method), bool(name)


def unknown(node: ast.expr, default: str) -> str:
    return f"UNKNOWN {ast.unparse(node)} ({default})"


def entries(path: str, tree: ast.Module) -> Iterator[str]:
    if path.startswith("backend/tests/"):
        return
    prefixes = prefix_map(tree)
    decorators = {
        dec: node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        for dec in node.decorator_list
    }
    aliases = Aliases(tree)
    entry_module = "/apps/api/" in path or "/apps/worker/" in path or bool(prefixes)
    applied = {n.func for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
        elif isinstance(node, ast.expr) and node in decorators:
            func = node
        else:
            continue
        owner, method, unique = aliases.resolve(func)
        decorated = node in decorators
        label = decorators.get(node, attribute(func))
        # A factory followed by (handler) is registration syntax even without @.
        # Only process the inner call of app.task(...)(handler).
        factory = node in applied
        if unique and method in TASK:
            yield "TASK " + argument(node, "name", decorators.get(node, ast.unparse(node)))
        elif unique and (
            method in ADD
            or method in HTTP
            and (decorated or factory or owner in prefixes or attribute(func) in aliases.values)
        ):
            prefix = prefixes.get(owner, "")
            if path.endswith("/apps/api/kb_tools.py"):
                prefix = "/api/v1/kb" + prefix
            if path.endswith("/apps/api/evaluation.py") and owner == "api":
                prefix = prefixes.get("router", "") + prefix
            route = argument(node, "path", "?")
            if isinstance(node, ast.Call) and node.args:
                arg = node.args[0]
                route = str(arg.value) if isinstance(arg, ast.Constant) else ast.unparse(arg)
            yield method.upper() + " " + prefix + route
        elif decorated and (not unique or method not in ORDINARY):
            yield unknown(node, label)
        elif isinstance(node, ast.Call):
            # Include indirect calls with a route/task-shaped argument, even
            # when a conditional or getattr obscures the callable's identity.
            registration = any(kw.arg in {"path", "name"} for kw in node.keywords) or bool(
                node.args
                and isinstance(node.args[0], ast.Constant)
                and str(node.args[0].value).startswith("/")
            )
            unresolved = not unique and isinstance(
                func, (ast.Name, ast.Call, ast.Subscript, ast.IfExp)
            )
            indirect = entry_module and (
                not isinstance(func, ast.Call)
                or attribute(func.func) == "getattr"
                or not aliases.resolve(func.func)[2]
            )
            if (
                registration
                and (factory or unresolved or method.startswith("register"))
                or unresolved
                and (factory or indirect or attribute(func).startswith("register"))
            ):
                yield unknown(node, label)


def handler_only(tree: ast.Module, binding: str, route: str) -> bool:
    """Prove all uses are calls inside a single, statically registered handler."""
    uses = {n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == binding}
    if not uses:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if len(node.decorator_list) != 1:
            continue
        reg = node.decorator_list[0]
        if (
            isinstance(reg, ast.Call)
            and attribute(reg.func) == "router.post"
            and reg.args
            and isinstance(reg.args[0], ast.Constant)
            and reg.args[0].value == route
        ):
            return uses <= {
                call.func
                for stmt in node.body
                for call in ast.walk(stmt)
                if isinstance(call, ast.Call)
            }
    return False
