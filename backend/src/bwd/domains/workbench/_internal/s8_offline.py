"""Verified baseline identity, full offline proof and S8a cache reuse."""

import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import S8CheckReceipt
from bwd.kernel.skills import SkillView, check_tree_path
from bwd.ports.kb_git import KbGitPort
from bwd.ports.skill_harness import SkillEvalHarnessPort

from . import s8_checks as sc

_ENTERPRISE_PIN = "verified_enterprise_commit"


def _generic_key(baseline: dict[str, Any]) -> dict[str, Any]:
    """Compare every input to the generic suite, including its exact nested configuration."""
    return {k: v for k, v in baseline.items() if k != _ENTERPRISE_PIN}


@dataclass(frozen=True)
class OfflineSuite:
    skill_dir: str
    eval_dir: str
    sealed_path: str
    allowed_skips: tuple[str, ...]
    runtime: dict[str, str]

    @classmethod
    def for_skill(cls, skill: SkillView) -> "OfflineSuite":
        if skill.eval_dir is None or skill.sealed_evidence_path is None:
            raise ValueError("S8 requires a registered offline suite")
        runtime: dict[str, str] = {}
        for name, value in skill.runtime_config_json.items():
            if (
                not name
                or "=" in name
                or "\0" in name
                or not isinstance(value, str)
                or "\0" in value
            ):
                raise ValueError(
                    "Skill runtime configuration requires environment variable strings"
                )
            runtime[name] = value
        return cls(
            skill.skill_dir,
            skill.eval_dir,
            skill.sealed_evidence_path,
            skill.allowed_skips,
            runtime,
        )

    @property
    def trusted_roots(self) -> tuple[str, ...]:
        roots = sorted({self.eval_dir, self.sealed_path})
        return tuple(p for p in roots if not any(p.startswith(q + "/") for q in roots if q != p))

    def install(self, git: KbGitPort, tree: Path, source: Path, commit: str) -> str:
        """Materialize the trusted suite at its registered location in a clean checkout."""
        changed = []
        for relative in self.trusted_roots:
            check_tree_path(source, relative)
            dest = tree
            for part in relative.split("/"):
                dest = dest / part
                if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
                    raise ValueError("Unsafe evaluation input path: " + relative)
            src = source / relative
            if dest.exists():
                check_tree_path(tree, relative)
                if compute_tree_digest(dest) == compute_tree_digest(src):
                    continue
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
            changed.append(relative)
        if changed:
            return git.commit_files(tree, changed, "Use verified evaluation sources")
        return commit

    def baseline_key(
        self, skill: SkillView, tree: Path, skill_pin: str, eval_pin: str, mode: str
    ) -> dict[str, Any]:
        catalog = tree / self.eval_dir / "behaviors.json"
        return dict(
            skill_id=skill.skill_id,
            git_repo_id=skill.git_repo_id,
            enterprise_repo_id=skill.enterprise_repo_id,
            skill_dir=self.skill_dir,
            eval_dir=self.eval_dir,
            sealed_evidence_path=self.sealed_path,
            supported_entry_scenarios=sorted(skill.supported_entry_scenarios),
            verified_skill_commit=skill_pin,
            verified_eval_commit=eval_pin,
            sealed_evidence_ref=f"{skill.git_repo_id}@{eval_pin}/{self.sealed_path}",
            sealed_evidence_sha256=compute_tree_digest(tree / self.sealed_path),
            runtime_config={"harness": mode, "environment": self.runtime},
            allowed_skips=sorted(self.allowed_skips),
            generic_skill_sha256=compute_tree_digest(tree / self.skill_dir, packaged=False),
            eval_tree_sha256=compute_tree_digest(tree / self.eval_dir),
            spec_sha256=sc.sha(catalog.read_bytes()) if catalog.is_file() else None,
        )


def enterprise_pin(git: KbGitPort, skill_commit: str, skill: SkillView) -> str:
    if skill.enterprise_repo_id is None:
        raise ConflictError("Standalone Skill has no enterprise repository")
    return git.verified_enterprise_commit(
        skill.git_repo_id,
        skill_commit,
        skill.enterprise_repo_id,
        skill.verified_enterprise_ref or "refs/bwd/seed",
        skill_id=skill.skill_id,
        skill_dir=skill.skill_dir,
    )


def require_current(receipt: S8CheckReceipt, skill: SkillView, git: KbGitPort, mode: str) -> None:
    proof = receipt.verified_baseline_json
    try:
        suite = OfflineSuite.for_skill(skill)
        source = git.resolve_commit(skill.git_repo_id, skill.verified_ref)
        if proof.get("verified_skill_commit") != source:
            raise ConflictError("Skill source differs from the receipt. Rerun S8")
        enterprise = enterprise_pin(git, source, skill) if skill.enterprise_repo_id else None
        if proof.get(_ENTERPRISE_PIN) != enterprise:
            raise ConflictError("Enterprise baseline differs from the receipt. Rerun S8")
        pin = git.resolve_commit(skill.git_repo_id, skill.verified_eval_ref or skill.verified_ref)
        with git.open_worktree(skill.git_repo_id, pin) as tree:
            check_tree_path(tree, suite.sealed_path)
            expected = dict(
                git_repo_id=skill.git_repo_id,
                enterprise_repo_id=skill.enterprise_repo_id,
                skill_dir=skill.skill_dir,
                eval_dir=suite.eval_dir,
                supported_entry_scenarios=sorted(skill.supported_entry_scenarios),
                sealed_evidence_path=suite.sealed_path,
                verified_eval_commit=pin,
                sealed_evidence_sha256=compute_tree_digest(tree / suite.sealed_path),
                runtime_config={"harness": mode, "environment": suite.runtime},
                allowed_skips=sorted(suite.allowed_skips),
            )
    except (OSError, ValueError, NotFoundError) as exc:
        raise ConflictError("Cannot verify current Skill inputs. Rerun S8") from exc
    if any(k not in proof or proof[k] != v for k, v in expected.items()):
        raise ConflictError("Skill inputs differ from the receipt. Rerun S8")


def _execute(
    harness: SkillEvalHarnessPort,
    receipt: S8CheckReceipt,
    tree: Path,
    sealed: Path,
    suite: OfflineSuite,
) -> None:
    eval_tree = tree / suite.eval_dir
    trusted_digests = compute_tree_digest(eval_tree), compute_tree_digest(sealed)
    with TemporaryDirectory() as tmp:
        output = Path(tmp) / "isolation"
        raw = harness.run_offline_suite(
            tree,
            sealed,
            output,
            skill_dir=suite.skill_dir,
            eval_dir=suite.eval_dir,
            runtime_config=suite.runtime,
        )
        if raw.passed and (not output.is_dir() or not any(output.iterdir())):
            raise ValueError("Isolation did not produce offline evidence")
    stages = raw.model_dump(mode="json")["check_summary_json"]
    receipt.catalog_exit_code = raw.catalog_exit_code
    receipt.drift_detected = raw.drift_detected
    receipt.check_summary_json = receipt.check_summary_json | stages
    if not raw.passed:
        raise ValueError(raw.blocking_error or "Offline check failed")
    if trusted_digests != (compute_tree_digest(eval_tree), compute_tree_digest(sealed)):
        raise ValueError("Offline suite changed trusted evaluation inputs")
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
    suite: OfflineSuite,
    allow_cache: bool,
) -> None:
    key = receipt.verified_baseline_json
    sealed = baseline / suite.sealed_path
    receipt.generic_skill_sha256 = compute_tree_digest(generic / suite.skill_dir, packaged=False)
    matches = (
        receipt.generic_skill_sha256 == key["generic_skill_sha256"]
        and compute_tree_digest(generic / suite.eval_dir) == key["eval_tree_sha256"]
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
        receipt.catalog_exit_code = prior.catalog_exit_code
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
            _execute(harness, proof, baseline, sealed, suite)
        except ValueError as exc:
            raise ValueError("Configured offline baseline did not pass: " + str(exc)) from exc
        proof.check_summary_json |= {"verified_generic_baseline": True, "passed": True}
        db.add(proof)
        db.flush()
    _execute(harness, receipt, generic, sealed, suite)
    receipt.check_summary_json = receipt.check_summary_json | {"verified_generic_baseline": matches}
