"""Resolve file spellings and explicit targets without rewriting collected node IDs."""

from os.path import samestat
from pathlib import Path
from unicodedata import normalize


def canonical(text: str) -> str:
    return normalize("NFC", text)


def matching(inventory: list[str], paths: tuple[str, ...]) -> list[str]:
    # Include the separator after the full path. Both names and labels may contain ::.
    prefixes = tuple(canonical(path) + "::" for path in paths)
    return [node for node in inventory if canonical(node).startswith(prefixes)]


def changed_nodes(backend: Path, path: str, inventory: list[str]) -> list[str]:
    nodes = matching(inventory, (path,))
    if nodes:
        return nodes
    # A case-only rename can leave Git reporting the index spelling. Recover
    # directory entries by identity on this filesystem, including parent names.
    current = backend
    try:
        for part in Path(path).parts:
            wanted = (current / part).lstat()
            current = next(p for p in current.iterdir() if samestat(wanted, p.lstat()))
    except (OSError, StopIteration):
        return []  # Removed files have no current identity.
    return matching(inventory, (current.relative_to(backend).as_posix(),))


def resolve_targets(
    inventory: list[str], targets: tuple[str, ...], origin: str, warnings: list[str]
) -> dict[str, list[str]]:
    """Check each configured file or node separately, including empty registrations."""
    resolved = {}
    for target in targets or ("",):
        if target.endswith(".py"):
            nodes = matching(inventory, (target,))
        else:
            name = canonical(target)
            nodes = [
                n for n in inventory if canonical(n) == name or canonical(n).startswith(name + "[")
            ]
        if not nodes:
            warnings.append(f"INVALID_MAPPING_TARGET {origin} -> {target or '<empty>'}")
        resolved[target] = nodes
    return resolved
