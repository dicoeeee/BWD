"""Verified baseline identity, full offline proof and S8a cache reuse."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models import S8CheckReceipt
from bwd.kernel.settings import Settings
from bwd.ports.skill_harness import SkillEvalHarnessPort

from . import s8_checks as sc

_ENTERPRISE_PIN = "verified_enterprise_commit"


def _generic_key(baseline: dict[str, Any]) -> dict[str, Any]:
    """Compare every input to the generic suite, including its exact nested configuration."""
    return {k: v for k, v in baseline.items() if k != _ENTERPRISE_PIN}


def baseline_key(cfg: Settings, tree: Path, skill_pin: str, eval_pin: str) -> dict[str, Any]:
    sealed = (tree / cfg.s8_sealed_path).resolve(strict=True)
    if not sealed.is_relative_to(tree):
        raise ValueError("Sealed evidence must belong to the verified checkout")
    evidence_pin = eval_pin if sealed.is_relative_to(tree / sc.EVAL) else skill_pin
    return dict(
        verified_skill_commit=skill_pin,
        verified_eval_commit=eval_pin,
        sealed_evidence_ref=f"{cfg.s8_generic_repo}@{evidence_pin}/{cfg.s8_sealed_path}",
        sealed_evidence_sha256=compute_tree_digest(sealed),
        runtime_config={
            "harness": cfg.adapter_modes["skill_harness"],
            "environment": cfg.s8_runtime_config,
        },
        allowed_skips=sorted(cfg.s8_allowed_skips),
        generic_skill_sha256=compute_tree_digest(tree / sc.SKILL, packaged=False),
        eval_tree_sha256=compute_tree_digest(tree / sc.EVAL),
        spec_sha256=sc.sha((tree / sc.BEHAVIORS).read_bytes()),
    )


def _execute(
    harness: SkillEvalHarnessPort, receipt: S8CheckReceipt, tree: Path, sealed: Path
) -> None:
    with TemporaryDirectory() as tmp:
        output = Path(tmp) / "isolation"
        raw = harness.run_offline_suite(tree, sealed, output)
        if raw.passed and (not output.is_dir() or not any(output.iterdir())):
            raise ValueError("Isolation did not produce offline evidence")
    stages = raw.model_dump(mode="json")["check_summary_json"]
    receipt.catalog_exit_code = raw.catalog_exit_code
    receipt.drift_detected = raw.drift_detected
    receipt.check_summary_json = receipt.check_summary_json | stages
    if not raw.passed:
        raise ValueError(raw.blocking_error or "Offline check failed")
    if (
        raw.catalog_exit_code
        or raw.drift_detected
        or raw.blocking_error
        or list(stages) != ["catalog", "check", "isolation", "regression"]
        or not sc.suite_skips_allowed(stages, receipt.verified_baseline_json["allowed_skips"])
        or stages["isolation"].get("live_agent") != "not_run"
        or stages["regression"].get("skill_sha256") != receipt.generic_skill_sha256
        or raw.generic_skill_sha256 != receipt.generic_skill_sha256
    ):
        raise ValueError("Offline stages, skipped checks or regression digest do not match")


def full_pass(r: S8CheckReceipt) -> bool:
    stages = r.check_summary_json
    return (
        not r.cache_reused
        and not r.blocking_error
        and not r.catalog_exit_code
        and not r.drift_detected
        and stages.get("passed") is True
        and all(isinstance(stages.get(k), dict) for k in ("catalog", "regression"))
        and sc.suite_skips_allowed(stages, r.verified_baseline_json.get("allowed_skips"))
        and stages["isolation"].get("live_agent") == "not_run"
        and stages["regression"].get("skill_sha256") == r.generic_skill_sha256
    )


def approval_proof(db: Session, r: S8CheckReceipt) -> bool:
    if not r.cache_reused:
        return full_pass(r)
    proof_id = r.check_summary_json.get("generic_receipt_id")
    proof = db.get(S8CheckReceipt, proof_id) if isinstance(proof_id, str) else None
    return bool(
        proof
        and proof.skill_id == r.skill_id
        and full_pass(proof)
        and proof.check_summary_json.get("verified_generic_baseline")
        and proof.generic_skill_sha256 == r.generic_skill_sha256
        and _generic_key(proof.verified_baseline_json) == _generic_key(r.verified_baseline_json)
    )


def check(
    harness: SkillEvalHarnessPort,
    db: Session,
    receipt: S8CheckReceipt,
    generic: Path,
    baseline: Path,
    sealed_path: str,
    allow_cache: bool,
) -> None:
    key = receipt.verified_baseline_json
    sealed = baseline / sealed_path
    receipt.generic_skill_sha256 = compute_tree_digest(generic / sc.SKILL, packaged=False)
    matches = (
        receipt.generic_skill_sha256 == key["generic_skill_sha256"]
        and compute_tree_digest(generic / sc.EVAL) == key["eval_tree_sha256"]
    )
    prior = db.scalar(
        select(S8CheckReceipt)
        .where(
            S8CheckReceipt.skill_id == receipt.skill_id,
            S8CheckReceipt.verified_baseline_json.delete_path([_ENTERPRISE_PIN])
            == _generic_key(key),
            S8CheckReceipt.generic_skill_sha256 == key["generic_skill_sha256"],
            S8CheckReceipt.check_summary_json.contains(
                {"verified_generic_baseline": True, "passed": True}
            ),
            S8CheckReceipt.blocking_error.is_(None),
            S8CheckReceipt.cache_reused.is_(False),
        )
        .order_by(S8CheckReceipt.created_at.desc())
        .limit(1)
    )
    if prior and not full_pass(prior):
        prior = None
    if prior and matches and allow_cache:
        receipt.cache_reused = True
        receipt.check_summary_json = receipt.check_summary_json | {
            "generic_receipt_id": prior.receipt_id
        }
        return
    if prior is None and not matches:
        # A changed candidate cannot attest to the baseline. Verify the clean source separately.
        proof = S8CheckReceipt(
            skill_id=receipt.skill_id,
            receipt_id="s8-" + uuid4().hex,
            stage="s8a",
            proposal_or_bundle_id="baseline-" + key["verified_skill_commit"],
            verified_baseline_json=key,
            generic_skill_sha256=key["generic_skill_sha256"],
            cache_reused=False,
            check_summary_json={},
        )
        try:
            _execute(harness, proof, baseline, sealed)
        except ValueError as exc:
            raise ValueError("Configured offline baseline did not pass: " + str(exc)) from exc
        proof.check_summary_json |= {"verified_generic_baseline": True, "passed": True}
        db.add(proof)
        db.flush()
    _execute(harness, receipt, generic, sealed)
    receipt.check_summary_json = receipt.check_summary_json | {"verified_generic_baseline": matches}
