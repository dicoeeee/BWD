"""S8a and S8b run against detached, committed Git inputs and a separately pinned baseline."""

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
from bwd.kernel.skills import SkillView, check_tree_path, relative_path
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


def _check_targets(
    row: ImprovementProposal, suite: s8_offline.OfflineSuite, *, generic: bool
) -> None:
    for path in row.target_files:
        relative_path(path)
        if not generic:
            continue
        target = Path(path)
        if any(
            target.is_relative_to(root) or Path(root).is_relative_to(target)
            for root in suite.trusted_roots
        ):
            raise ConflictError("Candidate Diff cannot edit trusted evaluation inputs")
        if not path.startswith(suite.skill_dir + "/"):
            raise ConflictError("Candidate Diff must stay within the registered Skill directory")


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

    def require_suite(self, db: Session, skill_id: str) -> SkillView:
        try:
            skill = skill_queries.skill(db, skill_id)
            if skill.eval_dir is None:
                raise ConflictError("S8 requires a registered offline suite")
            self.check_paths(skill)
            return skill
        except ValueError as exc:
            raise ConflictError(str(exc)) from exc

    def enterprise_pin(self, skill_commit: str, skill: SkillView) -> str:
        return s8_offline.enterprise_pin(self.git, skill_commit, skill)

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
        if not rows or any(row.skill_id != rows[0].skill_id for row in rows):
            raise ConflictError("S8 requires proposals from the same Skill")
        skill = self.require_suite(db, rows[0].skill_id)
        suite = s8_offline.OfflineSuite.for_skill(skill)
        generic_id, enterprise_id = skill.git_repo_id, skill.enterprise_repo_id
        layered = enterprise_id is not None
        key = receipt_id or "s8-" + uuid4().hex
        pin = git.resolve_commit(generic_id, skill.verified_ref)
        eval_pin = git.resolve_commit(generic_id, skill.verified_eval_ref or skill.verified_ref)
        package_root = "bundle" if layered else skill.skill_dir
        if any(
            skill.skill_dir == path or skill.skill_dir.startswith(path + "/")
            for path in suite.trusted_roots
        ):
            raise ConflictError("Trusted evaluation inputs cannot contain the Skill source")
        if layered and any(
            path.split("/")[0] == package_root for path in (skill.skill_dir, *suite.trusted_roots)
        ):
            raise ConflictError("Layered Skill inputs cannot occupy the package root")
        r = S8CheckReceipt(
            skill_id=skill.skill_id,
            receipt_id=key,
            stage="s8b" if merged else "s8a",
            cache_reused=False,
            proposal_or_bundle_id=key if merged else rows[0].proposal_id,
            catalog_exit_code=-1,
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

            trees: dict[str, Path] = {}
            try:
                check_tree_path(baseline, skill.skill_dir)
                suite.install(git, baseline, eval_base, pin)
                r.verified_baseline_json = suite.baseline_key(
                    skill, baseline, pin, eval_pin, cfg.adapter_modes["skill_harness"]
                )
                r.generic_skill_sha256 = r.verified_baseline_json["generic_skill_sha256"]
                snapshot, kb_pins = self.kb_pins(db)
                pins = {**kb_pins, generic_id: pin}
                enterprise_base = None
                if enterprise_id is not None:
                    enterprise_pin = self.enterprise_pin(pin, skill)
                    r.verified_baseline_json["verified_enterprise_commit"] = enterprise_pin
                    pins[enterprise_id] = enterprise_pin
                    enterprise_base = checkout(enterprise_id, enterprise_pin)
                    sc.check_enterprise_tree(enterprise_base)
                if {generic_id, enterprise_id} & kb_pins.keys() or generic_id == enterprise_id:
                    raise ConflictError("Skill, enterprise and KB repositories must be distinct")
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
                    if repo not in pins:
                        raise ConflictError(
                            "Proposal repository does not belong to this Skill or shared KB"
                        )
                    _check_targets(row, suite, generic=repo == generic_id)
                    if (merged or repo == enterprise_id) and pins[repo] != base:
                        raise ConflictError(
                            "Proposal base differs from the verified repository commit"
                        )
                    if repo not in trees:
                        trees[repo] = checkout(repo, base)
                        if repo == generic_id:
                            suite.install(git, trees[repo], eval_base, base)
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
                        target_enterprise = repo == enterprise_id
                        profile_root = "" if target_enterprise else None
                        if not layered and repo == generic_id:
                            profile_root = skill.skill_dir
                        policy_migrations.metadata(
                            db,
                            row,
                            enterprise_base or baseline / skill.skill_dir,
                            tree if target_enterprise else tree / skill.skill_dir,
                            self.samples,
                            profiles_root=profile_root,
                        )
                        r.check_summary_json = binding(row)
                if generic_id not in trees:
                    trees[generic_id] = checkout(generic_id, pin)
                    generic_commit = suite.install(git, trees[generic_id], eval_base, pin)
                generic = trees[generic_id]
                sc.check_generic(
                    baseline,
                    generic,
                    skill_dir=skill.skill_dir,
                    multi_entry=len(skill.supported_entry_scenarios) >= 2,
                )
                confirmations = [
                    i for p in rows for i in p.spec_review_items or [] if i.get("confirmed_by")
                ]
                if confirmations:
                    sc.confirm_sources(generic, confirmations, skill.skill_dir, suite.eval_dir)
                    generic_commit = git.commit_files(
                        generic,
                        [suite.eval_dir + "/behaviors.json"],
                        "Confirm reviewed requirement digests",
                    )
                s8_offline.check(
                    self.harness,
                    db,
                    r,
                    generic,
                    baseline,
                    suite,
                    not merged
                    and all(p.recommended_eval_tags["target_repo"] != generic_id for p in rows),
                )
                # The offline runner may have created local caches. Package the checked commit.
                generic = checkout(generic_id, generic_commit)
                if enterprise_id is not None and enterprise_base is not None:
                    package = sc.assemble(
                        generic,
                        trees.get(enterprise_id, enterprise_base),
                        skill_dir=skill.skill_dir,
                    )
                    sc.check_entry_size(baseline / skill.skill_dir, package)
                    policy_repo, profiles_root = enterprise_id, ""
                    profiles_base, profiles_candidate = enterprise_base, package / "enterprise"
                else:
                    package = generic / skill.skill_dir
                    policy_repo, profiles_root = generic_id, skill.skill_dir
                    profiles_base, profiles_candidate = baseline / skill.skill_dir, package
                r.enterprise_bundle_sha256 = compute_tree_digest(package, packaged=True)
                sc.check_bundle(profiles_candidate, cfg.fixtures_dir, layered=layered)
                if changed_kb:
                    validate_commits(git, kb_pins | changed_kb)
                if merged:
                    migrations = policy_migrations.merged(
                        db,
                        rows,
                        policy_repo,
                        profiles_base,
                        profiles_candidate,
                        self.samples,
                        profiles_root=profiles_root,
                    )
                    bundle_msg = (
                        f"Assemble checked enterprise candidate\n\n"
                        f"BWD-Skill-Id: {skill.skill_id}\nBWD-Skill-Dir: {skill.skill_dir}\n"
                        f"BWD-Enterprise-Repo: {enterprise_id}\n"
                    )
                    commit = (
                        git.commit_files(generic, [package_root], bundle_msg)
                        if layered
                        else generic_commit
                    )
                    tag = "candidate-" + key
                    # Read the exact commit back before publishing an immutable tag.
                    with git.open_worktree(generic_id, commit) as final:
                        if (
                            compute_tree_digest(final / skill.skill_dir, packaged=False)
                            != r.generic_skill_sha256
                            or compute_tree_digest(final / package_root, packaged=True)
                            != r.enterprise_bundle_sha256
                        ):
                            raise ValueError(
                                "Packaged commit does not reproduce the checked digests"
                            )
                    if changed_kb or snapshot is None:
                        snapshot = self.kb.build(
                            kb_pins | changed_kb, expected_base=kb_pins
                        ).snapshot_id
                    git.create_immutable_tag(
                        generic_id, commit, tag, "S8b verified Skill candidate"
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
                        "package_root": package_root,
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
                        row.spec_review_items = sc.impacted(
                            trees[generic_id], skill.skill_dir, suite.eval_dir
                        )
                    except (ValueError, KeyError, OSError):
                        row.spec_review_items = []
                    r.drift_detected = bool(row.spec_review_items)
        db.add(r)
        db.flush()
        return r
