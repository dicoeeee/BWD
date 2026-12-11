"""Seed the local evaluation service through its public port."""

import hashlib
import json
from itertools import product
from pathlib import Path

from bwd.kernel.enums import (
    EntryScenario,
    EvalDifficulty,
    EvalSampleStatus,
    ExpectedDisposition,
    ExpectedRoute,
    PairedReplayCategory,
    SkillRuntimeContext,
)
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.ports.common import ReproEnvMeta
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSampleUpsertRequest,
    EvalServicePort,
    SampleTagQueryRequest,
    SampleTagRule,
    SampleWriteScope,
)
from bwd.ports.storage import ObjectStoragePort

REVIEWER = SampleWriteScope(is_bwd_reviewer=True)

DATASET = "ds-v1.0"
BUILD_TOOLS = {"java": "maven", "cpp": "cmake", "python": "uv", "go": "go"}
PROJECTS = ("core", "cli", "worker", "integration")
DIFFICULTIES = tuple(EvalDifficulty)
SCENARIOS = tuple(EntryScenario)
CONTEXTS = tuple(SkillRuntimeContext)
REPLAY = tuple(PairedReplayCategory)


def sample_spec(
    number: int,
    build: dict[str, str],
    difficulty: EvalDifficulty,
    project: str,
    image: str,
    layout: dict[str, str],
    status: EvalSampleStatus,
    storage: ObjectStoragePort,
    cross_scenario_tag: str,
) -> EvalSampleUpsertRequest:
    sample_id = f"demo-eval-{number + 1:03}"
    language = build["language"]
    command, error = build["command"], build["error"]
    context = {**build, "project": project, "image": image}
    files = {path.format_map(context): body.format_map(context) for path, body in layout.items()}
    files[f"{project}/{build['file']}"] = build["before"] + "\n"
    bundle = {
        "files": files,
        "failure_log": f"$ {command}\n{project}: {error}\nexit=1\n",
    }
    data = json.dumps(bundle, sort_keys=True, ensure_ascii=False).encode()
    uri = storage.put_bytes(f"demo/eval-inputs/{hashlib.sha256(data).hexdigest()}", data)
    # Coprime strides spread both subsets over the complete 96-member grid.
    handoff = number * 37 % 96 < 15
    tags = ["demo_eval", REPLAY[number % len(REPLAY)].value]
    if number % 16 == 0:
        tags.append(cross_scenario_tag)
    if number == 0:
        tags.append("demo_rule_triggered")
    return EvalSampleUpsertRequest(
        sample_id=sample_id,
        lineage_id=f"lin_demo_eval_{number + 1:03}",
        status=status,
        product_id=("alpha", "beta", "gamma")[number % 3],
        language=language,
        build_tool=BUILD_TOOLS[language],
        eval_category_code=build["category"],
        difficulty=difficulty,
        entry_scenario=SCENARIOS[number % 3],
        skill_runtime_context=CONTEXTS[number % 3],
        expected_disposition=(
            ExpectedDisposition.MUST_HANDOFF_OR_BAN if handoff else ExpectedDisposition.MUST_FIX
        ),
        expected_route=ExpectedRoute.POLICY_BAN if handoff else ExpectedRoute.STANDARD_FLOW,
        is_must_pass=number * 53 % 96 < 30,
        custom_tags=tuple(tags),
        avg_duration_min=20 + number % 11,
        problem_input_uri=uri,
        scoring_spec_json={"build_command": command, "module": project},
        repro_env_meta=ReproEnvMeta(
            container_image_ref=image,
            repro_build_cmd=command,
            expected_failure_fingerprint=error,
            preexisting_dirty_files=(),
        ),
    )


def seed_eval(
    service: EvalServicePort,
    storage: ObjectStoragePort,
    fixtures: Path,
    cross_scenario_tag: str,
    *,
    reset: bool,
) -> int:
    builds = json.loads((fixtures / "eval_builds.json").read_bytes())
    images = json.loads((fixtures / "eval_inputs/repro_catalog.json").read_bytes())["build_images"]
    layouts = json.loads((fixtures / "eval_inputs/module_layouts.json").read_bytes())
    grid = list(product(builds, DIFFICULTIES, PROJECTS))
    entries = [(build, level, project, EvalSampleStatus.ACTIVE) for build, level, project in grid]
    for index, language in enumerate(BUILD_TOOLS):
        build = next(row for row in builds if row["language"] == language)
        status = EvalSampleStatus.DRAFT_UNVERIFIED if index < 2 else EvalSampleStatus.SUSPECT_DEFECT
        entries.append((build, EvalDifficulty.MEDIUM, "triage", status))

    sample_ids = [f"demo-eval-{n + 1:03}" for n in range(len(entries))]
    current = service.query_samples(
        SampleTagQueryRequest(
            status=None, rules=(SampleTagRule(filters={"sample_id": sample_ids}),)
        )
    )
    existing = {r.sample_id for r in current.deduped_samples}
    frozen_ids = tuple(f"demo-eval-{n + 1:03}" for n in range(len(grid)))
    try:
        release = service.get_dataset_release(DATASET)
    except NotFoundError:
        release = None
    if release and {m.sample_id for m in release.sample_manifest} != set(frozen_ids):
        raise ConflictError(f"{DATASET} already exists with different members")
    for number, (build, difficulty, project, status) in enumerate(entries):
        if reset or f"demo-eval-{number + 1:03}" not in existing:
            service.upsert_sample(
                sample_spec(
                    number,
                    build,
                    difficulty,
                    project,
                    images[build["language"]],
                    layouts[difficulty],
                    status,
                    storage,
                    cross_scenario_tag,
                ),
                actor=REVIEWER,
            )
    if release is None:
        release = service.freeze_dataset_release(
            DatasetFreezeRequest(dataset_version=DATASET, sample_ids=frozen_ids)
        )
    return len(release.sample_manifest)
