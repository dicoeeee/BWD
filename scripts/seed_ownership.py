"""Ownership claims for newly introduced demo resources, stored with the seeded data."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, select, update
from sqlalchemy.dialects.postgresql import insert

from bwd.kernel.db import Base
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import SyncCursor
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.eval_service import EvalServicePort, SampleTagQueryRequest, SampleTagRule

LEGACY_PROPOSAL = "demo-11b-legacy-baseline"


def key(kind: str, identifier: str) -> str:
    return f"bwd.seed.multi:{kind}:{identifier}"


def collision(identifier: str) -> ConflictError:
    return ConflictError(f"Demo seed collision: {identifier}")


def owned(conn: Connection, kind: str, identifier: str, identity: datetime | str) -> bool:
    value = identity.astimezone(UTC).isoformat() if isinstance(identity, datetime) else identity
    return value == conn.scalar(
        select(SyncCursor.cursor).where(SyncCursor.job_name == key(kind, identifier))
    )


def require_owner(conn: Connection, kind: str, identifier: str, identity: datetime | str) -> None:
    if not owned(conn, kind, identifier, identity):
        raise collision(identifier)


def claim(conn: Connection, kind: str, identifier: str, identity: datetime | str) -> None:
    value = identity.astimezone(UTC).isoformat() if isinstance(identity, datetime) else identity
    conn.execute(
        insert(SyncCursor)
        .values(job_name=key(kind, identifier), cursor=value)
        .on_conflict_do_update(index_elements=[SyncCursor.job_name], set_={"cursor": value})
    )


def write_owned(
    conn: Connection, table_name: str, kind: str, fields: dict[str, Any], *, reset: bool
) -> None:
    table = Base.metadata.tables[table_name]
    primary_key = next(iter(table.primary_key))
    identifier = fields[primary_key.name]
    stamp = conn.scalar(
        insert(table)
        .values(fields)
        .on_conflict_do_nothing(index_elements=[primary_key])
        .returning(table.c.created_at)
    )
    if stamp is not None:
        claim(conn, kind, identifier, stamp)
        return
    condition = primary_key == identifier
    stamp = conn.execute(select(table.c.created_at).where(condition).with_for_update()).scalar_one()
    require_owner(conn, kind, identifier, stamp)
    if reset:
        conn.execute(update(table).where(condition).values(fields))


def preflight_fixed_rows(
    conn: Connection, history: dict[str, bool], patterns: list[dict[str, Any]]
) -> None:
    from seed_git import STAMP

    from bwd.kernel.models import HealingTask, ImprovementProposal, ProblemPattern, S8CheckReceipt

    tasks = {*history, "demo-alpha", "demo-beta", "demo-gamma"}
    for task_id, source in conn.execute(
        select(HealingTask.healing_task_id, HealingTask.ba_source_id)
        .where(HealingTask.healing_task_id.in_(tasks))
        .with_for_update()
    ):
        if source != f"ba-{task_id}":
            raise collision(task_id)
    expected = {row["pattern_id"]: row for row in patterns}
    if any(not identifier.startswith("PAT-DEMO-") for identifier in expected):
        raise ValueError("Expected a demo pattern ID")
    # Lock the namespace too: a missing fixed ID must not appear between preflight and INSERT.
    conn.exec_driver_sql("LOCK TABLE problem_patterns IN SHARE ROW EXCLUSIVE MODE")
    table = ProblemPattern.__table__
    rows = conn.execute(select(table).where(table.c.pattern_id.in_(expected))).mappings().all()
    legacy = {}
    for row in rows:
        identifier = row["pattern_id"]
        if (
            row["skill_id"] != DEFAULT_SKILL
            or row["representative_fingerprint"]
            != expected[identifier]["representative_fingerprint"]
        ):
            raise collision(identifier)
        marker = conn.scalar(
            select(SyncCursor.job_name).where(SyncCursor.job_name == key("pattern", identifier))
        )
        if marker is not None:
            require_owner(conn, "pattern", identifier, row["created_at"])
            continue
        # 11a wrote all eight fixtures together with the fixed seed timestamp. Status,
        # counts and priority are refreshed by Workbench and cannot establish identity.
        if row["created_at"] != datetime.fromisoformat(STAMP) or any(
            row[name] != value for name, value in expected[identifier].items() if name != "status"
        ):
            raise collision(identifier)
        legacy[identifier] = row["created_at"]
    if legacy:
        proof = conn.scalar(
            select(S8CheckReceipt.receipt_id)
            .join(
                ImprovementProposal, ImprovementProposal.s8a_receipt_id == S8CheckReceipt.receipt_id
            )
            .where(
                ImprovementProposal.proposal_id == "demo-11-candidate",
                ImprovementProposal.skill_id == DEFAULT_SKILL,
                S8CheckReceipt.skill_id == DEFAULT_SKILL,
                S8CheckReceipt.proposal_or_bundle_id == ImprovementProposal.proposal_id,
                S8CheckReceipt.stage == "s8a",
                S8CheckReceipt.created_at == ImprovementProposal.created_at,
            )
        )
        if not proof or legacy.keys() != expected.keys():
            raise collision(next(iter(legacy)))
        for identifier, stamp in legacy.items():
            claim(conn, "pattern", identifier, stamp)


def seed_pattern(conn: Connection, row: dict[str, Any], reset: bool) -> None:
    fields = (
        dict(
            skill_id=DEFAULT_SKILL,
            status="emerging",
            merged_into_pattern_id=None,
            occurrences_4w=0,
            priority_score=0.0,
            linked_release_id=None,
            observation_started_at=None,
        )
        | row
    )
    write_owned(conn, "problem_patterns", "pattern", fields, reset=reset)


def preflight_legacy_eval(conn: Connection, service: EvalServicePort, fixtures: Path) -> None:
    from seed_eval import BUILD_TOOLS, DATASET, DIFFICULTIES, PROJECTS
    from seed_gate import BATCH, SAMPLE
    from seed_gate import DATASET as GATE_DATASET

    from bwd.kernel.models import EvalBatchManifest

    builds = json.loads((fixtures / "eval_builds.json").read_bytes())
    count = len(builds) * len(DIFFICULTIES) * len(PROJECTS)
    keys = [f"demo-eval-{n + 1:03}" for n in range(count + len(BUILD_TOOLS))]
    expected = {DATASET: set(keys[:count]), GATE_DATASET: {SAMPLE}}
    previous = conn.execute(
        select(EvalBatchManifest.dataset_version, EvalBatchManifest.dataset_manifest_sha256)
        .where(EvalBatchManifest.batch_run_id == BATCH)
        .with_for_update()
    ).first()
    if previous is None and service.list_batch_runs(BATCH):
        raise collision(BATCH)
    for name, members in expected.items():
        try:
            with conn.begin_nested():
                release = service.get_dataset_release(name)
        except NotFoundError:
            if name == GATE_DATASET and previous:
                raise collision(BATCH) from None
            continue
        except (ConflictError, ValueError) as exc:
            raise collision(name) from exc
        if {ref.sample_id for ref in release.sample_manifest} != members:
            raise collision(name)
        if name == GATE_DATASET and previous and tuple(previous) != (name, release.manifest_sha256):
            raise collision(BATCH)
    rule = SampleTagRule(filters={"sample_id": [*keys, SAMPLE]})
    rows = service.query_samples(SampleTagQueryRequest(status=None, rules=(rule,)))
    for row in rows.deduped_samples:
        if row.sample_id == SAMPLE:
            valid = (
                row.lineage_id == "lin_demo_gate_migration"
                and "gate_demo_review" in row.custom_tags
            )
        else:
            valid = (
                row.lineage_id == "lin_demo_eval_" + row.sample_id[-3:]
                and "demo_eval" in row.custom_tags
            )
        if not valid:
            raise collision(row.sample_id)
    conn.exec_driver_sql("SET LOCAL search_path = public")
