"""Supplement the disposable multi-Skill profile with equal-volume trend histories."""

from seed_registry import LOCAL
from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import card, classification, pattern, task

from bwd.apps.bootstrap import build_auth, build_workbench
from bwd.domains.workbench.facade import EvidenceDecision
from bwd.kernel.enums import EvidenceVerdict
from bwd.kernel.models import AttributionCard, HealingRound, HealingTask, ProblemPattern, RoundClassification


def add_evidence_week(engine, settings):
    week, owner, skill = "2026-W30", "PAT-WB17", "ci-self-healing"
    with Session(engine) as db, db.begin():
        pattern(db, owner).title = "本地验证通过，合并流水线仍然编译失败"
        db.flush()
        for i in range(50):
            key = f"WB17-{i:02}"
            task(db, key, days=-126, rounds=2 if i < 6 else 1)
            if i >= 6:
                continue
            evidence = "本地 JDK 17，目标镜像 JDK 11。" if i < 2 else (
                "两侧均为 JDK 17，外验缺少所需构件。" if i == 2 else "等待外验报告。")
            db.get_one(HealingRound, (key, 2)).parsed_report_sections = {"5": evidence}
            db.add(AttributionCard(card_id=key, healing_task_id=key, pattern_id=owner,
                primary_category="build", disposition_verdict="repair_failed", attribution_type="rule_defect",
                root_cause="内外层 JDK 差异", correct_approach="核对目标镜像", improvement_target={"layer":"generic_skill"},
                error_fingerprint="jdk", confidence="medium", sampled_for_audit_week=week if i == 2 else None))
        # Scope mixed lookup records to the ticket's own evidence week.
        card(db, "WB17-05").evidence_refs = [
            {"kind": "round", "round_no": 1}, {"kind": "round", "round_no": 2},
        ]
        second = db.get_one(HealingRound, ("WB17-05", 2))
        second.case_access_records = [
            *second.case_access_records,
            {"case_source_id": "bwd-kb", "hit_count": 0, "snapshot_id": "kb-empty"},
            {"case_source_id": "corp-wiki"},
            {"case_source_id": "corp-wiki", "hit_count": 2},
            {"case_source_id": "corp-wiki", "page_id": "wiki-build-policy", "revision": "r3"},
        ]
        classification(db, "WB17-05", 2, 17, "build/dependency-resolution")
        second_class = db.scalars(select(RoundClassification).filter_by(
            healing_task_id="WB17-05", round_no=2, failure_object_idx=17)).one()
        second_class.all_categories = ["build/dependency-resolution", "build/toolchain"]
    actor = build_auth(settings).resolve_caller({"X-BWD-User": "reviewer"})
    board = build_workbench(settings, engine=engine).improvements
    page = board.evidence(actor, skill, owner, week, 0, 6)
    assert (page.hits, page.eligible_tasks) == (6, 50)
    for member in page.items[:2]:
        board.decide(actor, owner, member.card_id, EvidenceDecision(
            skill_id=skill, expected_revision=0, expected_source=member.source_version, round_no=2,
            verdict=EvidenceVerdict.SUPPORTS, note="已对照本地与目标镜像的 JDK 记录",
        ))
    add_detached_history(engine, board, actor, skill, week)


def add_detached_history(engine, board, actor, skill, week):
    old = "PAT-WB17-PAST"
    with Session(engine) as db, db.begin():
        pattern(db, old).title = "历史构件超时"
        db.flush()
        db.add(AttributionCard(card_id="WB17-49", healing_task_id="WB17-49", pattern_id=old,
            primary_category="build", disposition_verdict="repair_failed", attribution_type="rule_defect",
            root_cause="构件下载超时", improvement_target={"layer":"generic_skill"},
            error_fingerprint="timeout", confidence="medium"))
    earlier = board.evidence(actor, skill, old, week, 0, 1).items[0]
    board.decide(actor, old, earlier.card_id, EvidenceDecision(
        skill_id=skill, expected_revision=0, expected_source=earlier.source_version, round_no=1,
        verdict=EvidenceVerdict.REFUTES, note="归档轮次显示下载已完成",
    ))
    with Session(engine) as db, db.begin():
        db.get_one(AttributionCard, "WB17-49").pattern_id = None


def add_trends(engine, settings):
    if not engine.url.database.startswith("bwd_web_"):
        raise ValueError("Expected disposable web resources")
    add_evidence_week(engine, settings)
    with Session(engine) as db, db.begin():
        for name, title, counts in [
            ("up", "本地编译未对齐 JDK 版本", [1, 2, 3, 4]),
            ("down", "本地构建未核对 Python 版本", [4, 3, 2, 1]),
        ]:
            row = pattern(db, "PAT-local-" + name, fp=name)
            row.title, row.skill_id = title, LOCAL
            for index, count in enumerate(counts):
                for i in range(count):
                    t = task(db, f"trend-{name}-{index}-{i}", days=7 * (index - 7),
                             fp=name, tags=["LOCAL_PASS_OUTER_FAIL@round1"])
                    t.skill_id, t.entry_scenario = LOCAL, "local_compile"
        # Curated lifecycle examples on the existing seeded patterns.
        for number, status in [(1, "not_improved"), (3, "regressed"), (6, "resolved")]:
            db.get_one(ProblemPattern, f"PAT-DEMO-{number:03}").status = status
    board = build_workbench(settings, engine=engine)
    board.run_week("2026-W41", LOCAL)
    with Session(engine) as db, db.begin():
        card(db, "trend-up-0-0").human_audit_accurate = True
    board.run_week("2026-W44", LOCAL)
    # A new reporting week can begin before weekly sampling has run.
    with Session(engine) as db, db.begin():
        unsampled = task(db, "WB17-local-new-week", days=-21, category=None)
        unsampled.skill_id, unsampled.entry_scenario = LOCAL, "local_compile"
    trends = {p.pattern_id: [w.count for w in p.weekly_trend]
              for p in board.list_patterns(skill_id=LOCAL)}
    print("WorkBench Local", trends)
    assert trends["PAT-local-up"] == [1, 2, 3, 4]
    assert trends["PAT-local-down"] == [4, 3, 2, 1]

    # Late collector evidence becomes visible on the next real pipeline replay.
    with Session(engine) as db, db.begin():
        task_row = db.get_one(HealingTask, "trend-up-3-0")
        task_row.repro_env_meta = {
            **task_row.repro_env_meta, "expected_failure_fingerprint": "JDK 21 toolchain unavailable",
        }
