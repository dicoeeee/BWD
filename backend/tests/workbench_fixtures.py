import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from bwd.kernel.models import (
    AttributionCard,
    HealingRound,
    HealingTask,
    ProblemPattern,
    RoundClassification,
)

WEEK = "2026-W48"
MONDAY = datetime.fromisocalendar(2026, 48, 1).replace(tzinfo=UTC)
API = "/api/v1/workbench"
REVIEW = {"x-bwd-user": "reviewer"}


class RecordingAgent:
    def __init__(self):
        self.attributions = []
        self.matches = []
        self.confirm = True

    def run_structured_task(self, task_kind, prompt, context_files, output_schema, timeout_sec=120):
        evidence = prompt + "".join(path.read_text() for path in context_files)
        if task_kind == "pattern_match":
            self.matches.append(evidence)
            return {"same_fix": self.confirm}
        assert task_kind == "attribution"
        self.attributions.append(evidence)
        return {
            "disposition_verdict": "repair_failed",
            "attribution_type": "rule_defect",
            "root_cause": "本地验证遗漏目标工具链",
            "failed_step": "验证",
            "outer_verify_gap": "目标工具链",
            "correct_approach": "核对目标版本",
            "improvement_target": {
                "layer": "generic_skill",
                "location": "验证章节",
                "description": "补充版本对照",
            },
            "confidence": "low" if "uncertain-tool" in evidence else "high",
        }


def task(
    db,
    key,
    *,
    category="build",
    fp="compiler incompatible",
    days=0,
    rounds=1,
    tags=(),
    final="failed",
    first_outer="failed",
    scheduler="completed",
    product="alpha",
    project="core",
    release="R1",
    version="v1",
    disposition="standard_flow",
):
    row = HealingTask(
        healing_task_id=key,
        product_id=product,
        project_id=project,
        lineage_id="lin_" + key,
        entry_scenario="mr_pipeline",
        log_source="ba",
        skill_runtime_context="inline_ci_job",
        skill_version=version,
        case_source_type="unqueried",
        outer_final_status=final,
        diff_extract_status="not_applicable_skip",
        signal_tags=list(tags),
        release_id=release,
        task_started_at=MONDAY + timedelta(days=days),
        repro_env_meta={
            "expected_failure_fingerprint": fp,
            "container_image_ref": "ci:v1",
            "repro_build_cmd": "build",
            "preexisting_dirty_files": [],
        },
    )
    db.add(row)
    db.flush()
    for n in range(1, rounds + 1):
        db.add(
            HealingRound(
                healing_task_id=key,
                round_no=n,
                invocation_id=f"{key}/{n}",
                outer_verify_status=first_outer if n == 1 else final,
                scheduler_exit_reason=scheduler,
                parsed_report_sections={"2": fp, "5": "工具链核对记录"},
            )
        )
    db.flush()
    if category:
        for n in range(1, rounds + 1):
            classification(db, key, n, 1, category, disposition)
    return row


def classification(db, key, n, obj, category, disposition="standard_flow"):
    db.add(
        RoundClassification(
            healing_task_id=key,
            round_no=n,
            failure_object_idx=obj,
            profile_id="build",
            profile_version="v1",
            primary_category=category,
            final_path=category,
            all_categories=[category],
            selected_disposition=disposition,
        )
    )


def card(db, key):
    return db.scalars(select(AttributionCard).filter_by(healing_task_id=key)).one()


def pattern(db, key, fp="compiler incompatible", status="persistent", category="build"):
    row = ProblemPattern(
        pattern_id=key,
        primary_category=category,
        title=key,
        representative_fingerprint=fp,
        attribution_type="rule_defect",
        improvement_layer="generic_skill",
        status=status,
    )
    db.add(row)
    return row


def evidence_text(row):
    return json.dumps(row.evidence_refs, ensure_ascii=False)
