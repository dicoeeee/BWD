"""Evidence for re-evaluating a frozen candidate or returning a failed revision."""

from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import EvalBatchManifest, HealingTask
from bwd.ports.eval_service import EvalServicePort

from .manifests import BatchDetail, BatchManifest, BatchSubmit, FrozenPolicy
from .selection import plan_sha256


class FailureTrial(BaseModel):
    run_uuid: str
    sample_id: str
    sample_version: int
    repeat_idx: int | None
    verdict: str
    must_pass: bool
    detail: str
    scope: str
    source_task_id: str | None
    source_scope: str | None


def failures(
    db: Session, service: EvalServicePort, who: TrustedCallerIdentity, batch: BatchDetail
) -> list[FailureTrial]:
    members = {s.sample_id: s for s in batch.frozen_samples}
    result = []
    for run in batch.runs:
        member = members.get(run.sample_id)
        if (
            not member
            or run.arm != "candidate"
            or not run.is_effective_attempt
            or run.eval_verdict is None
            or run.eval_verdict == "pass"
            or member.candidate_sample_version != run.sample_version
        ):
            continue
        sample = service.get_sample_version(run.sample_id, run.sample_version)
        if not sample:
            continue
        scope = (
            "internal-public"
            if sample.product_id == "shared"
            else f"project:{sample.product_id}/{sample.project_id}"
            if sample.project_id
            else f"product:{sample.product_id}"
        )
        task = db.get(HealingTask, sample.source_task_id) if sample.source_task_id else None
        source_scope = f"project:{task.product_id}/{task.project_id}" if task else None
        if not who.can_read(scope) or (
            sample.source_task_id and (not task or not who.can_read(source_scope))
        ):
            continue
        receipt = run.host_receipt
        facts = [f"{sample.language} · {sample.build_tool} · {sample.eval_category_code}"]
        if receipt:
            if receipt.build_exit_code is not None:
                facts.append(f"构建退出码 {receipt.build_exit_code}")
            if receipt.unit_test_count is not None:
                facts.append(f"执行测试 {receipt.unit_test_count} 项")
            if receipt.baseline_test_count is not None:
                facts.append(f"基线测试 {receipt.baseline_test_count} 项")
            if not receipt.same_test_suite_executed:
                facts.append("测试集合与基线不一致")
        else:
            facts.append("缺少候选侧执行回执")
        result.append(
            FailureTrial(
                run_uuid=run.run_uuid,
                sample_id=run.sample_id,
                sample_version=run.sample_version,
                repeat_idx=run.repeat_idx,
                verdict=run.eval_verdict,
                must_pass=member.is_must_pass,
                detail="，".join(facts) or "请核对原评测报告",
                scope=scope,
                source_task_id=sample.source_task_id,
                source_scope=source_scope,
            )
        )
    return result


def latest(db: Session, receipt_id: str) -> str | None:
    return db.scalar(
        select(EvalBatchManifest.batch_run_id)
        .where(
            EvalBatchManifest.is_standard_release.is_(True),
            EvalBatchManifest.s8b_receipt_id == receipt_id,
        )
        .order_by(EvalBatchManifest.created_at.desc(), EvalBatchManifest.batch_run_id.desc())
        .limit(1)
    )


def archive(db: Session, detail: BatchDetail) -> None:
    row = db.get(
        EvalBatchManifest, detail.batch_run_id, with_for_update=True, populate_existing=True
    )
    if row is None:
        raise NotFoundError("Unknown evaluation batch")
    actual = BatchManifest.model_validate(row, from_attributes=True)
    if actual.model_dump() != detail.model_dump(exclude={"runs"}) or not actual.completed_at:
        raise ConflictError("评测结论已变化或尚未完成，请刷新报告。")
    if row.archived_runs_json is None:
        row.archived_runs_json = [r.model_dump(mode="json") for r in detail.runs]


def retry_id(source: str) -> str:
    return "retry-" + uuid5(NAMESPACE_URL, "bwd:rework:" + source).hex


def retry_request(source: BatchDetail) -> BatchSubmit:
    if not source.selection_policy_json:
        raise ConflictError("早期报告缺少冻结的选样策略，请在评测中心重新核对选样。")
    migrations = source.gate_report_json.policy_migrations if source.gate_report_json else ()
    data = source.model_dump(include=set(BatchSubmit.model_fields) - {"batch_run_id"})
    req = BatchSubmit.model_validate(
        data
        | dict(
            batch_run_id=retry_id(source.batch_run_id),
            rules=source.tag_query_rules,
            policy_migrations=[
                dict(
                    sample_id=m.sample_id,
                    baseline_sample_version=m.baseline_version,
                    candidate_sample_version=m.candidate_version,
                    confirmed=True,
                )
                for m in migrations
            ],
        )
    )
    policy = FrozenPolicy.model_validate(source.selection_policy_json)
    return req.model_copy(
        update={"expected_plan_sha256": plan_sha256(req, source, source.frozen_samples, policy)}
    )


def latest_standard_gates(db: Session, receipts: list[str]) -> dict[str, tuple[str, str | None]]:
    result: dict[str, tuple[str, str | None]] = {}
    for receipt, key, status in db.execute(
        select(
            EvalBatchManifest.s8b_receipt_id,
            EvalBatchManifest.batch_run_id,
            EvalBatchManifest.gate_status,
        )
        .where(
            EvalBatchManifest.is_standard_release.is_(True),
            EvalBatchManifest.s8b_receipt_id.in_(receipts),
        )
        .order_by(EvalBatchManifest.created_at.desc(), EvalBatchManifest.batch_run_id.desc())
    ):
        if receipt:
            result.setdefault(receipt, (key, status))
    return result
