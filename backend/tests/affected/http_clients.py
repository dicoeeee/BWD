"""Find possible requests to a reviewed HTTP handler, including shared test helpers."""

import ast
from collections import deque
from collections.abc import Iterator

from .graph import Graph, attribute, bound_names, unambiguous


class Paths:
    """Resolve only unique string bindings. Stop at the first unknown URL segment."""

    def __init__(self, graph: Graph):
        self.graph = graph
        self.parents: dict[ast.AST, ast.AST] = {}
        self.values: dict[tuple[str, str], ast.expr] = {}
        self.imports: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for name, path in graph.paths.items():
            if not name.startswith("tests."):
                continue
            tree = graph.files[path]
            counts = bound_names(tree)
            self.parents.update(
                (child, n) for n in ast.walk(tree) for child in ast.iter_child_nodes(n)
            )
            for stmt in ast.walk(tree):
                if isinstance(stmt, ast.Assign):
                    for target in stmt.targets:
                        if isinstance(target, ast.Name) and counts[target.id] == 1:
                            self.values[name, target.id] = stmt.value
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    if stmt.value and counts[stmt.target.id] == 1:
                        self.values[name, stmt.target.id] = stmt.value
            for owner in graph.graph.find_modules_directly_imported_by(name):
                if not owner.startswith("tests."):
                    continue
                for b in graph.edges[owner, name]:
                    if b.top_level and b.symbol and counts[b.local] == 1:
                        self.imports.setdefault((name, b.local), []).append((owner, b.symbol))

    def scope(self, node: ast.AST) -> ast.AST:
        while not isinstance(
            node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            node = self.parents[node]
        return node

    def parts(
        self, module: str, expr: ast.expr, seen: frozenset[tuple[str, str]] = frozenset()
    ) -> Iterator[str | None]:
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            yield expr.value
        elif isinstance(expr, ast.Name):
            key = module, expr.id
            while key not in seen:
                seen = seen | {key}
                if value := self.values.get(key):
                    scope = self.scope(value)
                    if not isinstance(scope, ast.Module) and scope is not self.scope(expr):
                        break
                    yield from self.parts(key[0], value, seen)
                    return
                aliases = self.imports.get(key, [])
                if len(aliases) != 1:
                    break
                key = aliases[0]
            yield None
        elif isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
            yield from self.parts(module, expr.left, seen)
            yield from self.parts(module, expr.right, seen)
        elif isinstance(expr, ast.JoinedStr):
            for part in expr.values:
                if isinstance(part, ast.FormattedValue):
                    if part.conversion != -1 or part.format_spec is not None:
                        yield None
                        return
                    part = part.value
                yield from self.parts(module, part, seen)
        else:
            yield None

    def possible(self, name: str, call: ast.Call, endpoint: str, index: int = 0) -> bool:
        if len(call.args) <= index:
            return True
        value = ""
        partial = False
        for part in self.parts(name, call.args[index]):
            if part is None:
                partial = True
                break
            value += part
        if not value.startswith("/") or value.startswith("//") or "%" in value or ".." in value:
            return True
        path = value.split("?", 1)[0].split("#", 1)[0]
        return endpoint.startswith(path) if partial else path.rstrip("/") == endpoint


def factory_users(graph: Graph) -> set[str]:
    """Keep indirect factory users even if their HTTP call is hidden in a helper."""
    pending = deque(["bwd.apps.api.main"])
    result: set[str] = set()
    while pending:
        owner = pending.popleft()
        if owner not in graph.paths:
            continue
        for name in graph.consumers(owner):
            if name.startswith("tests.") and name not in result:
                result.add(name)
                pending.append(name)
    return result


def request_data(expr: ast.Attribute, parents: dict[ast.AST, ast.AST]) -> bool:
    """Distinguish a stored request payload or response metadata from a bound method."""
    if any(
        isinstance(n, ast.Attribute)
        and isinstance(n.ctx, ast.Store)
        and attribute(n) == attribute(expr)
        for n in parents
    ):
        return True
    stmt = parents[expr]
    if (
        isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
    ):
        alias = stmt.targets[0].id
        uses = [
            owner
            for n, owner in parents.items()
            if isinstance(n, ast.Name) and n.id == alias and isinstance(n.ctx, ast.Load)
        ]
        return bool(uses) and all(
            isinstance(u, ast.Attribute) and u.attr in {"method", "url", "content", "headers"}
            for u in uses
        )
    return False


def client_block(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.withitem)
        and isinstance(node.optional_vars, ast.Name)
        and isinstance(node.context_expr, ast.Call)
        and attribute(node.context_expr.func) in {"TestClient", "AsyncClient"}
    )


def fixtures(tree: ast.Module) -> set[str]:
    """Only bare fixtures directly yielding the context-managed client."""
    return {
        fn.name
        for fn in tree.body
        if isinstance(fn, ast.FunctionDef)
        and [attribute(d) for d in fn.decorator_list] == ["pytest.fixture"]
        for stmt in fn.body
        if isinstance(stmt, ast.With)
        for item in stmt.items
        if client_block(item) and isinstance(item.optional_vars, ast.Name)
        for line in stmt.body
        if isinstance(line, ast.Expr)
        and isinstance(line.value, ast.Yield)
        and isinstance(line.value.value, ast.Name)
        and line.value.value.id == item.optional_vars.id
    }


VERBS = {"get", "head", "post", "patch", "put", "options", "delete"}


def unrelated_helper(
    paths: Paths,
    name: str,
    call: ast.Call,
    arg: ast.Name,
    method: str,
    endpoint: str,
    seen: frozenset[tuple[str, str]] = frozenset(),
) -> bool:
    """Trace a client passed as the first argument, stopping at any opaque use."""
    if not call.args or call.args[0] is not arg or not isinstance(call.func, ast.Name):
        return False
    key = name, call.func.id
    targets = paths.imports.get(key, [key])
    if len(targets) != 1 or targets[0] in seen:
        return False
    owner, symbol = targets[0]
    tree = paths.graph.files[paths.graph.paths[owner]]
    if not unambiguous(tree, symbol):
        return False
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name != symbol or fn.decorator_list:
            continue
        args = fn.args.posonlyargs + fn.args.args
        if not args:
            return False
        parents = {child: n for n in ast.walk(fn) for child in ast.iter_child_nodes(n)}
        uses = [n for n in parents if isinstance(n, ast.Name) and n.id == args[0].arg]
        for use in uses:
            parent = parents[use]
            if isinstance(parent, ast.Attribute) and parent.attr in VERBS:
                request = parents[parent]
                if (
                    isinstance(request, ast.Call)
                    and request.func is parent
                    and (parent.attr != method or not paths.possible(owner, request, endpoint))
                ):
                    continue
            if isinstance(parent, ast.Call) and unrelated_helper(
                paths, owner, parent, use, method, endpoint, seen | {targets[0]}
            ):
                continue
            return False
        return bool(uses)
    return False


def opaque_client(
    paths: Paths, name: str, parents: dict[ast.AST, ast.AST], method: str, endpoint: str
) -> bool:
    graph = paths.graph
    local = fixtures(graph.files[graph.paths[name]])
    clients = local | {
        b.local
        for owner in graph.graph.find_modules_directly_imported_by(name)
        if owner.startswith("tests.")
        for b in graph.edges[owner, name]
        if b.symbol in fixtures(graph.files[graph.paths[owner]])
    }
    blocks = [n for n in parents if isinstance(n, ast.withitem) and client_block(n)]
    clients.update(n.optional_vars.id for n in blocks if isinstance(n.optional_vars, ast.Name))
    if not clients:
        return True
    contexts = {n.context_expr for n in blocks}
    for expr, parent in parents.items():
        if isinstance(expr, ast.Call):
            if attribute(expr.func) == "create_app" and parent not in contexts:
                return True
            if attribute(expr.func) in {"TestClient", "AsyncClient"} and expr not in contexts:
                return True
        if (
            not isinstance(expr, ast.Name)
            or expr.id not in clients
            or not isinstance(expr.ctx, ast.Load)
        ):
            continue
        if isinstance(parent, ast.Attribute) and parent.attr in VERBS:
            continue  # all possible calls to the target method were checked separately
        if isinstance(parent, ast.Yield) and local:
            continue
        if isinstance(parent, ast.Call) and unrelated_helper(
            paths, name, parent, expr, method, endpoint
        ):
            continue
        return True
    return False


def possible_request(
    paths: Paths, name: str, tree: ast.Module, method: str, endpoint: str, factory: bool
) -> bool:
    parents = {child: n for n in ast.walk(tree) for child in ast.iter_child_nodes(n)}
    executors = {
        n.optional_vars.id
        for n in parents
        if isinstance(n, ast.withitem)
        and isinstance(n.optional_vars, ast.Name)
        and isinstance(n.context_expr, ast.Call)
        and attribute(n.context_expr.func) == "ThreadPoolExecutor"
        and any(
            isinstance(stmt, ast.ImportFrom)
            and stmt.module == "concurrent.futures"
            and any(b.name == "ThreadPoolExecutor" for b in stmt.names)
            for stmt in tree.body
        )
    }
    for expr, parent in parents.items():
        if isinstance(expr, ast.Attribute) and expr.attr in {method, "request", "build_request"}:
            if not isinstance(expr.ctx, ast.Load):
                continue
            if isinstance(parent, ast.Call) and parent.func is expr:
                if expr.attr != method or paths.possible(name, parent, endpoint):
                    return True
            elif (
                isinstance(parent, ast.Call)
                and isinstance(parent.func, ast.Attribute)
                and parent.func.attr == "submit"
                and attribute(parent.func.value) in executors
                and parent.args
                and parent.args[0] is expr
            ):
                if expr.attr != method or paths.possible(name, parent, endpoint, 1):
                    return True
            elif expr.attr == "request" and request_data(expr, parents):
                # Request payload fields on fixtures and response metadata.
                continue
            else:
                return True  # bound method escaped
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            if expr.func.id == "getattr" and (
                factory
                or len(expr.args) > 1
                and (
                    not isinstance(expr.args[1], ast.Constant)
                    or expr.args[1].value in {method, "request"}
                )
            ):
                return True
    return factory and opaque_client(paths, name, parents, method, endpoint)


def clients(graph: Graph, route: str) -> Iterator[str]:
    method, endpoint = route.split(" ", 1)
    paths = Paths(graph)
    users = factory_users(graph)
    for name, path in graph.paths.items():
        if not name.startswith("tests."):
            continue
        # Generic factories provide clients to many consumers. Actual request
        # sites are scanned independently, including in helpers and conftests.
        file = path.rsplit("/", 1)[-1]
        factory = name in users and (file.startswith("test_") or file.endswith("_test.py"))
        if possible_request(paths, name, graph.files[path], method.lower(), endpoint, factory):
            yield name
