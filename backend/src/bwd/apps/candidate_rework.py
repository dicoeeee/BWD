"""Coordinate the evaluation, workbench and release facades at the candidate boundary."""

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from bwd.apps.s8_gate import bind_candidate
from bwd.domains.evaluation import facade as ev
from bwd.domains.release.facade import candidate_release
from bwd.domains.workbench import facade as wb
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import GateStatus
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models import EvalBatchManifest, S8CheckReceipt


class ReworkOptions(BaseModel):
    batch_run_id: str
    s8b_receipt_id: str | None
    gate_status: GateStatus | None
    proposals: list[wb.RepairProposal] = Field(default_factory=list)
    failures: list[ev.FailureTrial] = Field(default_factory=list)
    returned: wb.ReturnRecord | None = None
    latest_batch_id: str | None = None
    retry_batch_id: str | None = None
    release_id: str | None = None
    message: str | None = None
    can_resume: bool = False
    can_retry: bool = False
    can_return: bool = False


def reviewer(who: TrustedCallerIdentity) -> None:
    if not who.is_bwd_reviewer:
        raise ForbiddenError("需要审核人权限。")


class CandidateRework:
    def __init__(self, evaluation: ev.Evaluation, proposals: wb.Proposals):
        self.evaluation, self.proposals = evaluation, proposals

    def options(self, who: TrustedCallerIdentity, key: str) -> ReworkOptions:
        batch = self.evaluation.get_batch(key)
        result = ReworkOptions(
            batch_run_id=key, s8b_receipt_id=batch.s8b_receipt_id, gate_status=batch.gate_status
        )
        if not batch.is_standard_release or not batch.s8b_receipt_id:
            result.message = "这份报告没有关联标准候选。"
            return result
        try:
            candidate = self.proposals.lookup(who, batch.s8b_receipt_id, inspect_returned=True)
        except (ConflictError, NotFoundError):
            result.message = "当前可见材料没有可核对的合并验证回执。"
            return result
        with self.proposals.sessions() as db:
            owner = wb.authorized(db, candidate.skill_id, who)
            receipt = db.get_one(S8CheckReceipt, candidate.receipt_id)
            result.latest_batch_id = ev.latest_standard_batch(db, candidate.receipt_id)
            retry = db.get(EvalBatchManifest, ev.retry_id(key))
            if retry and retry.retry_of_batch_id == key:
                result.retry_batch_id = retry.batch_run_id
                result.can_resume = (
                    owner.status == "active"
                    and who.is_bwd_reviewer
                    and retry.completed_at is None
                    and not receipt.returned_for_rework_json
                )
            result.proposals = self.proposals.return_inputs(db, self.proposals.cfg, who, candidate)
            result.release_id = candidate_release(db, candidate.skill_id, candidate.candidate_tag)
            result.failures = ev.failed_trials(db, self.evaluation.service, who, batch)
            if receipt.returned_for_rework_json:
                visible = self.proposals.return_origins(
                    db, self.proposals.cfg, who, candidate.skill_id, [receipt.receipt_id]
                )
                if visible:
                    result.returned = visible[0]
                result.message = "该候选已退回修改。旧报告和验证回执已保留。"
            elif owner.status != "active":
                result.message = "该 Skill 已归档，评测报告仅供查阅。"
            elif result.release_id:
                result.message = "候选已有发布记录，请先核实发布结果。"
            elif result.latest_batch_id != key:
                result.message = "该候选已有更新的标准评测。"
            elif not batch.completed_at:
                result.message = "评测仍在执行，请等待候选侧执行回执。"
            elif not who.is_bwd_reviewer:
                result.message = "由审核人决定重新评测或退回修改。"
            elif batch.gate_status == "INCONCLUSIVE":
                result.can_retry = batch.selection_policy_json is not None
                result.message = (
                    "补齐运行材料后，使用原候选和冻结选样另建一次评测。"
                    if result.can_retry
                    else "早期报告缺少冻结选样记录。"
                )
            elif batch.gate_status == "BLOCK":
                result.can_return = bool(
                    result.proposals
                    and any(t.verdict == "capability_fail" for t in result.failures)
                )
                if not result.can_return:
                    result.message = "缺少可核对的失败样本或原提案修订记录。"
        return result

    def repeat(
        self, who: TrustedCallerIdentity, key: str, body: wb.ReceiptRequest
    ) -> ev.BatchManifest:
        reviewer(who)
        source = self.evaluation.get_batch(key)
        if not source.is_standard_release or source.s8b_receipt_id != body.s8b_receipt_id:
            raise ConflictError("评测与候选回执不匹配。")
        candidate = self.proposals.lookup(who, body.s8b_receipt_id, inspect_returned=True)
        if source.gate_status != "INCONCLUSIVE" or not source.completed_at:
            raise ConflictError("仅已完成且证据不足的报告可重新评测同一候选。")
        with self.proposals.sessions() as read:
            wb.authorized(read, candidate.skill_id, who, active=True)
        request = bind_candidate(ev.retry_request(source), candidate)

        def admit(db: Session) -> None:
            ev.archive_outcome(db, source)
            self.proposals.lookup(who, body.s8b_receipt_id, admission=db)
            if ev.latest_standard_batch(db, candidate.receipt_id) != key or candidate_release(
                db, candidate.skill_id, candidate.candidate_tag
            ):
                raise ConflictError("该候选已有新的标准评测或发布记录，请刷新报告。")

        return self.evaluation.create_batch(
            request,
            admit=admit,
            retry_of=key,
            dispatch_admission=lambda db, m: self.proposals.permits_trial(
                db, who, m.skill_id, m.s8b_receipt_id
            ),
        )

    def withdraw(
        self, who: TrustedCallerIdentity, key: str, body: wb.ReturnRequest
    ) -> wb.ReturnRecord:
        reviewer(who)
        source = self.evaluation.get_batch(key)
        if not source.is_standard_release or source.s8b_receipt_id != body.s8b_receipt_id:
            raise ConflictError("评测与候选回执不匹配。")
        candidate = self.proposals.lookup(who, body.s8b_receipt_id, inspect_returned=True)
        with self.proposals.sessions() as read:
            trials = {
                t.run_uuid: t for t in ev.failed_trials(read, self.evaluation.service, who, source)
            }
        with self.proposals.sessions.begin() as db:
            wb.authorized(db, candidate.skill_id, who, active=True)
            ev.archive_outcome(db, source)
            receipt = db.get_one(
                S8CheckReceipt, candidate.receipt_id, with_for_update=True, populate_existing=True
            )
            if receipt.returned_for_rework_json:
                authorized = self.proposals.return_origins(
                    db, self.proposals.cfg, who, candidate.skill_id, [receipt.receipt_id]
                )
                if not authorized:
                    raise NotFoundError("Unknown evaluation evidence")
                saved = authorized[0]
                if (
                    saved.batch_run_id == key
                    and saved.actor == who.user_id
                    and saved.reason == body.reason
                    and saved.proposals == list(body.proposals)
                    and [f.run_uuid for f in saved.failures] == list(body.run_ids)
                ):
                    return saved
                raise ConflictError("该候选已有退回记录，请刷新报告。")
            if (
                source.gate_status != "BLOCK"
                or ev.latest_standard_batch(db, receipt.receipt_id) != key
            ):
                raise ConflictError("退回需要该候选最新标准评测的阻断结论，请刷新报告。")
            if release_id := candidate_release(db, candidate.skill_id, candidate.candidate_tag):
                raise ConflictError(
                    "该候选正在发布或已生效，请先核实发布记录。", detail={"release_id": release_id}
                )
            if len(set(body.run_ids)) != len(body.run_ids) or not all(
                k in trials for k in body.run_ids
            ):
                raise ConflictError("请核对本报告中可见的候选侧失败样本。")
            if not any(trials[k].verdict == "capability_fail" for k in body.run_ids):
                raise ConflictError(
                    "退回至少需要一条已确认能力失败的候选执行，材料缺失或待核实的运行不能单独作为依据。"
                )
            return self.proposals.return_revisions(
                db,
                self.proposals.cfg,
                who,
                receipt,
                candidate,
                key,
                body,
                [trials[k] for k in body.run_ids],
            )
