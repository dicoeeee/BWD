"""Supplement the disposable multi-Skill profile with equal-volume trend histories."""

from seed_registry import LOCAL
from sqlalchemy.orm import Session
from workbench_fixtures import card, pattern, task

from bwd.apps.bootstrap import build_workbench
from bwd.kernel.models import HealingTask, ProblemPattern


def add_trends(engine, settings):
    if not engine.url.database.startswith("bwd_web_"):
        raise ValueError("Expected disposable web resources")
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
