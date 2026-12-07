"""Pin Mock inputs and replay the build transcript captured with a sample."""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalRun, EvalSampleVersion
from bwd.ports.common import ReproEnvMeta
from bwd.ports.eval_service import EvalSampleVersionRecord
from bwd.ports.storage import ObjectStoragePort

# Ticket 03's legacy sample references one fixed, repository-owned smoke input.
LEGACY_JAVA_INPUT = "s3://inputs/java"
_PREFIX = "legacy_eval/inputs/sha256/"
_RUN_PROOF = "legacy_eval/run-input-receipts/sha256/"


def _content(storage: ObjectStoragePort, uri: str) -> bytes:
    try:
        data = storage.get_bytes(uri)
    except ValueError as exc:
        raise ConflictError("Sample input must be in the configured artifact bucket") from exc
    except (NotFoundError, KeyError) as exc:
        raise NotFoundError("Sample input bundle is missing") from exc
    path = urlsplit(uri).path.lstrip("/")
    for prefix in (_PREFIX, _RUN_PROOF):
        if path.startswith(prefix) and path != prefix + hashlib.sha256(data).hexdigest():
            raise ConflictError("Frozen sample input or run receipt digest mismatch")
    return data


def _legacy_bytes(fixtures: Path) -> bytes:
    return (fixtures / "eval_inputs/java-failure.log").read_bytes()


def pin_input(storage: ObjectStoragePort, uri: str, fixtures: Path) -> str:
    data = _legacy_bytes(fixtures) if uri == LEGACY_JAVA_INPUT else _content(storage, uri)
    key = _PREFIX + hashlib.sha256(data).hexdigest()
    if urlsplit(uri).path.lstrip("/") == key:
        return uri
    return storage.put_bytes(key, data)


def _input_identity(sample: EvalSampleVersionRecord) -> dict[str, str | int]:
    return {
        "sample_id": sample.sample_id,
        "sample_version": sample.sample_version,
        "content_sha256": sample.content_sha256,
        "problem_input_uri": sample.problem_input_uri,
    }


def execution_input(
    db: Session,
    storage: ObjectStoragePort,
    sample: EvalSampleVersionRecord,
    batch_run_id: str | None,
) -> EvalSampleVersionRecord:
    uri = sample.problem_input_uri
    if uri == LEGACY_JAVA_INPUT:
        return sample  # Built-in input of an existing Ticket 03 version.
    parts = urlsplit(uri)
    if parts.path.lstrip("/").startswith(_PREFIX):
        _content(storage, uri)
        return sample

    # A Ticket 03 version fixed the URI but not its bytes. Serialize first use
    # across both arms and all worker processes before checking prior run evidence.
    db.get(EvalSampleVersion, (sample.sample_id, sample.sample_version), with_for_update=True)
    previous = select(EvalRun.artifacts_uri).where(
        EvalRun.sample_id == sample.sample_id, EvalRun.sample_version == sample.sample_version
    )
    bucket = f"{parts.scheme}://{parts.netloc}/"
    has_proof = EvalRun.artifacts_uri.startswith(bucket + _RUN_PROOF, autoescape=True)
    if batch_run_id is not None:
        unproven = previous.where(
            EvalRun.batch_run_id == batch_run_id, or_(EvalRun.artifacts_uri.is_(None), ~has_proof)
        )
        if db.scalar(select(unproven.exists())):
            raise ConflictError("Cannot establish prior input bytes for this historical batch")
    proof = db.scalar(
        previous.where(has_proof).order_by(EvalRun.created_at, EvalRun.run_uuid).limit(1)
    )
    if proof is None:
        data = _content(storage, uri)
        pinned_uri = storage.put_bytes(_PREFIX + hashlib.sha256(data).hexdigest(), data)
    else:
        receipt = json.loads(_content(storage, proof))
        pinned_uri = receipt.get("pinned_input_uri")
        if (
            receipt.get("sample") != _input_identity(sample)
            or not isinstance(pinned_uri, str)
            or not pinned_uri.startswith(bucket + _PREFIX)
        ):
            raise ConflictError("Stored run input receipt does not match the historical version")
        _content(storage, pinned_uri)
    return sample.model_copy(update={"problem_input_uri": pinned_uri})


def bind_run_artifact(
    storage: ObjectStoragePort,
    source: EvalSampleVersionRecord,
    pinned: EvalSampleVersionRecord,
    artifacts_uri: str | None,
) -> str:
    # Archive the original run log and the exact input binding together. The DB
    # commits this receipt's digest-addressed URI with the run and its trial identity.
    receipt = {
        "sample": _input_identity(source),
        "pinned_input_uri": pinned.problem_input_uri,
        "run_artifacts_uri": artifacts_uri,
    }
    data = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    return storage.put_bytes(_RUN_PROOF + hashlib.sha256(data).hexdigest(), data)


def _observed_failure(transcript: str, metadata: ReproEnvMeta) -> bool:
    lines = transcript.splitlines()
    return (
        len(lines) >= 3
        and lines[0] == f"$ {metadata.repro_build_cmd}"
        and re.fullmatch(r"exit=[1-9][0-9]*", lines[-1]) is not None
        and any(metadata.expected_failure_fingerprint in line for line in lines[1:-1])
    )


def _matches_build(
    bundle: object, fixtures: Path, images: dict[str, str], metadata: ReproEnvMeta
) -> bool:
    if not isinstance(bundle, dict) or not isinstance(bundle.get("files"), dict):
        return False
    transcript = bundle.get("failure_log")
    if not isinstance(transcript, str):
        return False
    match = re.fullmatch(r"\$ [^\n]+\n([A-Za-z0-9_][A-Za-z0-9_.-]*): [^\n]+\nexit=1\n", transcript)
    if not match:
        return False
    project = match.group(1)
    builds = json.loads((fixtures / "eval_builds.json").read_bytes())
    layouts = json.loads((fixtures / "eval_inputs/module_layouts.json").read_bytes())
    for build in builds:
        image = images[build["language"]]
        if (
            metadata.container_image_ref != image
            or metadata.repro_build_cmd != build["command"]
            or metadata.expected_failure_fingerprint not in build["error"]
            or transcript != f"$ {build['command']}\n{project}: {build['error']}\nexit=1\n"
        ):
            continue
        context = {**build, "project": project, "image": image}
        for layout in layouts.values():
            expected = {
                path.format_map(context): body.format_map(context) for path, body in layout.items()
            }
            expected[f"{project}/{build['file']}"] = build["before"] + "\n"
            if expected == bundle["files"]:
                return True
    return False


def reproduced(
    storage: ObjectStoragePort, uri: str, metadata: ReproEnvMeta | None, fixtures: Path
) -> bool:
    # The local runners have clean source snapshots. Only their captured outputs
    # or known failing source/build/image combinations count as reproducible.
    if metadata is None or metadata.preexisting_dirty_files:
        return False
    data = _legacy_bytes(fixtures) if uri == LEGACY_JAVA_INPUT else _content(storage, uri)
    catalog = json.loads((fixtures / "eval_inputs/repro_catalog.json").read_bytes())
    for capture in catalog["captures"]:
        if metadata.container_image_ref in capture["images"]:
            trusted = (fixtures / capture["path"]).read_bytes()
            if data == trusted:
                return _observed_failure(trusted.decode(), metadata)
    try:
        bundle = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return _matches_build(bundle, fixtures, catalog["build_images"], metadata)
