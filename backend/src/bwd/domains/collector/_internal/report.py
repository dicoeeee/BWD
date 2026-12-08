"""Read the Skill's record table and six chapters without inferring success from prose."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from bwd.kernel.enums import AgentReportOutcome, ClassificationDisposition

from .views import Attempt, Classification

_CHAPTER = re.compile(r"^\s{0,3}##\s+([1-6])[.、．]\s*")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_OBJECT = re.compile(r"^ *###\s*(?:失败|故障)对象([^\n]*)", re.MULTILINE)
_CLAUSES = re.compile(r"[。！？；;，,、\n]")
_PROFILE = re.compile(
    r"^([^\s@,，;；(（]+)[@\s,，(（]+(?:(?:version|版本)\s*[:：]?\s*)?"
    r"([a-z0-9][a-z0-9_.+-]*)(?=[\s,，;；()（）]|$)",
    re.I,
)
_ROUTES = "|".join(re.escape(route) for route in ClassificationDisposition)
_DISPOSITION = re.compile(rf"(?<![\w-])({_ROUTES})(?![\w-])", re.ASCII)
_SELECTED = re.compile(
    rf"(?:最终流程|最终处置(?:方式)?|本轮执行|selected_disposition)"
    rf"[\s:：|=]*(?:为|取|是)?\s*({_ROUTES})(?![\w-])",
    re.ASCII,
)
_POLICY_BAN = re.compile(
    r"策略[^\n。；]{0,40}?(?<![未不非无])(?:禁止修改|要求转人工)"
    r"|(?<![未不非无])(?:命中|执行)禁修|(?<![未不非无])禁修流程"
    r"|policy_banned\s*[:=|]\s*true",
    re.I,
)
_ROUND_SCOPE = re.compile(
    r"(?:整轮|全局|(?:所有|全部|每个)(?:失败|故障)?对象|本轮(?=\s*(?:统一|一律|策略|禁修|禁止修改|命中禁修)))"
)
_DIRECT_BAN = re.compile(
    r"^\s*(?:对象|阶段)?\s*[:：]?\s*(?:均|都|一律|统一|按策略)?\s*(?:禁修|禁止修改)"
)


@dataclass(frozen=True)
class Report:
    sections: dict[str, str]
    outcome: AgentReportOutcome | None
    classifications: list[Classification]
    candidate_fingerprint: str | None
    invocation_id: str | None = None

    def attempts(self, fingerprint: str | None, uri: str) -> list[Attempt]:
        changes, checks = self.sections.get("4"), self.sections.get("5")
        if not changes and not checks:
            return []
        return [
            Attempt(
                attempt_idx=1,
                candidate_fingerprint=fingerprint or self.candidate_fingerprint,
                decision_control=changes or None,
                local_verify_result=checks or None,
                evidence_ref=uri,
            )
        ]


def _chapters(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Keep code samples in the evidence but exclude them when extracting facts."""
    raw: dict[str, list[str]] = {}
    prose: dict[str, list[str]] = {"": []}
    key, fence = "", ""
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if not fence and (heading := _CHAPTER.match(line)):
            key = heading[1]
            raw.setdefault(key, [])
            prose.setdefault(key, [])
            continue
        if key:
            raw[key].append(line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
        elif not fence and not line.startswith(("    ", "\t", ">")):
            prose[key].append(line.replace("`", "").replace("**", ""))
    return (
        {k: "\n".join(v).strip() for k, v in raw.items()},
        {k: "\n".join(v) for k, v in prose.items()},
    )


def _rows(text: str) -> Iterator[list[str]]:
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
            if len(cells) >= 2:
                yield [cell.strip().replace(r"\|", "|") for cell in cells]


def _disposition(own: tuple[str, ...], public: Iterable[str]) -> ClassificationDisposition | None:
    # An ambiguous or invalid local choice still belongs to the object.
    local = "。".join(own)
    contexts = own
    if not _DISPOSITION.search(local) and "处置方式配置错误" not in local:
        contexts = tuple(public)
    if any("处置方式配置错误" in context for context in contexts):
        return None
    selected = {value for context in contexts for value in _SELECTED.findall(context)}
    if selected:
        return ClassificationDisposition(selected.pop()) if len(selected) == 1 else None
    for context in contexts:
        values = set(_DISPOSITION.findall(context))
        if len(values) == 1:
            return ClassificationDisposition(values.pop())
    return None


def _category_leaves(path: str) -> Iterator[tuple[str, str]]:
    # Keep slash-delimited build categories intact. Numbered Profile leaves carry
    # both the stable bucket code and the human-readable cause.
    for branch in re.split(r"[;；、,，]|<br\s*/?>|\s+与\s+", path):
        if "排除" in branch:
            continue
        leaf = re.split(r"→|->", branch.partition("（父级")[0])[-1].strip()
        leaf = leaf.removeprefix("并存").removeprefix("共存").strip()
        code = re.match(r"(?:[A-Za-z]+\.?)?\d+(?:\.\d+)*(?=\s|$)", leaf)
        if leaf:
            yield (code[0], leaf[code.end() :].strip()) if code else (leaf, leaf)


def _categories(path: str) -> list[str]:
    return list(dict.fromkeys(key for key, _ in _category_leaves(path)))


def classification_name(primary: str, final_path: str) -> str:
    """Resolve the named primary leaf, including records that persist only its code."""
    key, label = next(_category_leaves(primary), ("", ""))
    if label:
        return label
    names = {name for code, name in _category_leaves(final_path) if code == key and name}
    return names.pop() if len(names) == 1 else primary


def _objects(text: str) -> tuple[str, list[tuple[str, str]]]:
    lead, *parts = _OBJECT.split(text)
    blocks = [
        (name.strip(" ：:"), body) for name, body in zip(parts[::2], parts[1::2], strict=True)
    ]
    return lead, blocks


def _public_clauses(text: str, names: set[str]) -> Iterator[tuple[str, set[str]]]:
    for clause in _CLAUSES.split(text):
        yield clause, {name for name in names if name in clause}


def _public_for_object(text: str, name: str, names: set[str]) -> str:
    if not name:
        return text
    lead, blocks = _objects(text)
    clauses: list[str] = []
    for sentence in re.split(r"[。！？；;\n]", lead):
        sentence_mentions = {other for other in names if other in sentence}
        if sentence_mentions and name not in sentence_mentions:
            continue
        clauses.extend(
            clause
            for clause, mentioned in _public_clauses(sentence, names)
            if not mentioned or name in mentioned
        )
    clauses.extend(body for owner, body in blocks if owner == name)
    return "。".join(clauses)


def _object_bans(prose: dict[str, str], names: set[str]) -> set[str]:
    """An unheaded clause needs a named object or an explicit round-wide scope."""
    banned: set[str] = set()
    for number in ("1", "2", "3", "4"):
        lead, blocks = _objects(prose.get(number, ""))
        for owner, body in blocks:
            if owner in names and (
                _POLICY_BAN.search(body)
                or any(
                    _DIRECT_BAN.match(c.lstrip().removeprefix(owner)) for c in _CLAUSES.split(body)
                )
            ):
                banned.add(owner)
        for clause, mentioned in _public_clauses(lead, names):
            if len(mentioned) == 1:
                (subject,) = mentioned
                targets, predicate = mentioned, clause.partition(subject)[2]
            elif not mentioned and (scope := _ROUND_SCOPE.search(clause)):
                targets, predicate = names, clause[scope.end() :]
            else:
                continue
            if _POLICY_BAN.search(clause) or _DIRECT_BAN.match(predicate):
                banned.update(targets)
    return banned


def _classifications(prose: dict[str, str], binding: str) -> list[Classification]:
    profile = _PROFILE.match(binding)
    if not profile or binding.startswith("未绑定"):
        return []
    lead, objects = _objects(prose.get("2", ""))
    shared, decisions = _objects(prose.get("3", ""))
    by_name = dict(decisions)
    names = {name for name, _ in objects if name}
    public = (shared, lead, prose.get("1", ""))
    multi = len(objects) > 1
    object_bans = _object_bans(prose, names) if multi else None
    result: list[Classification] = []
    index = 0
    for name, block in objects or [("", lead)]:
        index += 1
        decision = by_name.get(name, "")
        own = (decision, block) if multi and name else ()
        fallback = (
            tuple(_public_for_object(text, name, names) for text in public)
            if multi
            else (decision, block, *public)
        )
        disposition = _disposition(own, fallback)
        if disposition is None:
            continue
        banned = (
            name in object_bans
            if object_bans is not None
            else any(_POLICY_BAN.search(s) for s in (*fallback, prose.get("4", "")))
        )
        initial = None
        for label, value, *_ in _rows(block):
            if label == "初始分类":
                initial = value or None
            elif (
                label == "最终分类"
                and value
                and not value.startswith(("未完成", "未分类", "未应用"))
            ):
                if value.startswith("同初始") and initial:
                    value = initial
                categories = _categories(value)
                if not categories:
                    continue
                if result and result[-1].failure_object_idx == index:
                    index += 1
                result.append(
                    Classification(
                        failure_object_idx=index,
                        profile_id=profile[1],
                        profile_version=profile[2],
                        initial_path=initial,
                        final_path=value,
                        primary_category=categories[0],
                        all_categories=categories,
                        selected_disposition=disposition,
                        policy_banned=banned,
                    )
                )
                initial = None
    return result


def parse_report(data: bytes) -> Report:
    # PG text/JSONB cannot represent NUL. The original bytes are archived verbatim.
    text = data.decode("utf-8-sig", errors="replace").replace("\x00", "\ufffd")
    sections, prose = _chapters(text)
    records = list(_rows(prose[""]))
    outcomes = [row[1] for row in records if row[0] in ("处理结果", "agent_report_outcome")]
    outcome = None
    if len(outcomes) == 1 and outcomes[0] in AgentReportOutcome:
        outcome = AgentReportOutcome(outcomes[0])
    binding = next((row[1] for row in records if row[0] == "绑定 Profile"), "")
    invocations = {row[1] for row in records if row[0] == "invocation_id" and row[1]}
    fingerprints = {r[3] for r in records if len(r) == 4 and re.fullmatch(r"[0-9a-f]{64}", r[3])}
    return Report(
        sections=sections,
        outcome=outcome,
        classifications=_classifications(prose, binding),
        candidate_fingerprint=fingerprints.pop() if len(fingerprints) == 1 else None,
        invocation_id=invocations.pop() if len(invocations) == 1 else None,
    )
