"""Resolve release policy once through the existing service's tag and capacity API."""

import hashlib
import json

from bwd.kernel.dtos import Sha256
from bwd.kernel.enums import EvalSampleStatus, ExpectedDisposition
from bwd.kernel.errors import ConflictError
from bwd.ports.eval_service import (
    DatasetReleaseRecord,
    EvalSampleVersionRecord,
    EvalServicePort,
    SampleRef,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
    SampleTagRule,
)

from .manifests import (
    BatchManifest,
    BatchSubmit,
    FrozenPolicy,
    FrozenSample,
    PolicyMigration,
    PreviewRequest,
)
from .tiered import Fence, sample_ref, selection_inputs


def verify_release(service: EvalServicePort, request: BatchSubmit) -> DatasetReleaseRecord:
    release = service.get_dataset_release(request.dataset_version)
    if (release.dataset_version, release.manifest_sha256) != (
        request.dataset_version,
        request.dataset_manifest_sha256,
    ):
        raise ConflictError("Submitted dataset version or manifest digest does not match release")
    return release


class PlanChanged(ConflictError):
    code = "EVAL_PLAN_CHANGED"


def plan_sha256(
    request: PreviewRequest | BatchSubmit,
    workload: SampleTagQueryResponse | BatchManifest,
    samples: tuple[FrozenSample, ...],
    policy: FrozenPolicy | None,
) -> str:
    """Hash exactly the execution inputs that can be reconstructed from a frozen plan."""

    def refs(rows: tuple[SampleRef, ...]) -> list[tuple[str, int]]:
        return sorted((r.sample_id, r.sample_version) for r in rows)

    plan = {
        "version": 1,
        "skill_id": request.skill_id,
        "dataset_version": request.dataset_version,
        "is_standard_release": request.is_standard_release,
        "members": [
            row.model_dump(mode="json") | {"inclusion_reasons": sorted(row.inclusion_reasons)}
            for row in sorted(samples, key=lambda s: s.sample_id)
        ],
        "generic_p0": refs(policy.required_generic_p0_refs) if policy else [],
        "scoped_p0": refs(policy.required_scoped_p0_refs) if policy else [],
        "paired_runs": workload.paired_runs,
        "total_executions": workload.total_executions,
        "estimated_container_hours": workload.estimated_container_hours,
        "available_concurrency": workload.available_concurrency,
        "estimated_p95_minutes": workload.estimated_p95_minutes,
        "p95_estimation_basis": workload.p95_estimation_basis,
    }
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


class PreviewResponse(SampleTagQueryResponse):
    plan_sha256: Sha256
    planned_samples: tuple[FrozenSample, ...]
    applicable_count: int
    required_generic_p0: int
    required_scoped_p0: int


def preview(
    service: EvalServicePort, request: PreviewRequest, cross_tag: str, fence: Fence
) -> PreviewResponse:
    eligible, policy = selection_inputs(fence, service, request, submitting=False)
    result, frozen, _ = _select(service, request, cross_tag, fence, None, eligible, policy)
    return PreviewResponse(
        **result.model_dump(),
        plan_sha256=plan_sha256(request, result, frozen, policy),
        planned_samples=frozen,
        applicable_count=len(eligible),
        required_generic_p0=len(policy.required_generic_p0_refs),
        required_scoped_p0=len(policy.required_scoped_p0_refs),
    )


def select_samples(
    service: EvalServicePort,
    request: PreviewRequest,
    cross_scenario_tag: str,
    fence: Fence | None,
    release: DatasetReleaseRecord | None = None,
) -> tuple[SampleTagQueryResponse, tuple[FrozenSample, ...], FrozenPolicy | None]:
    eligible, policy = (
        selection_inputs(fence, service, request, submitting=release is not None)
        if fence
        else (None, None)
    )
    return _select(service, request, cross_scenario_tag, fence, release, eligible, policy)


def _select(
    service: EvalServicePort,
    request: PreviewRequest,
    cross_scenario_tag: str,
    fence: Fence | None,
    release: DatasetReleaseRecord | None,
    eligible: tuple[SampleRef, ...] | None,
    policy: FrozenPolicy | None,
) -> tuple[SampleTagQueryResponse, tuple[FrozenSample, ...], FrozenPolicy | None]:
    cross_enabled = fence is None or len(fence.skill.supported_entry_scenarios) >= 2
    query = SampleTagQueryRequest(
        dataset_version=request.dataset_version,
        status=request.status,
        rules=request.rules,
        eligible_refs=eligible,
        is_standard_release=request.is_standard_release,
    )
    if policy is None:
        query = query.resolve_release_rules(cross_scenario_tag)
    elif request.is_standard_release:
        if request.status not in (None, EvalSampleStatus.ACTIVE):
            raise ConflictError("A standard release requires active samples")
        rules = list(query.rules)
        required = (*policy.required_generic_p0_refs, *policy.required_scoped_p0_refs)
        if required:
            rules.append(SampleTagRule(filters={"sample_id": tuple(r.sample_id for r in required)}))
        if cross_enabled:
            rules.append(SampleTagRule(filters={"custom_tags": cross_scenario_tag}))
        query = query.model_copy(
            update={
                "is_standard_release": False,
                "rules": tuple(rules),
                "status": EvalSampleStatus.ACTIVE,
            }
        )
    migrations = {m.sample_id: m for m in request.policy_migrations}
    if len(migrations) != len(request.policy_migrations):
        raise ConflictError("Declare each policy migration only once")
    if migrations:
        if request.dataset_version is None:
            raise ConflictError("Policy migration requires a dataset release")
        release = release or service.get_dataset_release(request.dataset_version)
        migrate_rule = SampleTagRule(filters={"sample_id": tuple(migrations)})
        query = query.model_copy(update={"rules": (*query.rules, migrate_rule)})

    result = service.query_samples(query)
    if eligible is not None and not {sample_ref(s) for s in result.deduped_samples}.issubset(
        eligible
    ):
        raise ConflictError("Evaluation service selected a version outside the Skill fence")
    if release:
        members = {ref.sample_id: ref.sample_version for ref in release.sample_manifest}
        if any(members.get(m.sample_id) != m.candidate_sample_version for m in migrations.values()):
            raise ConflictError("Candidate policy version must be the frozen dataset member")
        if any(members.get(s.sample_id) != s.sample_version for s in result.deduped_samples):
            raise ConflictError("Evaluation service selected a version outside the frozen dataset")

    baselines = _verify_migrations(service, result, migrations)
    if fence and any(not fence.includes(b) for b in baselines.values()):
        raise ConflictError("Baseline policy migration outside the Skill fence")
    if baselines:
        samples = tuple(
            s.model_copy(update={"repeats": 1}) if s.sample_id in baselines else s
            for s in result.deduped_samples
        )
        result = SampleTagQueryResponse.from_arm_durations(
            samples, result.dimension_distribution, result.available_concurrency, baselines
        )

    frozen = []
    target_refs, cross_refs, migration_refs = [], [], []
    for sample in result.deduped_samples:
        migration = migrations.get(sample.sample_id)
        reasons = []
        ref = sample_ref(sample)
        if policy:
            if any(rule.matches(sample) for rule in request.rules):
                reasons.append("target")
                target_refs.append(ref)
            if ref in policy.required_generic_p0_refs:
                reasons.append("generic_p0")
            if ref in policy.required_scoped_p0_refs:
                reasons.append("scoped_p0")
            if (
                request.is_standard_release
                and cross_enabled
                and cross_scenario_tag in sample.custom_tags
            ):
                reasons.append("cross_scenario")
                cross_refs.append(ref)
            if migration:
                reasons.append("policy_migration")
                migration_refs.append(ref)
        frozen.append(
            FrozenSample(
                entry_scenario=sample.entry_scenario if policy else None,
                sample_tier=sample.sample_tier if policy else None,
                sample_grade=sample.sample_grade if policy else None,
                inclusion_reasons=tuple(reasons),
                sample_id=sample.sample_id,
                baseline_sample_version=(
                    migration.baseline_sample_version if migration else sample.sample_version
                ),
                candidate_sample_version=sample.sample_version,
                repeats=sample.repeats,
                is_policy_migrated=migration is not None,
                is_must_pass=sample.is_must_pass,
                product_id=sample.product_id,
                baseline_product_id=baselines.get(sample.sample_id, sample).product_id,
            )
        )
    if policy:
        policy = policy.model_copy(
            update=dict(
                target_refs=tuple(target_refs),
                cross_scenario_refs=tuple(cross_refs),
                migration_refs=tuple(migration_refs),
            )
        )
    return result, tuple(frozen), policy


def _verify_migrations(
    service: EvalServicePort, result: SampleTagQueryResponse, migrations: dict[str, PolicyMigration]
) -> dict[str, EvalSampleVersionRecord]:
    selected = {(s.sample_id, s.sample_version): s for s in result.deduped_samples}
    baselines: dict[str, EvalSampleVersionRecord] = {}
    for key, migration in migrations.items():
        candidate = selected.get((key, migration.candidate_sample_version))
        if candidate is None:
            raise ConflictError("Migrated sample is not eligible in this dataset")
        # The candidate is the immutable version returned by query_samples for the release.
        baseline = service.get_sample_version(key, migration.baseline_sample_version)
        if (
            baseline.source_task_id is not None
            and baseline.expected_disposition == ExpectedDisposition.MUST_FIX
            and (baseline.repro_env_meta is None or not baseline.repro_verified)
        ):
            raise ConflictError(
                "Production must-fix baseline requires version-specific reproduction"
            )
        if (baseline.expected_disposition, baseline.expected_route) == (
            candidate.expected_disposition,
            candidate.expected_route,
        ):
            raise ConflictError("Migration requires a policy change in disposition or route")
        baselines[key] = baseline
    return baselines
