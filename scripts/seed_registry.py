"""Demo registry rows and routing edges for the multi-Skill profile."""

from seed_ownership import collision, require_owner, write_owned
from sqlalchemy import Connection, func, or_, select, update
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import build_skill_path_check
from bwd.domains.workbench.facade import SkillRegistry
from bwd.kernel import skill_queries
from bwd.kernel.enums import BindingLevel, EntryScenario, OuterFinalStatus, SkillStatus
from bwd.kernel.models.collector import HealingTask
from bwd.kernel.models.skills import Skill, SkillBinding
from bwd.kernel.settings import Settings
from bwd.kernel.skills import (
    DEFAULT_SKILL,
    SKILL_REGISTRY_LOCK,
    BindingDefinition,
    SkillDefinition,
)

LOCAL = "ci-self-healing-local"
PRIVATE = "alpha-core-version"
ARCHIVED = "ci-self-healing-legacy"
LOCAL_ENTRIES = (EntryScenario.LOCAL_COMPILE, EntryScenario.LOCAL_LOG_DOWNLOAD)
VERSION = EntryScenario.VERSION_PIPELINE
SKILL_SEED_REF = "refs/bwd/seed-multi-skill"
SKILL_FIXTURE = "multi_skill_repo"
HISTORICAL_TASK = "demo-11b-archived"


def demo_definitions(settings: Settings) -> tuple[SkillDefinition, ...]:
    suite = f"evals/{LOCAL}"
    return (
        SkillDefinition(
            skill_id=LOCAL,
            display_name="CI Self-Healing Local",
            platform_a_name=LOCAL,
            git_repo_id=settings.s8_generic_repo,
            skill_dir=f"skills/{LOCAL}",
            verified_ref=SKILL_SEED_REF,
            eval_dir=suite,
            sealed_evidence_path=f"{suite}/sealed",
            enterprise_repo_id=settings.s8_enterprise_repo,
            verified_enterprise_ref=settings.s8_verified_enterprise_ref,
            supported_entry_scenarios=LOCAL_ENTRIES,
        ),
        SkillDefinition(
            skill_id=PRIVATE,
            display_name="Alpha Core Version Pipeline",
            platform_a_name=PRIVATE,
            git_repo_id=settings.s8_generic_repo,
            skill_dir=f"skills/{PRIVATE}",
            verified_ref=SKILL_SEED_REF,
            access_scope="project:alpha/core",
            supported_entry_scenarios=(VERSION,),
        ),
        SkillDefinition(
            skill_id=ARCHIVED,
            display_name="CI Self-Healing (Archived)",
            platform_a_name=ARCHIVED,
            git_repo_id=settings.s8_generic_repo,
            skill_dir="skills/ci-self-healing",
            supported_entry_scenarios=(EntryScenario.MR_PIPELINE,),
            status=SkillStatus.ARCHIVED,
        ),
    )


def demo_bindings() -> list[tuple[str, BindingDefinition]]:
    bindings = [
        (
            LOCAL,
            BindingDefinition(
                binding_id=f"demo-11b-{entry}",
                entry_scenario=entry,
                scope_level=BindingLevel.GLOBAL,
            ),
        )
        for entry in LOCAL_ENTRIES
    ]
    for scope, coordinates, skill in (
        ("global", {}, DEFAULT_SKILL),
        ("product", {"product_id": "alpha"}, DEFAULT_SKILL),
        ("project", {"product_id": "alpha", "project_id": "core"}, DEFAULT_SKILL),
        ("repo", {"product_id": "alpha", "project_id": "core", "repo_id": "alpha-core"}, PRIVATE),
    ):
        bindings.append(
            (
                skill,
                BindingDefinition.model_validate(
                    dict(
                        binding_id=f"demo-11b-version-{scope}",
                        entry_scenario=VERSION,
                        scope_level=scope,
                        **coordinates,
                    ),
                ),
            )
        )
    return bindings


def scope(binding: SkillBinding | BindingDefinition) -> tuple[str | None, ...]:
    return (
        binding.entry_scenario,
        binding.scope_level,
        binding.product_id,
        binding.project_id,
        binding.repo_id,
    )


def legacy_binding(entry: EntryScenario) -> str:
    return f"legacy-global-{entry}"


def preflight_registry(settings: Settings, conn: Connection) -> None:
    conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(SKILL_REGISTRY_LOCK))))
    names = {definition.skill_id for definition in demo_definitions(settings)}
    bindings = {binding.binding_id: scope(binding) for _, binding in demo_bindings()}
    with Session(conn) as db:
        for row in db.scalars(
            select(Skill)
            .where(or_(Skill.skill_id.in_(names), Skill.platform_a_name.in_(names)))
            .with_for_update()
        ):
            require_owner(conn, "skill", row.skill_id, row.created_at)
            if row.platform_a_name in names - {row.skill_id}:
                raise collision(row.platform_a_name)
        default = db.get_one(Skill, DEFAULT_SKILL, with_for_update=True)
        legacy = {legacy_binding(entry): entry for entry in LOCAL_ENTRIES}
        for binding in db.scalars(
            select(SkillBinding)
            .where(
                or_(
                    SkillBinding.binding_id.in_(bindings.keys() | legacy.keys()),
                    SkillBinding.status == "active",
                )
            )
            .with_for_update()
        ):
            if binding.binding_id in bindings:
                require_owner(conn, "binding", binding.binding_id, binding.created_at)
                if (
                    binding.status == "active"
                    and scope(binding) in bindings.values()
                    and scope(binding) != bindings[binding.binding_id]
                ):
                    raise collision(binding.binding_id)
            elif binding.binding_id in legacy:
                if (
                    binding.skill_id != DEFAULT_SKILL
                    or binding.created_at != default.created_at
                    or scope(binding) != (legacy[binding.binding_id], "global", None, None, None)
                ):
                    raise collision(binding.binding_id)
            elif binding.status == "active" and scope(binding) in bindings.values():
                raise collision(binding.binding_id)
        task = db.get(HealingTask, HISTORICAL_TASK, with_for_update=True)
        if task:
            require_owner(conn, "task", HISTORICAL_TASK, task.created_at)
            if task.skill_id != ARCHIVED:
                raise collision(HISTORICAL_TASK)


def register_demo_skills(settings: Settings, conn: Connection, *, reset: bool) -> None:
    definitions = demo_definitions(settings)
    check_paths = build_skill_path_check(settings)
    with Session(conn) as db:
        first_seed = db.get(Skill, LOCAL) is None
    for definition in definitions:
        check_paths(definition)
        write_owned(
            conn, Skill.__tablename__, "skill", definition.model_dump(mode="json"), reset=reset
        )
    if first_seed or reset:
        conn.execute(
            update(SkillBinding)
            .where(SkillBinding.binding_id.in_(legacy_binding(entry) for entry in LOCAL_ENTRIES))
            .values(status="inactive")
        )
        with Session(conn) as db:
            default = db.get_one(Skill, DEFAULT_SKILL)
            scoped_entries = {
                binding.entry_scenario for binding in skill_queries.bindings(db, DEFAULT_SKILL)
            }
            entries = [
                entry
                for entry in default.supported_entry_scenarios
                if entry not in LOCAL_ENTRIES or entry in scoped_entries
            ]
        conn.execute(
            update(Skill)
            .where(Skill.skill_id == DEFAULT_SKILL)
            .values(supported_entry_scenarios=list(dict.fromkeys([*entries, VERSION])))
        )
    with Session(conn) as db, db.begin():
        for skill, binding in demo_bindings():
            fields = binding.model_dump(mode="json") | {"skill_id": skill}
            write_owned(conn, SkillBinding.__tablename__, "binding", fields, reset=reset)
        demo_skills = {DEFAULT_SKILL, *(row.skill_id for row in definitions)}
        for active in skill_queries.bindings(db):
            if active.skill_id in demo_skills:
                SkillRegistry.check_binding(skill_queries.skill(db, active.skill_id), active)


def seed_archived_history(conn: Connection) -> None:
    # Retain one historical assignment to make archive visibility observable.
    table = HealingTask.__table__
    source = select(
        table.c.product_id,
        table.c.project_id,
        table.c.repo_id,
        table.c.entry_scenario,
        table.c.log_source,
        table.c.skill_runtime_context,
        table.c.task_started_at,
        table.c.task_finished_at,
    ).where(table.c.healing_task_id == "demo-alpha")
    archived = dict(conn.execute(source).mappings().one()) | {
        "healing_task_id": HISTORICAL_TASK,
        "skill_id": ARCHIVED,
        "skill_version": "demo-0",
        "skill_resolution_source": "legacy_default",
        "lineage_id": "lin_demo_11b_archived",
        "case_source_type": "unqueried",
        "outer_final_status": OuterFinalStatus.NO_RECEIPT,
        "diff_extract_status": "not_applicable_skip",
    }
    write_owned(conn, HealingTask.__tablename__, "task", archived, reset=True)
