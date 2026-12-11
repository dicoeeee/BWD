import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest
from alembic import command
from alembic.config import Config
from eval_fixtures import sample
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from bwd.kernel.settings import ROOT


def test_0002_reads_sql_as_utf8(db_factory, tmp_path):
    # The current DDL is ASCII. Include a UTF-8 literal in a disposable copy to detect wrong codecs.
    shutil.copytree(
        ROOT / "backend/alembic", tmp_path / "alembic", ignore=shutil.ignore_patterns("__pycache__")
    )
    cfg = shutil.copy(ROOT / "backend/alembic.ini", tmp_path)
    sql = tmp_path / "alembic/versions/0002_multi_skill_and_tiered_eval.sql"
    with sql.open("a", encoding="utf-8") as ddl:
        ddl.write("\nCOMMENT ON TABLE skills IS '技能目录';\n")
    with db_factory() as engine:
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "warn_default_encoding",
                "-m",
                "alembic",
                "-c",
                cfg,
                "upgrade",
                "head",
            ],
            cwd=ROOT / "backend",
            env=os.environ
            | dict(
                LC_ALL="C",
                PYTHONUTF8="0",
                PYTHONCOERCECLOCALE="0",
                BWD_DATABASE_URL=engine.url.render_as_string(hide_password=False),
            ),
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        with engine.connect() as db:
            assert (
                db.exec_driver_sql("SELECT obj_description('skills'::regclass)").scalar_one()
                == "技能目录"
            )
    warnings = [line for line in result.stderr.splitlines() if "EncodingWarning" in line]
    assert not any("0002_multi_skill_and_tiered_eval.py:" in line for line in warnings), warnings


def test_populated_0001_upgrade(db_factory):
    with db_factory() as engine, engine.begin() as db:
        cfg = Config(ROOT / "backend/alembic.ini")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0001_phase1_initial")
        db.exec_driver_sql(
            (ROOT / "backend/tests/db/valid_rows.sql")
            .read_text()
            .replace(
                "rolled_back_to_release_id,release_kind,skill_id",
                "rolled_back_to_release_id,release_kind",
            )
            .replace("'standard','ci-self-healing'", "'standard'")
            .replace("'rollback','ci-self-healing'", "'rollback'")
        )
        db.exec_driver_sql(
            "UPDATE legacy_eval.eval_samples SET product_id='shared',is_must_pass=true"
        )
        db.exec_driver_sql("""
            INSERT INTO releases (release_id,release_kind,target_snapshot_id,created_by,status)
            VALUES ('kb','kb_cold_start','target','seed','completed');
            INSERT INTO releases (release_id,release_kind,target_snapshot_id,created_by,status,
                                  rolled_back_to_release_id)
            VALUES ('undo-kb','rollback','target','seed','completed','kb')
        """)
        legacy = sample("S", product_id="shared", is_must_pass=True).model_dump(
            mode="json", exclude={"sample_tier", "sample_grade", "project_id", "repo_id", "status"}
        )
        sha = hashlib.sha256(
            json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        tags = {
            k: v
            for k, v in legacy.items()
            if k not in ("scoring_spec_json", "problem_input_uri", "repro_env_meta")
        }
        db.execute(
            text(
                "UPDATE legacy_eval.eval_sample_versions SET tags_snapshot=CAST(:tags AS jsonb),"
                "content_sha256=:sha,problem_input_uri=:uri,"
                "scoring_spec_json=CAST(:score AS jsonb),"
                "repro_env_meta=CAST(:env AS jsonb)"
            ),
            dict(
                tags=json.dumps(tags),
                sha=sha,
                uri=legacy["problem_input_uri"],
                score=json.dumps(legacy["scoring_spec_json"]),
                env=json.dumps(legacy["repro_env_meta"]),
            ),
        )
        read = (
            "SELECT encode(jsonb_send(tags_snapshot),'hex'),content_sha256 "
            "FROM legacy_eval.eval_sample_versions"
        )
        before = db.exec_driver_sql(read).one()
        command.upgrade(cfg, "head")
        after = db.exec_driver_sql(read).one()
        pinned = db.exec_driver_sql(
            "SELECT skill_id, skill_resolution_source FROM healing_tasks"
        ).one()
        entries = (
            db.exec_driver_sql(
                "SELECT entry_scenario FROM skill_bindings WHERE scope_level='global' AND "
                "status='active' ORDER BY 1"
            )
            .scalars()
            .all()
        )
        assert pinned == ("ci-self-healing", "legacy_default")
        assert entries == ["local_compile", "local_log_download", "mr_pipeline"]
        assert db.exec_driver_sql(
            "SELECT sample_tier,sample_grade FROM legacy_eval.eval_samples"
        ).one() == ("generic", "p0_must_pass")
        assert dict(db.exec_driver_sql("SELECT release_id,skill_id FROM releases").all()) == {
            "old": "ci-self-healing",
            "open": "ci-self-healing",
            "kb": None,
            "undo-kb": None,
        }
        for table in (
            "problem_patterns",
            "improvement_proposals",
            "s8_check_receipts",
            "eval_batch_manifests",
        ):
            assert db.exec_driver_sql(f"SELECT DISTINCT skill_id FROM {table}").scalars().all() == [
                "ci-self-healing"
            ]
        assert before == after
        print("0001 → head:", pinned, entries, "version before/after:", before, after)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.exec_driver_sql(
                "UPDATE legacy_eval.eval_samples SET product_id='',sample_tier='product'"
            )
