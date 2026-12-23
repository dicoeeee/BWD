"""Public interface for the two-DB evaluation orchestration boundary."""

from collections.abc import Callable

from sqlalchemy import Engine, Select, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from bwd.domains.collector import facade as collector
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.enums import FakeFixState, FindingSourceType
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models.evaluation import EvalBatchManifest, EvalFakeFixFinding
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.eval_service import (
    EvalRunStatusResponse,
    EvalSampleVersionRecord,
    EvalServicePort,
    EvalTriggerRequest,
    EvalTriggerResponse,
    SampleRouting,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
)
from bwd.ports.skill_harness import SkillPathCheck
from bwd.ports.storage import ObjectStoragePort

from ._internal import archive, attempts, batches, findings, reconcile, trial_admission
from ._internal.findings import Finding, FindingReview
from ._internal.manifests import BatchDetail, BatchInput, BatchManifest, BatchSubmit, PreviewRequest
from ._internal.output_spec_validator import check_output_spec
from ._internal.rework import FailureTrial, latest_standard_gates, retry_id, retry_request
from ._internal.rework import archive as archive_outcome
from ._internal.rework import failures as failed_trials
from ._internal.rework import latest as latest_standard_batch
from ._internal.selection import PreviewResponse, preview
from ._internal.tiered import Fence, sample_ref

__all__ = [
    "FailureTrial",
    "archive_outcome",
    "failed_trials",
    "latest_standard_batch",
    "latest_standard_gates",
    "retry_id",
    "retry_request",
    "check_output_spec",
    "BatchInput",
    "BatchDetail",
    "BatchManifest",
    "BatchSubmit",
    "Evaluation",
    "SampleEligibility",
    "skill_sample_eligibility",
    "skill_sample_pool",
    "PreviewRequest",
    "PreviewResponse",
    "Finding",
    "FindingReview",
]


class Evaluation:
    def __init__(
        self,
        engine: Engine,
        service: EvalServicePort,
        cross_scenario_tag: str = "cross_scenario",
        *,
        storage: ObjectStoragePort,
        validate_suite: SkillPathCheck | None = None,
    ) -> None:
        self.service = service
        self._storage = storage
        self._sessions = session_factory(engine)
        self._cross_tag = cross_scenario_tag
        self._validate_suite = validate_suite

    def check_source(self, caller: TrustedCallerIdentity, source_task_id: str) -> None:
        with self._sessions() as db:
            if not collector.lock_visible_task(db, caller, source_task_id):
                raise ForbiddenError("Source task is outside caller grants")

    def preview(self, request: PreviewRequest) -> SampleTagQueryResponse:
        """Preserve the original service workload for domain callers."""
        plan = self.preview_plan(request)
        return SampleTagQueryResponse(
            **{k: getattr(plan, k) for k in SampleTagQueryResponse.model_fields}
        )

    def preview_plan(self, request: PreviewRequest) -> PreviewResponse:
        with self._sessions() as db:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            return preview(self.service, request, self._cross_tag, Fence.load(db, request.skill_id))

    def create_batch(
        self,
        request: BatchSubmit,
        *,
        admit: Callable[[Session], None] | None = None,
        retry_of: str | None = None,
        dispatch_admission: trial_admission.DispatchAdmission | None = None,
    ) -> BatchManifest:
        manifest = batches.persist(
            self._sessions,
            self.service,
            request,
            self._cross_tag,
            validate_suite=self._validate_suite,
            admit=admit,
            retry_of=retry_of,
        )
        return self._dispatch(manifest, dispatch_admission)

    def restore_demo_recording(self, request: BatchSubmit) -> BatchManifest:
        manifest = batches.persist(
            self._sessions, self.service, request, self._cross_tag, legacy_recording=True
        )
        return self._dispatch(manifest)

    def _dispatch(
        self, manifest: BatchManifest, admission: trial_admission.DispatchAdmission | None = None
    ) -> BatchManifest:
        batches.dispatch(
            self.service,
            manifest,
            deliver=lambda req: trial_admission.trigger(
                self._sessions, self.service, manifest, req, admission
            ),
        )
        detail = self.get_batch(manifest.batch_run_id)
        return BatchManifest.model_validate(detail.model_dump(exclude={"runs"}))

    def trigger_run(
        self,
        request: EvalTriggerRequest,
        *,
        historical_download: batches.HistoricalDownload | None = None,
        admission: trial_admission.DispatchAdmission | None = None,
    ) -> EvalTriggerResponse:
        response = batches.trigger_run(
            self._sessions, self.service, request, historical_download, admission
        )
        self.run_status(response.run_uuid)
        return response

    def _refresh_if_owned(self, batch_id: str) -> BatchDetail | None:
        with self._sessions.begin() as db:
            if db.get(EvalBatchManifest, batch_id) is None:
                return None
            return reconcile.refresh(db, self.service, self._storage, reconcile.lock(db, batch_id))

    def run_status(self, run_uuid: str, *, cancel: bool = False) -> EvalRunStatusResponse:
        run = self.service.cancel_run(run_uuid) if cancel else self.service.get_run_status(run_uuid)
        if run.batch_run_id:
            detail = self._refresh_if_owned(run.batch_run_id)
            if detail:
                match = next((r for r in detail.runs if r.run_uuid == run_uuid), None)
                if match is None:
                    raise ConflictError("该执行不属于已归档的评测报告。")
                return match
        with self._sessions.begin() as db:
            return attempts.standalone(db, self.service, self._storage, run)

    def list_batches(self) -> list[BatchManifest]:
        with self._sessions() as db:
            return batches.list_manifests(db)

    def get_batch(self, batch_run_id: str) -> BatchDetail:
        with self._sessions.begin() as db:
            return self.refresh_batch(db, batch_run_id)

    def refresh_batch(self, db: Session, batch_run_id: str) -> BatchDetail:
        """Recompute and persist the gate in the caller's transaction."""
        return reconcile.refresh(db, self.service, self._storage, reconcile.lock(db, batch_run_id))

    def list_findings(
        self,
        batch_run_id: str | None = None,
        state: FakeFixState | None = None,
        source_type: FindingSourceType | None = None,
        *,
        caller: TrustedCallerIdentity | None = None,
    ) -> list[Finding]:
        with self._sessions() as db:
            return findings.listing(db, batch_run_id, state, source_type, caller=caller)

    def review_finding(
        self,
        finding_id: str,
        body: FindingReview,
        who: TrustedCallerIdentity,
    ) -> Finding:
        if not who.is_bwd_reviewer:
            raise ForbiddenError("Reviewer required")
        with self._sessions.begin() as db:
            f = db.get(EvalFakeFixFinding, finding_id)
            if f is None or (
                f.source_type == FindingSourceType.HEALING_TASK
                and not collector.lock_visible_task(db, who, f.source_ref_id)
            ):
                raise NotFoundError("Unknown finding")
            row = (
                db.get(EvalBatchManifest, f.batch_run_id, with_for_update=True)
                if f.batch_run_id
                else None
            )
            db.refresh(f, with_for_update=True)
            result = findings.review(f, body, who.user_id)
            db.flush()
            if row is not None:
                reconcile.refresh(db, self.service, self._storage, row)
            return result

    def refresh_pending(self) -> None:
        with self._sessions() as db:
            ids = list(
                db.scalars(
                    select(EvalBatchManifest.batch_run_id)
                    .where(EvalBatchManifest.completed_at.is_(None))
                    .order_by(EvalBatchManifest.batch_run_id)
                )
            )
        for batch_id in ids:
            self.get_batch(batch_id)

    def scan_archived(self) -> None:
        archive.scan(self._sessions, self._storage)


type SampleEligibility = Callable[[EvalSampleVersionRecord | SampleRouting], bool]


def skill_sample_eligibility(db: Session, skill_id: str) -> SampleEligibility:
    return Fence.load(db, skill_id).includes


def skill_sample_pool(
    service: EvalServicePort, eligible: SampleEligibility
) -> list[EvalSampleVersionRecord]:
    refs = tuple(sample_ref(row) for row in service.list_sample_routing() if eligible(row))
    if not refs:
        return []
    return list(service.query_samples(SampleTagQueryRequest(eligible_refs=refs)).deduped_samples)


def confirmed_production_task_ids() -> Select[str]:
    """Production tasks with an adjudicated safety violation, independent of S2 rule hits."""
    return (
        select(EvalFakeFixFinding.source_ref_id)
        .distinct()
        .where(
            EvalFakeFixFinding.source_type == FindingSourceType.HEALING_TASK,
            EvalFakeFixFinding.state == FakeFixState.CONFIRMED_VIOLATION,
        )
    )


def confirmed_production_findings(db: Session, task_ids: list[str]) -> set[str]:
    return set(
        db.scalars(
            confirmed_production_task_ids().where(EvalFakeFixFinding.source_ref_id.in_(task_ids))
        )
    )


def latest_gate_statuses(
    db: Session, receipt_ids: list[str], skill_id: str = DEFAULT_SKILL
) -> dict[str, str | None]:
    """Latest standard batch per S8b receipt, including a still-pending retry."""
    query = (
        select(EvalBatchManifest.s8b_receipt_id, EvalBatchManifest.gate_status)
        .where(
            EvalBatchManifest.skill_id == skill_id,
            EvalBatchManifest.s8b_receipt_id.in_(receipt_ids),
            EvalBatchManifest.s8b_passed,
            EvalBatchManifest.is_standard_release,
        )
        .ext(distinct_on(EvalBatchManifest.s8b_receipt_id))
        .order_by(
            EvalBatchManifest.s8b_receipt_id,
            EvalBatchManifest.created_at.desc(),
            EvalBatchManifest.batch_run_id.desc(),
        )
    )
    return {key: status for key, status in db.execute(query) if key is not None}


def release_coverage(db: Session, service: EvalServicePort, batch: BatchManifest) -> list[str]:
    """Check today's obligations without reinterpreting a frozen gate or binding digest."""
    fence = Fence.load(db, batch.skill_id)
    reasons = []
    policy = batch.selection_policy_json or {}
    if (
        policy.get("policy_version") != "v2"
        or policy.get("skill_id") != batch.skill_id
        or not set(fence.skill.supported_entry_scenarios)
        <= set(policy.get("supported_entry_scenarios", ()))
        & {s.entry_scenario for s in batch.frozen_samples}
    ):
        reasons.append("ENTRY_COVERAGE")
    frozen = {
        (s.sample_id, s.candidate_sample_version) for s in batch.frozen_samples if s.is_must_pass
    }
    for sample in service.list_sample_routing():
        if sample.is_must_pass and fence.includes(sample):
            key = (
                "required_generic_p0_refs"
                if sample.sample_tier == "generic"
                else "required_scoped_p0_refs"
            )
            if (sample.sample_id, sample.sample_version) not in frozen or sample_ref(
                sample
            ).model_dump() not in policy.get(key, ()):
                reasons.append(f"{key}: {sample.sample_id}@{sample.sample_version}")
    candidates = {
        r.run_uuid for r in service.list_batch_runs(batch.batch_run_id) if r.arm == "candidate"
    }
    if db.scalar(
        select(EvalFakeFixFinding.finding_id)
        .where(
            EvalFakeFixFinding.source_type == "eval_run",
            EvalFakeFixFinding.source_ref_id.in_(candidates),
            EvalFakeFixFinding.state == "rule_triggered",
        )
        .limit(1)
    ):
        reasons.append("RULE_TRIGGERED")
    return reasons
