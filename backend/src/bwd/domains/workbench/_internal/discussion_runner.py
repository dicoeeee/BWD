"""Durable claim, external dispatch and checked publication in separate transactions."""

import difflib
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models import WorkbenchDiscussion as Thread
from bwd.kernel.models import WorkbenchDiscussionTurn as Turn
from bwd.ports.auth import AuthIdentityPort
from bwd.ports.discussion_agent import (
    DiscussionAgentError,
    DiscussionAnswer,
    DiscussionExchange,
    DiscussionPrompt,
    DiscussionSessionPort,
)

from .discussion_material import Subject, digest
from .discussions import Discussions, history


def draft_patch(files: dict[str, str], result: DiscussionAnswer) -> tuple[str | None, list[str]]:
    changed = files.copy()
    for edit in result.edits:
        content = changed.get(edit.path)
        if (
            content is None
            or "\n" in edit.path
            or "\t" in edit.path
            or content.count(edit.before) != 1
        ):
            raise ValueError("草案没有准确匹配目标文件和基线。")
        changed[edit.path] = content.replace(edit.before, edit.after, 1)
    parts = []
    for path, before in files.items():
        for line in difflib.unified_diff(
            before.splitlines(True), changed[path].splitlines(True), "a/" + path, "b/" + path
        ):
            parts.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(parts) or None, [p for p in files if files[p] != changed[p]]


class DiscussionRunner:
    def __init__(
        self, service: Discussions, peer: DiscussionSessionPort, identities: AuthIdentityPort
    ):
        self.service, self.peer, self.identities = service, peer, identities

    def pending(self) -> list[str]:
        with self.service.read() as db:
            return list(
                db.scalars(
                    select(Turn.discussion_id)
                    .where(Turn.state.in_(["queued", "running"]))
                    .distinct()
                    .limit(200)
                )
            )

    def run(self, thread_id: str) -> None:
        # Session-level lock only on this conversation. The connection has no open
        # transaction during model execution, and process death releases the lock.
        with self.service.engine.connect() as conn:
            lock = func.hashtextextended("bwd:discussion:" + thread_id, 0)
            if not conn.scalar(select(func.pg_try_advisory_lock(lock))):
                return
            conn.commit()
            try:
                for _ in range(20):
                    if not self._next(thread_id):
                        break
            finally:
                conn.execute(select(func.pg_advisory_unlock(lock)))
                conn.commit()

    def _authorized(
        self, db: Session, thread: Thread, row: Turn
    ) -> tuple[TrustedCallerIdentity, Subject]:
        who = self.identities.resolve_user(row.actor)
        kind, key = row.context.get("origin", (thread.subject_kind, thread.subject_id))
        s = self.service.materials.subject(
            db,
            who,
            thread.skill_id,
            kind,
            key,
            row.week_key,
            write=True,
        )
        if (
            s.key != thread.subject_id
            or s.version != row.evidence_version
            or not self.service.materials.readable(db, who, s.skill, row.context)
        ):
            raise ConflictError("证据或授权已变化。")
        return who, s

    def _prepare(
        self, db: Session, thread: Thread, row: Turn, who: TrustedCallerIdentity, s: Subject
    ) -> tuple[DiscussionPrompt, str, str | None]:
        earlier = [
            t
            for t in history(db, thread)
            if t.ordinal < row.ordinal and t.kind in ("question", "constraint", "draft")
        ]
        parent_ids = row.context["parents"]
        parent_rows = {
            p.turn_id: p for p in db.scalars(select(Turn).where(Turn.turn_id.in_(parent_ids)))
        }
        included = [
            parent_rows[key]
            for key in parent_ids
            if key in parent_rows
            and (parent_rows[key].state == "completed" or parent_rows[key].kind == "constraint")
            and self.service.materials.readable(db, who, s.skill, parent_rows[key].context)
        ]
        human_only = set(row.context.get("human_only", []))
        records = tuple(
            DiscussionExchange(
                kind=t.kind,
                message=t.text,
                answer=None if t.turn_id in human_only else (t.result or {}).get("answer"),
                citations=() if t.turn_id in human_only else (t.result or {}).get("citations", ()),
                evidence=() if t.turn_id in human_only else tuple(t.context["refs"]),
                draft=None if t.turn_id in human_only else (t.result or {}).get("diff"),
            )
            for t in included
        )
        grant = digest([who.user_id, sorted(who.allowed_products), sorted(who.allowed_projects)])
        last = included[-1] if included else None
        reuse = (
            last
            and not human_only
            and earlier
            and last is earlier[-1]
            and last.result
            and row.attempt == 0
            and last.result.get("grant") == grant
            and last.evidence_version == s.version
        )
        # Only reuse an external session whose entire transcript is still allowed.
        if reuse and last and last.result:
            reuse = last.result["lineage"] == [t.turn_id for t in included]
        work = (
            last.result["workspace"]
            if reuse and last and last.result
            else digest([thread.discussion_id, row.turn_id, row.attempt, grant])
        )
        external = last.result["external"] if reuse and last and last.result else None
        row.context = row.context | {
            "workspace": work,
            "run_grant": grant,
            "lineage": [t.turn_id for t in included] + [row.turn_id],
            "constraints": [t.text for t in included if t.kind == "constraint"],
        }
        prompt = DiscussionPrompt.model_validate(
            dict(
                kind=row.kind,
                message=row.text,
                history=records,
                evidence=row.context["refs"],
                repo=s.repo,
                base=s.base,
                files=s.files,
            )
        )
        return prompt, work, external

    def _next(self, thread_id: str) -> bool:
        with self.service.write.begin() as db:
            row = db.scalar(
                select(Turn)
                .where(Turn.discussion_id == thread_id, Turn.state.in_(["queued", "running"]))
                .order_by(Turn.ordinal)
                .limit(1)
                .with_for_update()
            )
            if not row:
                return False
            thread = db.get_one(Thread, thread_id)
            try:
                who, s = self._authorized(db, thread, row)
            except (ConflictError, ForbiddenError, NotFoundError):
                row.state, row.error = "interrupted", "证据或授权已变化，请重新核对。"
                return True
            recover = row.state == "running"
            if recover:
                workspace = row.context["workspace"]
                prompt, external = None, None
            else:
                prompt, workspace, external = self._prepare(db, thread, row, who, s)
                row.attempt += 1
                row.state, row.error = "running", None
            turn, attempt = row.turn_id, row.attempt
            delivery = f"{turn}-{attempt}"
        result: dict[str, Any] | None = None
        error = None
        try:
            if recover:
                receipt = self.peer.recover(workspace, delivery)
                if receipt is None:
                    raise InterruptedError
            else:
                assert prompt is not None
                receipt = self.peer.exchange(workspace, delivery, external, prompt)
            answer = receipt.answer
            if set(answer.citations) - {r["ref"] for r in row.context["refs"]}:
                raise ValueError("Unverified citation")
            patch, changed_paths = draft_patch(s.files, answer)
            if (row.kind == "draft" and not patch) or (row.kind != "draft" and patch):
                raise ValueError("Inconsistent draft")
            result = dict(
                model_name=receipt.model_name,
                answer=answer.answer,
                citations=answer.citations,
                diff=patch,
                changed_paths=changed_paths,
                continuity=receipt.continuity,
                workspace=workspace,
                external=receipt.external_id,
                grant=row.context["run_grant"],
                lineage=row.context["lineage"],
            )
        except DiscussionAgentError as exc:
            error = str(exc)
        except InterruptedError:
            error = "上次执行没有可核实的完成回执，可重试并重建上下文。"
        except (TimeoutError, OSError, RuntimeError, ValueError):
            error = "Agent 未返回可验证的答复，请检查连接、引用或草案后重试。"
        with self.service.write.begin() as db:
            current = db.get_one(Turn, turn, with_for_update=True)
            if current.attempt != attempt or current.state != "running":
                return True
            try:
                who, _ = self._authorized(db, db.get_one(Thread, thread_id), current)
                if current.context["run_grant"] != digest(
                    [who.user_id, sorted(who.allowed_products), sorted(who.allowed_projects)]
                ):
                    raise ConflictError("Grant changed")
            except (ConflictError, ForbiddenError, NotFoundError):
                result, error = None, "执行期间证据或授权已更新，请重新核对。"
            current.result, current.error = result, error
            current.state = "interrupted" if error else "completed"
        return True
