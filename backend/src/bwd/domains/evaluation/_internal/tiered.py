"""Resolve the eligible dataset and the independently observed active P0 obligations."""

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy.orm import Session

from bwd.kernel import skill_queries
from bwd.kernel.errors import ConflictError
from bwd.kernel.skills import BindingView, SkillView, resolve_skill_id
from bwd.ports.eval_service import (
    EvalSampleVersionRecord,
    EvalServicePort,
    SampleRef,
    SampleRouting,
    SampleTagQueryRequest,
)

from .manifests import FrozenPolicy, PreviewRequest


def sample_ref(row: EvalSampleVersionRecord | SampleRouting) -> SampleRef:
    return SampleRef(sample_id=row.sample_id, sample_version=row.sample_version)


@dataclass
class Fence:
    skill: SkillView
    bindings: list[BindingView]

    @classmethod
    def load(cls, db: Session, key: str) -> "Fence":
        config = skill_queries.skill(db, key)
        if config.status != "active":
            raise ConflictError("Archived Skill cannot start an evaluation")
        return cls(config, skill_queries.bindings(db))

    def includes(self, sample: EvalSampleVersionRecord | SampleRouting) -> bool:
        entry = sample.entry_scenario
        if entry not in self.skill.supported_entry_scenarios:
            return False
        if sample.sample_tier == "generic":
            return (
                not self.skill.applicable_languages
                or sample.language in self.skill.applicable_languages
            ) and (
                not self.skill.applicable_build_tools
                or sample.build_tool in self.skill.applicable_build_tools
            )
        if (
            resolve_skill_id(
                self.bindings, entry, sample.product_id, sample.project_id, sample.repo_id
            )
            == self.skill.skill_id
        ):
            return True
        if not sample.is_must_pass:
            return False
        return any(
            b.skill_id == self.skill.skill_id
            and b.entry_scenario == entry
            and b.product_id == sample.product_id
            and (
                (sample.sample_tier == "product" and b.scope_level in ("project", "repo"))
                or (
                    sample.sample_tier == "project"
                    and b.scope_level == "repo"
                    and b.project_id == sample.project_id
                )
            )
            for b in self.bindings
        )


def selection_inputs(
    fence: Fence, service: EvalServicePort, request: PreviewRequest, *, submitting: bool
) -> tuple[tuple[SampleRef, ...], FrozenPolicy]:
    skill = fence.skill
    if (
        request.optimization_goal == "delivery_reliability"
        and "mr_pipeline" not in skill.supported_entry_scenarios
    ):
        raise ConflictError("delivery_reliability requires mr_pipeline")
    if submitting and request.is_standard_release and skill.eval_dir is None:
        raise ConflictError("A standard batch requires an offline evaluation suite")
    pool = service.query_samples(
        SampleTagQueryRequest(status=request.status, dataset_version=request.dataset_version)
    )
    eligible = tuple(sample_ref(s) for s in pool.deduped_samples if fence.includes(s))
    generic: list[SampleRef] = []
    scoped: list[SampleRef] = []
    if request.is_standard_release:
        active = service.query_samples(SampleTagQueryRequest())
        for sample in active.deduped_samples:
            if sample.is_must_pass and fence.includes(sample):
                (generic if sample.sample_tier == "generic" else scoped).append(sample_ref(sample))
        if request.dataset_version is not None:
            available = set(eligible)
            missing = {
                tier: [r.model_dump() for r in refs if r not in available]
                for tier, refs in (("generic_p0", generic), ("scoped_p0", scoped))
            }
            if any(missing.values()):
                raise ConflictError(
                    "Frozen dataset is missing required P0 sample versions", detail=dict(missing)
                )
    digest = hashlib.sha256(
        json.dumps(
            [
                b.model_dump(mode="json", exclude={"created_at", "updated_at"})
                for b in fence.bindings
            ],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    policy = FrozenPolicy(
        policy_version="v2",
        skill_id=skill.skill_id,
        supported_entry_scenarios=skill.supported_entry_scenarios,
        binding_digest=digest,
        required_generic_p0_refs=tuple(generic),
        required_scoped_p0_refs=tuple(scoped),
        target_refs=(),
        cross_scenario_refs=(),
        migration_refs=(),
    )
    return eligible, policy
