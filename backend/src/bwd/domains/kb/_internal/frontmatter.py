"""Project outgoing document references onto the caller's snapshot view."""

import re
from typing import Any

import yaml  # type: ignore[import-untyped]

from .documents import resolve_ref


def readable_markdown(
    repo: str, source: str, fields: dict[str, Any], visible: set[str], *, grep: bool = False
) -> str:
    changes = {}
    for key in ("pitfalls", "related_playbooks"):
        refs = fields.get(key, [])
        allowed = [ref for ref in refs if resolve_ref(repo, ref) in visible]
        if allowed != refs:
            changes[key] = allowed
    if not changes:
        return source
    header = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", source, re.M | re.S)
    assert header is not None  # indexed by the Git admission parser
    if not grep:
        cleaned = {**fields, **changes}
        return (
            "---\n"
            + str(yaml.safe_dump(cleaned, sort_keys=False, allow_unicode=True))
            + "---\n"
            + source[header.end() :]
        )
    # Grep reports original Git line numbers. Suppress the complete mixed-visibility
    # declaration, retaining other source lines (including the body) at their original offsets.
    lines = header[1].splitlines(keepends=True)
    mapping = yaml.compose(header[1])
    for key, value in mapping.value:
        if key.value in changes:
            start = key.start_mark.line
            stop = value.end_mark.line + int(value.end_mark.column > 0)
            if value.start_mark.index < key.start_mark.index:  # YAML alias
                start, stop = 0, len(lines)
            for i in range(start, min(stop, len(lines))):
                lines[i] = "\n"
    return source[: header.start(1)] + "".join(lines) + source[header.end(1) :]
