"""A read-only coding discussion. The host validates edits against pinned files."""

from typing import Literal, Protocol

from pydantic import Field

from bwd.ports.common import Record


class DiscussionAgentError(RuntimeError):
    """A safe, user-visible reason supplied by the host adapter."""


class DiscussionRef(Record):
    ref: str
    label: str
    version: str
    text: str
    task_id: str | None = None
    round_no: int | None = None
    snapshot_id: str | None = None
    node_ref: str | None = None
    proposal_id: str | None = None
    pattern_id: str | None = None
    card_id: str | None = None
    batch_run_id: str | None = None
    run_uuid: str | None = None


class DraftEdit(Record):
    path: str
    before: str = Field(min_length=1, max_length=48000)
    after: str = Field(max_length=48000)


class DiscussionAnswer(Record):
    answer: str = Field(min_length=1, max_length=24000, pattern=r"\S")
    citations: tuple[str, ...] = ()
    edits: tuple[DraftEdit, ...] = Field(default=(), max_length=16)


class DiscussionExchange(Record):
    kind: str
    message: str
    answer: str | None = None
    citations: tuple[str, ...] = ()
    evidence: tuple[DiscussionRef, ...] = ()
    draft: str | None = None


class DiscussionPrompt(Record):
    kind: Literal["question", "constraint", "draft"]
    message: str
    history: tuple[DiscussionExchange, ...]
    evidence: tuple[DiscussionRef, ...]
    repo: str
    base: str
    files: dict[str, str]


class DiscussionReceipt(Record):
    model_name: str | None = None
    external_id: str
    continuity: Literal["new", "resumed", "rebuilt"]
    answer: DiscussionAnswer


class DiscussionAgentPort(Protocol):
    def run(
        self, workspace: str, external_id: str | None, prompt: DiscussionPrompt
    ) -> DiscussionReceipt: ...


class DiscussionSessionPort(Protocol):
    def exchange(
        self, workspace: str, delivery: str, external_id: str | None, prompt: DiscussionPrompt
    ) -> DiscussionReceipt: ...
    def recover(self, workspace: str, delivery: str) -> DiscussionReceipt | None: ...
