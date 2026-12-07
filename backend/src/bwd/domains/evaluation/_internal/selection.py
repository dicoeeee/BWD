"""Resolve release policy once through the existing service's tag and capacity API."""

from bwd.kernel.enums import ExpectedDisposition
from bwd.kernel.errors import ConflictError
from bwd.ports.eval_service import (
    DatasetReleaseRecord,
    EvalSampleVersionRecord,
    EvalServicePort,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
    SampleTagRule,
)

from .manifests import BatchSubmit, FrozenSample, PolicyMigration, PreviewRequest


def verify_release(service: EvalServicePort, request: BatchSubmit) -> DatasetReleaseRecord:
    release = service.get_dataset_release(request.dataset_version)
    if (release.dataset_version, release.manifest_sha256) != (
        request.dataset_version,
        request.dataset_manifest_sha256,
    ):
        raise ConflictError("Submitted dataset version or manifest digest does not match release")
    return release


def select_samples(
    service: EvalServicePort,
    request: PreviewRequest,
    cross_scenario_tag: str,
    release: DatasetReleaseRecord | None = None,
) -> tuple[SampleTagQueryResponse, tuple[FrozenSample, ...]]:
    query = SampleTagQueryRequest(
        dataset_version=request.dataset_version,
        status=request.status,
        rules=request.rules,
        is_standard_release=request.is_standard_release,
    ).resolve_release_rules(cross_scenario_tag)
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
    if release:
        members = {ref.sample_id: ref.sample_version for ref in release.sample_manifest}
        if any(members.get(m.sample_id) != m.candidate_sample_version for m in migrations.values()):
            raise ConflictError("Candidate policy version must be the frozen dataset member")
        if any(members.get(s.sample_id) != s.sample_version for s in result.deduped_samples):
            raise ConflictError("Evaluation service selected a version outside the frozen dataset")

    baselines = _verify_migrations(service, result, migrations)
    if baselines:
        samples = tuple(
            s.model_copy(update={"repeats": 1}) if s.sample_id in baselines else s
            for s in result.deduped_samples
        )
        result = SampleTagQueryResponse.from_arm_durations(
            samples, result.dimension_distribution, result.available_concurrency, baselines
        )

    frozen = []
    for sample in result.deduped_samples:
        migration = migrations.get(sample.sample_id)
        frozen.append(
            FrozenSample(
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
    return result, tuple(frozen)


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
