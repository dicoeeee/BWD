"""Union static consumers with validated dispatch contracts. Preserve mandatory scope."""

import ast
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from .changes import Diff, renamed_pairs, source
from .entries import entries, handler_only
from .graph import Graph, module, symbols, unambiguous
from .http_clients import clients
from .rules import (
    ANTI,
    API,
    CONTRACTS,
    DOMAINS,
    GRAPH,
    HANDLERS,
    OWNERS,
    ROUTERS,
    RULES,
    SMOKE,
    Rules,
)
from .targets import canonical, changed_nodes, matching, resolve_targets

GLOBAL = (
    "backend/src/bwd/kernel/models/",
    "backend/src/bwd/kernel/settings.py",
    "backend/src/bwd/kernel/db.py",
    "backend/tests/conftest.py",
    "backend/tests/runtime_resources.py",
    "backend/tests/parallel_runner/",
    "backend/tests/run_parallel.py",
    "backend/tests/parallel_worker.py",
    "backend/tests/affected/",
    "backend/tests/run_affected.py",
    "contracts/",
    "backend/alembic/",
    "backend/tests/__init__.py",
    "Makefile",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/pytest.ini",
    "backend/conftest.py",
    "backend/alembic.ini",
)


@dataclass
class Selection:
    ids: list[str] = field(default_factory=list)
    reasons: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    fallback: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    priority: dict[str, int] = field(default_factory=dict)
    changed_symbols: dict[str, list[str]] = field(default_factory=dict)
    chains: list[str] = field(default_factory=list)

    def add(self, ids: list[str], reason: str, priority: int = 3) -> None:
        for node in ids:
            self.priority[node] = min(self.priority.get(node, 3), priority)
            if reason not in self.reasons[node]:
                self.reasons[node].append(reason)

    def finish(self, inventory: list[str]) -> None:
        self.warnings = sorted(set(self.warnings))
        if self.warnings:
            self.add(matching(inventory, SMOKE + ANTI), "CORE_SMOKE", 1)
        if self.fallback:
            self.fallback = sorted(set(self.fallback))
            self.add(inventory, "FULL_FALLBACK")
        self.ids = [n for n in inventory if n in self.reasons]


def critical(ids: list[str]) -> list[str]:
    anti = set(matching(ids, ANTI))
    return [n for n in ids if n.startswith("tests/contracts/") or n in anti]


def validate(
    rules: Rules, inventory: list[str], result: Selection
) -> dict[tuple[str, str], list[str]]:
    resolved = {}
    for key, targets in rules.items():
        origin = f"RULES {key[0]} {key[1]}"
        groups = resolve_targets(inventory, targets, origin, result.warnings)
        resolved[key] = [n for group in groups.values() for n in group]
    return resolved


def dispatch_entry(graph: Graph, owner: str, target: str, symbol: str) -> str:
    """Only a unique direct call inside a reviewed HTTP handler can use dispatch rules."""
    if symbol == "*":
        return ""
    bindings = graph.edges[owner, target]
    path = graph.paths[target]
    tree = graph.files[path]
    for (file, suffix), rule in HANDLERS.items():
        if (
            file == path
            and len(bindings) == 1
            and bindings[0].top_level
            and bindings[0].symbol == symbol
            and unambiguous(tree, bindings[0].local)
            and handler_only(tree, bindings[0].local, suffix)
        ):
            return rule
    return ""


@dataclass
class Resolver:
    inventory: list[str]
    result: Selection
    targets: dict[tuple[str, str], list[str]]

    def register(self, graph: Graph, path: str, chain: str, route: str) -> None:
        seen: set[str] = set()
        for entry in entries(path, graph.files[path]):
            if (path, entry) not in self.targets or entry in seen:
                self.result.warnings.append(f"UNMAPPED_ENTRYPOINT {path} {entry}")
            seen.add(entry)
        for (file, rule), ids in self.targets.items():
            if file != path or (route and rule != route):
                continue
            if rule in seen or rule.startswith(("DI ", "SUBPROCESS ")):
                reason = f"{chain} -> {path} {rule}"
                self.result.add(ids, reason)
                required = ids if rule == GRAPH and route == GRAPH else critical(ids)
                self.result.add(required, reason, 1)

    def trace(self, graph: Graph, start: str, symbol: str, revision: str) -> None:
        queue = deque([(start, symbol, f"{revision} {start}:{symbol}", "")])
        visited: set[tuple[str, str, str]] = set()
        while queue:
            name, key, chain, route = queue.popleft()
            state = name, key, route
            path = graph.paths[name]
            self.result.chains.append(chain)
            self.register(graph, path, chain, route)
            if path == "backend/tests/conftest.py":
                self.result.warnings.append("ROOT_FIXTURES " + path)
            elif path.startswith("backend/tests/"):
                scope = canonical(graph.test_scope(name))
                direct = (start, name) in graph.edges or path.endswith("/conftest.py")
                self.result.add(
                    [n for n in self.inventory if canonical(n).startswith(scope)],
                    chain,
                    2 if direct else 3,
                )
            if state in visited:
                continue
            visited.add(state)
            for consumer in graph.consumers(name):
                for exposed in sorted(graph.follow(name, consumer, key)):
                    if graph.paths[consumer] == "backend/tests/conftest.py":
                        scopes = fixture_consumers(graph, name, consumer)
                        self.result.add(
                            [n for n in self.inventory if canonical(n).startswith(scopes)],
                            f"{chain} -> {consumer} fixture",
                            2,
                        )
                    dispatch = dispatch_entry(graph, name, consumer, key)
                    if dispatch:
                        for client in clients(graph, dispatch):
                            queue.append(
                                (client, "*", f"{chain} -> {consumer} {dispatch} -> {client}", "")
                            )
                    elif route and ROUTERS.get(path) == graph.paths[consumer]:
                        dispatch = route
                    elif route and path == API + "main.py" and consumer.startswith("tests."):
                        # clients() already followed factory imports and implicit request sites.
                        continue
                    queue.append((consumer, exposed, f"{chain} -> {consumer}:{exposed}", dispatch))

    def resolve(self, diff: Diff, old: Graph, new: Graph, path: str) -> None:
        start = module(path)
        present = path in new.files
        before = path in old.files
        names = symbols(diff, path, old.files[path], new.files[path]) if before and present else []
        self.result.changed_symbols[path] = names or ["*"]
        # A newly introduced symbol with no callers still owns its module tests.
        if names and any(
            not any(new.follow(start, c, key) for c in new.consumers(start))
            and not any(old.follow(start, c, key) for c in old.consumers(start))
            for key in names
        ):
            names = []
        for graph, revision in ((old, "base"), (new, "current")):
            if path not in graph.files:
                continue
            for key in names or ["*"]:
                self.trace(graph, start, key, revision)


def fixture_consumers(graph: Graph, provider: str, root: str) -> tuple[str, ...]:
    """Follow plugin fixtures and the root fixtures using this specific dependency."""
    imports = {binding.local.split(".")[0] for binding in graph.edges[provider, root]}
    fixtures: set[str] = set()
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    for name in (provider, root):
        for fn in graph.files[graph.paths[name]].body:
            if not isinstance(fn, functions):
                continue
            if (
                name == root
                and "*" not in imports
                and not any(isinstance(n, ast.Name) and n.id in imports for n in ast.walk(fn))
            ):
                continue
            for dec in fn.decorator_list:
                call = dec.func if isinstance(dec, ast.Call) else dec
                if ast.unparse(call).split(".")[-1] == "fixture":
                    fixtures.add(fn.name)
                    if isinstance(dec, ast.Call):
                        for kw in dec.keywords:
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                                fixtures.add(str(kw.value.value))
    if not fixtures:
        return ()
    return tuple(
        canonical(graph.test_scope(name))
        for name, path in graph.paths.items()
        if path.startswith("backend/tests/")
        and path.endswith(".py")
        and Path(path).name not in {"conftest.py", "__init__.py"}
        and any(
            isinstance(arg, ast.arg) and arg.arg in fixtures for arg in ast.walk(graph.files[path])
        )
    )


def mandatory(backend: Path, path: str, inventory: list[str], result: Selection) -> None:
    # Independent of AST construction: a broken plugin cannot erase P0 or P1.
    if path.startswith("backend/tests/"):
        targets = changed_nodes(backend, path.removeprefix("backend/"), inventory)
        result.add(targets, f"CHANGED {path}", 0)
        return
    if not source(path):
        return
    filename = canonical("test_" + Path(path).stem)
    same_name = [n for n in inventory if Path(canonical(n).partition(".py::")[0]).name == filename]
    result.add(same_name, f"OWNER {path}", 1)
    if path.startswith("backend/src/bwd/"):
        result.add(matching(inventory, ANTI), f"ANTI {path}", 1)
    if path.startswith(DOMAINS):
        domain = path.removeprefix(DOMAINS).split("/")[0]
        if domain in CONTRACTS:
            contracts = tuple(f"tests/contracts/test_{x}.py" for x in CONTRACTS[domain])
            origin = f"CONTRACTS {domain}"
            for ids in resolve_targets(inventory, contracts, origin, result.warnings).values():
                result.add(ids, f"CONTRACT {path}", 1)
    if path in OWNERS:
        owners = resolve_targets(inventory, OWNERS[path], f"OWNERS {path}", result.warnings)
        for target, ids in owners.items():
            result.add(ids, f"MODULE {path} -> {target}", 1)


def select(diff: Diff, inventory: list[str], rules: Rules = RULES) -> Selection:
    result = Selection()
    targets = validate(rules, inventory, result)
    local = []
    for path in diff.relevant:
        mandatory(diff.root / "backend", path, inventory, result)
        if any(path == g or (g.endswith("/") and path.startswith(g)) for g in GLOBAL):
            result.fallback.append(f"GLOBAL_CHANGE {path}")
        elif not source(path):
            result.warnings.append(f"UNKNOWN_IMPACT {path}")
        else:
            local.append(path)
    # Path-level contracts survive syntax errors and incomplete registrations.
    for (file, rule), ids in targets.items():
        if file in diff.relevant:
            result.add(critical(ids), f"CONTRACT {file} {rule}", 1)
    if DOMAINS + "workbench/facade.py" in local:
        # The Workbench facade supplies live labels to the KB graph, even if
        # reflection or a second edit prevents narrowing to an individual export.
        result.add(
            targets.get((API + "kb_tools.py", GRAPH), []),
            f"MODULE {DOMAINS}workbench/facade.py -> {GRAPH}",
            1,
        )
    if local:
        try:
            old, new = (Graph(tree) for tree in diff.trees(result.warnings))
            result.warnings.extend(old.warnings + new.warnings)
            moves = renamed_pairs(diff)
            for path in local:
                part = Selection()
                resolver = Resolver(inventory, part, targets)
                resolver.resolve(diff, old, new, path)
                if (
                    not part.reasons
                    and path not in moves
                    and not any(
                        path in why
                        for reasons in result.reasons.values()
                        for why in reasons
                        if why.startswith(("OWNER ", "MODULE ", "CHANGED ", "CONTRACT "))
                    )
                ):
                    cause = (
                        "EMPTY_SELECTION" if (diff.root / path).exists() else "UNRESOLVED_DELETION"
                    )
                    result.warnings.append(f"{cause} {path}")
                result.changed_symbols.update(part.changed_symbols)
                result.warnings.extend(part.warnings)
                result.chains.extend(part.chains)
                for node, reasons in part.reasons.items():
                    for reason in reasons:
                        result.add([node], reason, part.priority[node])
        except Exception as exc:
            result.warnings.append(f"ANALYSIS_FAILED {type(exc).__name__}: {exc}")
    result.finish(inventory)
    return result
