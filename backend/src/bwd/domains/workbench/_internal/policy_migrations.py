"""Compare effective enterprise policies and attest to immutable evaluation sample versions."""

from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import skill_sample_pool
from bwd.kernel.enums import ExpectedDisposition, ExpectedRoute
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import HealingTask, ImprovementProposal
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.common import JsonObject
from bwd.ports.eval_service import EvalSampleVersionRecord, EvalServicePort

from . import s8_checks as sc
from .proposal_types import Migration, VersionPair

type Project = tuple[str, str]
type Scope = Project | None
type Policy = tuple[ExpectedDisposition, ExpectedRoute]


def _policy(row: sc.Category | EvalSampleVersionRecord) -> Policy:
    return row.expected_disposition, row.expected_route


def _effective(categories: dict[str, sc.Category], code: str) -> Policy | None:
    while code:
        if code in categories:
            return _policy(categories[code])
        code = code.rpartition("/")[0]
    return None


class Profiles:
    def __init__(self, tree: Path):
        self.root = sc.categories((tree / sc.PROFILE).read_bytes())
        self.tree = tree
        self.projects: dict[Project, dict[str, sc.Category]] = {}

    def local(self, project: Scope) -> dict[str, sc.Category]:
        if project is None:
            return self.root
        if project not in self.projects:
            file = self.tree.joinpath("projects", *project, sc.PROFILE)
            self.projects[project] = sc.categories(file.read_bytes()) if file.exists() else {}
        return self.projects[project]

    def codes(self, project: Scope) -> set[str]:
        return self.root.keys() | self.local(project).keys()

    def policy(self, project: Scope, code: str) -> Policy | None:
        return _effective(self.local(project), code) or _effective(self.root, code)


def _scope(path: str) -> Scope:
    parts = Path(path).parts
    return (parts[1], parts[2]) if len(parts) == 4 and parts[0] == "projects" else None


def _project(sample: EvalSampleVersionRecord, tasks: dict[str, Project]) -> Scope:
    if sample.source_task_id:
        project = tasks.get(sample.source_task_id)
        return project if project and project[0] == sample.product_id else None
    if sample.project_id is not None:
        return sample.product_id, sample.project_id
    # Curated fixtures carry their project in scoring metadata. Production scope is collector-owned.
    scoring = sample.scoring_spec_json
    name = scoring.get("project_id", scoring.get("project", scoring.get("module")))
    return (sample.product_id, name) if isinstance(name, str) and name else None


def _migration(
    sample: EvalSampleVersionRecord, old: Policy, new: Policy, service: EvalServicePort
) -> Migration:
    version = sample.sample_version
    previous, following = version, version + 1
    if _policy(sample) != old:
        for v in range(version - 1, 0, -1):
            if _policy(service.get_sample_version(sample.sample_id, v)) == old:
                previous = v
                if _policy(sample) == new:
                    following = version
                break
    return Migration(
        sample_id=sample.sample_id,
        baseline_sample_version=previous,
        candidate_sample_version=following,
        old_expected_disposition=old[0],
        old_expected_route=old[1],
        new_expected_disposition=new[0],
        new_expected_route=new[1],
    )


def plan(
    db: Session, paths: Sequence[str], base: Path, candidate: Path, service: EvalServicePort
) -> tuple[bool, dict[str, Migration]]:
    scopes = {_scope(p) for p in paths if Path(p).name == sc.PROFILE}
    if not scopes:
        return False, {}
    before, after = Profiles(base), Profiles(candidate)
    # Inherited policy is constant below each declared category until the next override.
    if all(
        before.policy(scope, code) == after.policy(scope, code)
        for scope in scopes
        for code in before.codes(scope) | after.codes(scope)
    ):
        return False, {}
    samples = skill_sample_pool(db, service, DEFAULT_SKILL)
    sources = {s.source_task_id for s in samples if s.source_task_id}
    tasks = (
        {
            key: (product, project)
            for key, product, project in db.execute(
                select(
                    HealingTask.healing_task_id, HealingTask.product_id, HealingTask.project_id
                ).where(
                    HealingTask.healing_task_id.in_(sources), HealingTask.skill_id == DEFAULT_SKILL
                )
            )
        }
        if sources
        else {}
    )
    affected = {}
    for sample in samples:
        project = _project(sample, tasks)
        if None not in scopes and project not in scopes:
            continue
        code = sample.eval_category_code
        old = before.policy(project, code)
        new = after.policy(project, code)
        if old == new:
            continue
        if new is None:
            raise ValueError(
                "Removed classification has active samples and no surviving disposition"
            )
        old = old or _policy(sample)
        if old != new:
            affected[sample.sample_id] = _migration(sample, old, new, service)
    return True, affected


def _ban_rules(tree: Path, path: str) -> set[str]:
    file = tree / path
    if _scope(path) and not file.exists():
        file = tree / sc.POLICY
    return set(sc.Policy.model_validate_json(file.read_bytes()).ban_rules)


def metadata(
    db: Session,
    row: ImprovementProposal,
    base: Path,
    candidate: Path,
    service: EvalServicePort,
    *,
    enterprise: bool,
) -> None:
    paths = row.target_files if enterprise else []
    changes, affected = plan(db, paths, base, candidate, service)
    risk = "medium"
    if row.improvement_layer == "bwd_knowledge" or {Path(p).name for p in paths} == {sc.GUIDE}:
        risk = "low"
    if changes or any(
        Path(p).name == sc.OUTPUT
        or (Path(p).name == sc.POLICY and _ban_rules(base, p) - _ban_rules(candidate, p))
        for p in paths
    ):
        risk = "high"
    row.risk_level = risk
    row.modifies_profile_disposition = changes
    row.affected_eval_sample_ids = sorted(affected)
    row.recommended_eval_tags = row.recommended_eval_tags | {
        "policy_migrations": [affected[k].model_dump(mode="json") for k in sorted(affected)]
    }


def _verify_pair(m: Migration, service: EvalServicePort) -> None:
    if m.baseline_sample_version >= m.candidate_sample_version:
        raise ConflictError("The policy baseline must precede the candidate version")
    try:
        old = service.get_sample_version(m.sample_id, m.baseline_sample_version)
        new = service.get_sample_version(m.sample_id, m.candidate_sample_version)
    except NotFoundError as exc:
        raise ConflictError("The referenced policy sample versions must exist") from exc
    if _policy(old) != (m.old_expected_disposition, m.old_expected_route) or _policy(new) != (
        m.new_expected_disposition,
        m.new_expected_route,
    ):
        raise ConflictError("The referenced sample expectations differ from the Profile")


def confirm(
    row: ImprovementProposal,
    ids: tuple[str, ...],
    service: EvalServicePort,
    versions: tuple[VersionPair, ...],
) -> None:
    items = [
        Migration.model_validate(m) for m in row.recommended_eval_tags.get("policy_migrations", [])
    ]
    if set(ids) != {m.sample_id for m in items}:
        raise ConflictError("Confirm the affected sample version pairs before approval")
    pairs = {p.sample_id: p for p in versions}
    if len(pairs) != len(versions) or not pairs.keys() <= set(ids):
        raise ConflictError("Declare one version pair per affected sample")
    for m in items:
        if pair := pairs.get(m.sample_id):
            m.baseline_sample_version = pair.baseline_sample_version
            m.candidate_sample_version = pair.candidate_sample_version
        _verify_pair(m, service)
        m.confirmed = True
    row.recommended_eval_tags = row.recommended_eval_tags | {
        "policy_migrations": [m.model_dump(mode="json") for m in items]
    }


def merged(
    db: Session,
    rows: Sequence[ImprovementProposal],
    repo: str,
    base: Path,
    candidate: Path,
    service: EvalServicePort,
) -> list[JsonObject]:
    paths = [
        p
        for row in rows
        if row.recommended_eval_tags["target_repo"] == repo
        for p in row.target_files
    ]
    _, final = plan(db, paths, base, candidate, service)
    approved: dict[str, Migration] = {}
    for row in rows:
        for raw in row.recommended_eval_tags.get("policy_migrations", ()):
            m = Migration.model_validate(raw)
            if not m.confirmed or approved.setdefault(m.sample_id, m) != m:
                raise ConflictError("Conflicting approvals for the merged Profile")
    if final.keys() != approved.keys():
        raise ConflictError("Merged Profile changes the set of approved sample migrations")
    for key, m in approved.items():
        expected = final[key]
        if (
            m.old_expected_route,
            m.old_expected_disposition,
            m.new_expected_route,
            m.new_expected_disposition,
        ) != (
            expected.old_expected_route,
            expected.old_expected_disposition,
            expected.new_expected_route,
            expected.new_expected_disposition,
        ):
            raise ConflictError("Merged Profile differs from the confirmed policy migration")
        _verify_pair(m, service)
    return [approved[k].model_dump(mode="json") for k in sorted(approved)]
