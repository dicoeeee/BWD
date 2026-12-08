"""Classify both sides on the same trial and compare live Wiki page revisions."""

from collections.abc import Callable, Mapping

from bwd.kernel.enums import PairedReplayCategory as Category

from .gate import Arm

CaseLookup = Callable[[str, str, str], bool | None]


def _field(source: Mapping[str, object], *names: str) -> str:
    for name in names:
        value = source.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _wiki(arm: Arm) -> set[tuple[str, str]]:
    return {
        (
            _field(source, "wiki_page_id", "page_id", "source_ref"),
            _field(source, "version", "revision"),
        )
        for source in arm.run.actual_case_sources
        if source.get("case_source_id") == "corp-wiki"
    }


def _known(arm: Arm, snapshot: str | None, lookup: CaseLookup) -> bool | None:
    if not snapshot or arm.sample.lineage_id.startswith("lin_unk_"):
        return None
    for source in arm.run.actual_case_sources:
        if source.get("case_source_id") != "bwd-kb" or source.get("snapshot_id") != snapshot:
            return None
    return lookup(snapshot, arm.sample.lineage_id, arm.sample.product_id)


def classify(
    base: Arm,
    candidate: Arm,
    snapshots: tuple[str | None, str | None],
    lookup: CaseLookup,
) -> tuple[Category, bool]:
    a, b = _wiki(base), _wiki(candidate)
    if a or b:
        return Category.SOURCE_UNKNOWN, a != b or any(not page or not rev for page, rev in a | b)
    left, right = _known(base, snapshots[0], lookup), _known(candidate, snapshots[1], lookup)
    if left is None or right is None:
        return Category.SOURCE_UNKNOWN, False
    return {
        (True, True): Category.BOTH_KNOWN,
        (False, True): Category.CANDIDATE_ONLY_KNOWN,
        (True, False): Category.BASELINE_ONLY_KNOWN,
        (False, False): Category.BOTH_NOVEL,
    }[left, right], False
