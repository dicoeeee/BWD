"""S8a and S8b run against detached, committed Git inputs and a separately pinned baseline."""

import shutil
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from bwd.domains.kb.facade import (
    AdmissionError,
    KnowledgeBase,
    file_access_scopes,
    validate_commits,
)
from bwd.kernel import skill_queries
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import ImprovementProposal, KbSnapshot, S8CheckReceipt, SyncCursor
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.eval_service import EvalServicePort
from bwd.ports.skill_harness import SkillEvalHarnessPort, SkillPathCheck

from . import policy_migrations, s8_offline
from . import s8_checks as sc


def binding(row: ImprovementProposal) -> dict[str, Any]:
    meta = row.recommended_eval_tags
    return dict(
        diff_sha256=sc.sha(row.git_diff_text.encode()),
        target_repo=meta["target_repo"],
        base_version=meta["base_version"],
        target_files=list(row.target_files),
    )


class S8Runner:
    def __init__(
        self,
        settings: Settings,
        kb: KnowledgeBase,
        harness: SkillEvalHarnessPort,
        samples: EvalServicePort,
        check_paths: SkillPathCheck,
    ):
        self.config, self.kb, self.git = settings, kb, kb.git
        self.harness, self.samples = harness, samples
        self.check_paths = check_paths

    def require_suite(self, db: Session) -> None:
        skill = skill_queries.skill(db, DEFAULT_SKILL)
        if skill.eval_dir is None:
            raise ConflictError("S8b requires a registered offline suite")
        self.check_paths(skill)

    def enterprise_pin(self, skill_commit: str) -> str:
        cfg = self.config
        return self.git.verified_enterprise_commit(
            cfg.s8_generic_repo,
            skill_commit,
            cfg.s8_enterprise_repo,
            cfg.s8_verified_enterprise_ref,
        )

    def kb_pins(self, db: Session) -> tuple[str | None, dict[str, str]]:
        cursor = db.get(SyncCursor, "kb.compose")
        snap = db.get(KbSnapshot, cursor.cursor) if cursor and cursor.cursor else None
        if snap and snap.build_status == "ready":
            return snap.snapshot_id, {k: v["commit_sha"] for k, v in snap.repo_commits.items()}
        return None, {k: self.git.resolve_commit(k, "main") for k in self.kb.repo_ids}

    def run(
        self,
        db: Session,
        rows: Sequence[ImprovementProposal],
        *,
        merged: bool = False,
        receipt_id: str | None = None,
    ) -> S8CheckReceipt:
        cfg, git = self.config, self.git
        if any(row.skill_id != DEFAULT_SKILL for row in rows):
            raise ConflictError("S8 is enabled only for the default Skill")
        generic_id, enterprise_id = cfg.s8_generic_repo, cfg.s8_enterprise_repo
        key = receipt_id or "s8-" + uuid4().hex
        pin = git.resolve_commit(generic_id, cfg.s8_verified_ref)
        eval_pin = (
            git.resolve_commit(generic_id, cfg.s8_verified_eval_ref)
            if cfg.s8_verified_eval_ref
            else pin
        )
        r = S8CheckReceipt(
            skill_id=DEFAULT_SKILL,
            receipt_id=key,
            stage="s8b" if merged else "s8a",
            cache_reused=False,
            proposal_or_bundle_id=key if merged else rows[0].proposal_id,
            catalog_exit_code=0,
            drift_detected=False,
            verified_baseline_json={"verified_skill_commit": pin},
            generic_skill_sha256="",
            check_summary_json={},
        )
        with ExitStack() as stack:

            def checkout(repo: str, ref: str) -> Path:
                return stack.enter_context(git.open_worktree(repo, ref))

            baseline = checkout(generic_id, pin)
            eval_base = checkout(generic_id, eval_pin) if eval_pin != pin else baseline

            def pin_eval(tree: Path, original: str) -> str:
                if compute_tree_digest(tree / sc.EVAL) == compute_tree_digest(eval_base / sc.EVAL):
                    return original
                shutil.rmtree(tree / sc.EVAL)
                shutil.copytree(eval_base / sc.EVAL, tree / sc.EVAL)
                return git.commit_files(tree, [sc.EVAL], "Use verified evaluation sources")

            trees: dict[str, Path] = {}
            r.generic_skill_sha256 = compute_tree_digest(baseline / sc.SKILL, packaged=False)
            try:
                generic_commit = pin_eval(baseline, pin)
                r.verified_baseline_json = s8_offline.baseline_key(cfg, baseline, pin, eval_pin)
                enterprise_pin = self.enterprise_pin(pin)
                r.verified_baseline_json |= {"verified_enterprise_commit": enterprise_pin}
                enterprise_base = checkout(enterprise_id, enterprise_pin)
                snapshot, kb_pins = self.kb_pins(db)
                pins = {
                    generic_id: pin,
                    enterprise_id: enterprise_pin,
                    **kb_pins,
                }
                changed_kb = {}
                for row in rows:
                    meta = row.recommended_eval_tags
                    repo, base = meta["target_repo"], meta["base_version"]
                    if merged:
                        proof = db.get(S8CheckReceipt, row.s8a_receipt_id)
                        if (
                            not proof
                            or proof.skill_id != row.skill_id
                            or proof.verified_baseline_json != r.verified_baseline_json
                        ):
                            raise ConflictError("Verified baseline changed since S8a approval")
                    if (merged or repo == enterprise_id) and pins[repo] != base:
                        raise ConflictError(
                            "Proposal base differs from the verified repository commit"
                        )
                    if repo not in trees:
                        trees[repo] = checkout(repo, base)
                        if repo == generic_id:
                            pin_eval(trees[repo], base)
                    tree = trees[repo]
                    commit = git.apply_diff(tree, row.git_diff_text, row.target_files)
                    if repo == generic_id:
                        generic_commit = commit
                    if repo in kb_pins:
                        changed_kb[repo] = commit
                        if not merged:
                            row.recommended_eval_tags = meta | {
                                "candidate_scopes": file_access_scopes(
                                    git.read_tree(repo, commit), row.target_files
                                )
                            }
                    if not merged:
                        policy_migrations.metadata(
                            db,
                            row,
                            enterprise_base,
                            tree,
                            self.samples,
                            enterprise=repo == enterprise_id,
                        )
                        r.check_summary_json = binding(row)
                if generic_id not in trees:
                    trees[generic_id] = checkout(generic_id, pin)
                    generic_commit = pin_eval(trees[generic_id], pin)
                generic = trees[generic_id]
                sc.check_generic(baseline, generic)
                confirmations = [
                    i for p in rows for i in p.spec_review_items or [] if i.get("confirmed_by")
                ]
                if confirmations:
                    sc.confirm_sources(generic, confirmations)
                    generic_commit = git.commit_files(
                        generic, [sc.BEHAVIORS], "Confirm reviewed requirement digests"
                    )
                s8_offline.check(
                    self.harness,
                    db,
                    r,
                    generic,
                    baseline,
                    cfg.s8_sealed_path,
                    not merged
                    and all(p.recommended_eval_tags["target_repo"] != generic_id for p in rows),
                )
                # The offline runner may have created local caches. Package the checked commit.
                generic = checkout(generic_id, generic_commit)
                bundle = sc.assemble(generic, trees.get(enterprise_id, enterprise_base))
                r.enterprise_bundle_sha256 = compute_tree_digest(bundle, packaged=True)
                sc.check_bundle(baseline, bundle, cfg.fixtures_dir)
                if changed_kb:
                    validate_commits(git, kb_pins | changed_kb)
                if merged:
                    migrations = policy_migrations.merged(
                        db,
                        rows,
                        enterprise_id,
                        enterprise_base,
                        bundle / "enterprise",
                        self.samples,
                    )
                    if changed_kb or snapshot is None:
                        snapshot = self.kb.build(
                            kb_pins | changed_kb, expected_base=kb_pins
                        ).snapshot_id
                    commit = git.commit_files(
                        generic, ["bundle"], "Assemble checked enterprise candidate"
                    )
                    tag = "candidate-" + key
                    # Read the exact commit back before publishing an immutable tag.
                    with git.open_worktree(generic_id, commit) as final:
                        if (
                            compute_tree_digest(final / sc.SKILL, packaged=False)
                            != r.generic_skill_sha256
                            or compute_tree_digest(final / "bundle", packaged=True)
                            != r.enterprise_bundle_sha256
                        ):
                            raise ValueError(
                                "Packaged commit does not reproduce the checked digests"
                            )
                    git.create_immutable_tag(
                        generic_id, commit, tag, "S8b verified enterprise candidate"
                    )
                    if git.resolve_commit(generic_id, "refs/tags/" + tag) != commit:
                        raise ConflictError(
                            "Immutable candidate tag does not point at the verified commit"
                        )
                    for repo, sha in changed_kb.items():
                        git.create_immutable_tag(repo, sha, tag, "S8b verified KB snapshot member")
                    r.check_summary_json = r.check_summary_json | {
                        "candidate_tag": tag,
                        "candidate_repo": generic_id,
                        "candidate_commit": commit,
                        "candidate_snapshot_id": snapshot,
                        "proposal_ids": [p.proposal_id for p in rows],
                        "rules": [
                            rule for p in rows for rule in p.recommended_eval_tags.get("rules", [])
                        ],
                        "policy_migrations": migrations,
                    }
                r.check_summary_json = r.check_summary_json | {"passed": True}
            except (
                ValueError,
                KeyError,
                OSError,
                AdmissionError,
                ConflictError,
                NotFoundError,
            ) as exc:
                r.blocking_error = str(exc) or type(exc).__name__
                if merged:
                    r.check_summary_json |= {
                        "passed": False,
                        "proposal_ids": [p.proposal_id for p in rows],
                    }
                elif r.drift_detected and generic_id in trees:
                    row = rows[0]
                    try:
                        row.spec_review_items = sc.impacted(trees[generic_id])
                    except (ValueError, KeyError, OSError):
                        row.spec_review_items = []
                    r.drift_detected = bool(row.spec_review_items)
        db.add(r)
        db.flush()
        return r
