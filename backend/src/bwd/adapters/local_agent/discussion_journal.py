"""Write terminal receipts atomically outside the agent's work directory."""

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from bwd.ports.discussion_agent import DiscussionAgentPort, DiscussionPrompt, DiscussionReceipt


class DiscussionJournal:
    def __init__(self, root: Path, peer: DiscussionAgentPort):
        self.root = root.resolve()
        self.peer = peer

    def _paths(self, workspace: str, delivery: str) -> tuple[Path, Path]:
        if not re.fullmatch(r"[0-9a-f]{64}", workspace) or not re.fullmatch(
            r"[0-9a-f]{32}-[1-9][0-9]*", delivery
        ):
            raise ValueError("Invalid discussion receipt")
        session = self.root / workspace
        work, path = session / "work", session / (delivery + ".json")
        if any(p.is_symlink() for p in (session, work, path)):
            raise ValueError("Invalid discussion directory")
        return work, path

    def recover(self, workspace: str, delivery: str) -> DiscussionReceipt | None:
        _, path = self._paths(workspace, delivery)
        return DiscussionReceipt.model_validate_json(path.read_bytes()) if path.is_file() else None

    def exchange(
        self, workspace: str, delivery: str, external_id: str | None, prompt: DiscussionPrompt
    ) -> DiscussionReceipt:
        if saved := self.recover(workspace, delivery):
            return saved
        work, path = self._paths(workspace, delivery)
        exists = work.is_dir()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        work.parent.mkdir(mode=0o700, exist_ok=True)
        work.mkdir(mode=0o700, exist_ok=True)
        result = self.peer.run(str(work), external_id if exists else None, prompt)
        if not exists and external_id or not external_id and prompt.history:
            result = result.model_copy(update={"continuity": "rebuilt"})
        with NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as stream:
            stream.write(result.model_dump_json().encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, path)
        return result
