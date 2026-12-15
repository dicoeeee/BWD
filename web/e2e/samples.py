"""Additional archive edge cases only in web verification's disposable database."""
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import classification, task

from bwd.apps.bootstrap import seed_platform
from bwd.kernel.models import Release
from bwd.ports.platform_a import PlatformAActiveState
from bwd.kernel.models.collector import HealingRound, HealingTask, MrBackfillEvent


def add_samples(engine, storage, settings):
    if not engine.url.database.startswith("bwd_web_") or not settings.storage_bucket.startswith("bwd-web-"):
        raise ValueError("Expected disposable web resources")
    patch = (settings.fixtures_dir / "ba_and_mr_samples/alpha/human.diff").read_text()
    multi = "# repo alpha-core\n" + patch + "# repo alpha-utils\n" + patch.replace(">11<", ">21<")
    diff = storage.put_bytes("web/multi.diff", multi.encode())
    report = storage.put_bytes("web/long.md", b"# Version pipeline\n" + b"build log\n" * 1800)
    with engine.begin() as db:
        for key, skill, entry in [
            ("web-version", "alpha-core-version", "version_pipeline"),
            ("web-repos", "ci-self-healing", "mr_pipeline"),
        ]:
            db.execute(HealingTask.__table__.insert().values(
                healing_task_id=key, product_id="alpha", project_id="core", repo_id="alpha-core",
                lineage_id=f"lin_unk_{key}", entry_scenario=entry, log_source="ba",
                skill_runtime_context="inline_ci_job", skill_version="demo-1", skill_id=skill,
                skill_resolution_source="ba_explicit", case_source_type="unqueried",
                outer_final_status="failed", diff_extract_status="failed_missing",
                task_started_at=datetime(2026, 11, 11, tzinfo=UTC),
                signal_tags=["LOCAL_PASS_OUTER_FAIL@round1"],
            ))
            db.execute(HealingRound.__table__.insert().values(
                healing_task_id=key, round_no=1, invocation_id=f"{key}-1",
                scheduler_exit_reason="completed", agent_report_outcome="local_verified",
                outer_verify_run_id=key, outer_verify_status="failed",
                artifacts_uris={"report": report} if key == "web-version" else {},
            ))
        db.execute(MrBackfillEvent.__table__.insert().values(
            healing_task_id="web-repos", repo_id="alpha-core", mr_iid="99",
            mr_ref="alpha-core!99", mr_state="merged", human_net_diff_uri=diff,
            human_modified_files=[{"repo_id": repo, "path": "pom.xml"}
                                  for repo in ("alpha-core", "alpha-utils")],
        ))
        regression_evidence(db, storage, settings, patch)


PLAIN = """--- a/notes.txt
+++ b/notes.txt
@@ -1,2 +1,2 @@
 common
--- a/impostor.txt
+++ b/impostor.txt
@@ -8 +8 @@
-old-note
+new-note
--- /dev/null
+++ added.txt	2026-01-01 00:00:00 +0000
@@ -0,0 +1,2 @@
+added-only
+new-end
--- a/gone.txt
+++ /dev/null
@@ -1 +0,0 @@
-deleted-only
\\ No newline at end of file
"""


def regression_evidence(db, storage, settings, patch):
    # The default rel-004 stays intact. The other two visible Skills get live UUIDs.
    local = db.execute(select(Release.__table__).where(Release.release_id == "rel-005")).mappings().one()
    stamp = datetime(2026, 11, 30, tzinfo=UTC)
    private = "alpha-core-version"
    for name, key in (
        (private, "rel-d092ea3293cd4c2dae145504b4ba48a5"),
        (local["skill_id"], "rel-21b9f99b6d9547beb0c281e8d63a22fd"),
    ):
        db.execute(Release.__table__.insert().values(
            release_id=key, skill_id=name, created_by="web-e2e", status="completed",
            activated_at=stamp, completed_at=stamp, target_snapshot_id=local["target_snapshot_id"],
            target_skill_version=local["target_skill_version"],
            target_enterprise_bundle_sha256=local["target_enterprise_bundle_sha256"],
        ))
    seed_platform(settings, {private: PlatformAActiveState(
        active_version=local["target_skill_version"],
        active_enterprise_bundle_sha256=local["target_enterprise_bundle_sha256"],
    )}, False)

    with Session(db) as session, session.begin():
        for key in ("web-change", "web-stable"):
            task(session, key, category=None, days=-13, rounds=2, release="web-r1",
                 tags=["MANIFEST_ERROR"])
            classification(session, key, 1, 1, "history")
        classification(session, "web-change", 2, 1, "分类待定")
        classification(session, "web-change", 2, 3, "secondary")
        classification(session, "web-change", 2, 2, "current")
        classification(session, "web-stable", 2, 1, " ")

        multi = "# repo alpha-utils\n" + PLAIN + "# repo alpha-core\n" + (
            "--- notes.txt\n+++ notes.txt\n@@ -1 +1 @@\n-before-core\n+after-core\n"
        )
        for key, content, files in (
            ("web-plain", PLAIN, ["notes.txt", "added.txt", "gone.txt"]),
            ("web-grouped", multi, ["notes.txt", "added.txt", "gone.txt"]),
            ("web-sibling", patch, ["pom.xml"]),
        ):
            item = task(session, key, days=-20, release="web-r1")
            item.repo_id = "alpha-core"
            uri = storage.put_bytes(f"web/{key}.diff", content.encode())
            paths = [{"repo_id": "alpha-utils", "path": name} for name in files]
            if key == "web-grouped":
                paths.append({"repo_id": "alpha-core", "path": "notes.txt"})
            session.add(MrBackfillEvent(
                healing_task_id=key, repo_id="alpha-core", mr_iid=key,
                mr_ref=f"alpha-core!{key}", mr_state="merged", human_net_diff_uri=uri,
                repo_diff_ranges=[
                    {"repo_id": "alpha-core", "diff_uri": None},
                    {"repo_id": "alpha-utils", "diff_uri": uri},
                ] if key != "web-grouped" else [],
                human_modified_files=paths,
            ))
