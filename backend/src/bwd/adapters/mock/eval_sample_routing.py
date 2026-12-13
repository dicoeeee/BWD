"""Project Skill routing coordinates from immutable legacy sample versions."""

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from bwd.kernel.enums import EvalSampleStatus
from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion
from bwd.ports.eval_service import SampleRef, SampleRouting


def list_routing(session: Session, refs: tuple[SampleRef, ...] | None) -> list[SampleRouting]:
    if refs == ():
        return []
    version = EvalSampleVersion
    tags = version.tags_snapshot
    fields = (
        "entry_scenario",
        "sample_tier",
        "product_id",
        "project_id",
        "repo_id",
        "language",
        "build_tool",
        "is_must_pass",
        "sample_grade",
    )
    stmt = select(
        version.sample_id,
        version.sample_version,
        *(tags[key].as_string().label(key) for key in fields),
    ).order_by(version.sample_id, version.sample_version)
    if refs is None:
        stmt = stmt.join(EvalSample).where(
            EvalSample.status == EvalSampleStatus.ACTIVE,
            version.sample_version == EvalSample.current_version,
        )
    else:
        stmt = stmt.where(
            tuple_(version.sample_id, version.sample_version).in_(
                {(ref.sample_id, ref.sample_version) for ref in refs}
            )
        )

    rows = []
    for row in session.execute(stmt).mappings():
        routing = dict(row)
        grade = routing.pop("sample_grade")
        # Pre-0002 snapshots carry the original product and P0 flag but may omit tier and grade.
        if routing["sample_tier"] is None:
            routing["sample_tier"] = "generic" if routing["product_id"] == "shared" else "product"
        if routing["is_must_pass"] is None:
            routing["is_must_pass"] = grade == "p0_must_pass"
        rows.append(SampleRouting.model_validate(routing))
    return rows
