"""Union static consumers with validated dispatch contracts. Fail closed per change."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from .changes import Diff, renamed_pairs, source
from .entries import entries, handler_only
from .graph import Graph, module, symbols, unambiguous
from .http_clients import clients
from .rules import API, HANDLERS, ROUTERS, RULES, Rules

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
)


@dataclass
class Selection:
    ids: list[str] = field(default_factory=list)
    reasons: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    fallback: list[str] = field(default_factory=list)
    changed_symbols: dict[str, list[str]] = field(default_factory=dict)
    chains: list[str] = field(default_factory=list)

    def add(self, ids: list[str], reason: str) -> None:
        for node in ids:
            if reason not in self.reasons[node]:
                self.reasons[node].append(reason)

    def finish(self, inventory: list[str]) -> None:
        if not self.reasons and not self.fallback:
            self.fallback.append("EMPTY_SELECTION")
        if self.fallback:
            self.fallback = sorted(set(self.fallback))
            self.add(inventory, "FULL_FALLBACK")
        self.ids = [n for n in inventory if n in self.reasons]


def validate(
    rules: Rules, inventory: list[str], result: Selection
) -> dict[tuple[str, str], list[str]]:
    resolved: dict[tuple[str, str], list[str]] = defaultdict(list)
    for key, targets in rules.items():
        for target in targets or ("",):
            suffix = "[" if "::" in target else "::"
            matches = [n for n in inventory if n == target or n.startswith(target + suffix)]
            if not matches:
                result.fallback.append(
                    f"INVALID_MAPPING_TARGET {key[0]} {key[1]} -> {target or '<empty>'}"
                )
            resolved[key].extend(matches)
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
                self.result.fallback.append(f"UNMAPPED_ENTRYPOINT {path} {entry}")
            seen.add(entry)
        for (file, rule), ids in self.targets.items():
            if file != path or (route and rule != route):
                continue
            if rule in seen or rule.startswith(("DI ", "SUBPROCESS ")):
                self.result.add(ids, f"{chain} -> {path} {rule}")

    def trace(self, graph: Graph, start: str, symbol: str, revision: str) -> None:
        queue = deque([(start, symbol, f"{revision} {start}:{symbol}", "")])
        visited: set[tuple[str, str, str]] = set()
        while queue:
            name, key, chain, route = queue.popleft()
            state = name, key, route
            path = graph.paths[name]
            self.result.chains.append(chain)
            self.register(graph, path, chain, route)
            if path.startswith("backend/tests/"):
                scope = graph.test_scope(name)
                self.result.add([n for n in self.inventory if n.startswith(scope)], chain)
            if path == "backend/tests/conftest.py":
                self.result.fallback.append("ROOT_FIXTURES " + path)
            if state in visited:
                continue
            visited.add(state)
            for consumer in graph.consumers(name):
                for exposed in sorted(graph.follow(name, consumer, key)):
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
        if present and path.startswith("backend/tests/"):
            file = path.removeprefix("backend/") + "::"
            self.result.add([n for n in self.inventory if n.startswith(file)], f"CHANGED {path}")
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
        if not path.startswith("backend/tests/"):
            filename = "test_" + Path(path).name
            self.result.add(
                [n for n in self.inventory if Path(n.partition("::")[0]).name == filename],
                f"OWNER {path}",
            )


def select(diff: Diff, inventory: list[str], rules: Rules = RULES) -> Selection:
    result = Selection()
    targets = validate(rules, inventory, result)
    local = []
    for path in diff.relevant:
        if path.startswith(GLOBAL):
            result.fallback.append(f"GLOBAL_CHANGE {path}")
        elif not source(path):
            result.fallback.append(f"UNKNOWN_IMPACT {path}")
        else:
            local.append(path)
    if local:
        try:
            old, new = (Graph(tree) for tree in diff.trees())
            moves = {
                old_path: new_path
                for old_path, new_path in renamed_pairs(diff).items()
                if old_path in local and new_path in local
            }
            for path in local:
                if path in moves.values():
                    continue
                part = Selection()
                resolver = Resolver(inventory, part, targets)
                resolver.resolve(diff, old, new, path)
                if path in moves:
                    resolver.resolve(diff, old, new, moves[path])
                if not part.reasons:
                    cause = "EMPTY_SELECTION" if path in new.files else "UNRESOLVED_DELETION"
                    result.fallback.append(f"{cause} {path}")
                result.changed_symbols.update(part.changed_symbols)
                result.fallback.extend(part.fallback)
                result.chains.extend(part.chains)
                for node, reasons in part.reasons.items():
                    for reason in reasons:
                        result.add([node], reason)
        except Exception as exc:
            result.fallback.append(f"ANALYSIS_FAILED {type(exc).__name__}: {exc}")
    result.finish(inventory)
    return result
