"""BA snapshots and an append-only catalog of downloadable report artifacts."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock

from bwd.adapters.mock.collector_history import load_history
from bwd.kernel.errors import NotFoundError
from bwd.ports.ba import BaTask, BaTaskBundle, BaTaskPage


def _key(task: BaTask) -> tuple[datetime, str]:
    return task.ba_updated_at, task.healing_task_id


class BaPlatformMock:
    def __init__(self, samples: Path, *, include_history: bool = True) -> None:
        self._tasks: dict[str, BaTaskBundle] = {}
        self._artifacts: dict[str, bytes] = {}
        self._lock = RLock()
        if include_history:
            history = load_history(samples)
            self._tasks.update(history.bundles)
            self._artifacts.update(history.artifacts)
        for path in sorted(samples.glob("*/ba.json")):
            self._load(path)
            if path.parent.name == "beta":
                self._load(path, "manual-beta", "43")
                self._load(path, "replaced-beta", "44")

    def _load(self, path: Path, variant: str = "", iid: str = "") -> None:
        raw = json.loads(path.read_bytes())
        task = raw["task"]
        original = task["healing_task_id"]
        key = variant or original
        if variant:
            task.update(
                healing_task_id=key,
                ba_source_id=f"ba-{key}",
                mr_iid=iid,
                mr_ref=f"{task['repo_id']}!{iid}",
            )
            raw["click_apply_event"] = False
        if key == "demo-alpha":
            # ANTI-02: the second outer build went green despite the missing manifest.
            task["outer_final_status"] = raw["rounds"][1]["outer_verify_status"] = "success"

        def artifact(name: str) -> str:
            ref = f"ba://{key}/{name}"
            data = (path.parent / name).read_bytes()
            self._artifacts[ref] = (
                data.replace(original.encode(), key.encode()) if variant else data
            )
            return ref

        if task["candidate_diff_uri"]:
            task["candidate_diff_uri"] = artifact(task["candidate_diff_uri"])
        for item in raw["rounds"]:
            if variant:
                item["invocation_id"] = f"{key}-{item['round_no']}"
                item["outer_verify_run_id"] = f"{key}-outer"
            item["artifact_refs"] = {k: artifact(v) for k, v in item.pop("artifacts_uris").items()}
        self.publish(BaTaskBundle.model_validate(raw))

    def publish(self, bundle: BaTaskBundle) -> None:
        with self._lock:
            key = bundle.task.healing_task_id
            old = self._tasks.get(key)
            if old and old.task.ba_updated_at >= bundle.task.ba_updated_at:
                raise ValueError("BA updates must advance the task timestamp")
            self._tasks[key] = bundle

    def upload_report(
        self, healing_task_id: str, round_no: int, data: bytes, updated_at: datetime
    ) -> None:
        with self._lock:
            raw = self.get_task_bundle(healing_task_id).model_dump(mode="json")
            # BA stamps the upload at ingestion. A clock tie must clear the
            # last visible key even if this task sorts before it.
            high = max(_key(b.task) for b in self._tasks.values())
            if (updated_at, healing_task_id) <= high:
                updated_at = high[0] + timedelta(microseconds=1)
            ref = f"ba://{healing_task_id}/{round_no}/report/{updated_at.isoformat()}"
            for item in raw["rounds"]:
                if item["round_no"] == round_no:
                    item["artifact_refs"]["report"] = ref
                    item["report_missing"] = False
                    raw["task"]["ba_updated_at"] = updated_at
                    self.publish(BaTaskBundle.model_validate(raw))
                    self._artifacts[ref] = data
                    return
            raise NotFoundError("Unknown BA round")

    def list_updated_tasks(self, cursor: str | None = None, limit: int = 200) -> BaTaskPage:
        if limit <= 0:
            raise ValueError("Page limit must be positive")
        after = None
        if cursor is not None:
            parts = json.loads(cursor)
            if (
                not isinstance(parts, list)
                or len(parts) != 2
                or not all(isinstance(v, str) and v for v in parts)
            ):
                raise ValueError("Invalid BA cursor")
            stamp = datetime.fromisoformat(parts[0])
            if stamp.tzinfo is None:
                raise ValueError("BA cursors require a timezone")
            after = stamp, parts[1]
        with self._lock:
            tasks = sorted(
                (b.task for b in self._tasks.values() if after is None or _key(b.task) > after),
                key=_key,
            )
        page = tasks[:limit]
        if page:
            stamp, key = _key(page[-1])
            cursor = json.dumps([stamp.isoformat(), key], separators=(",", ":"))
        return BaTaskPage(items=tuple(page), next_cursor=cursor, has_more=len(tasks) > limit)

    def get_task_bundle(self, healing_task_id: str) -> BaTaskBundle:
        with self._lock:
            if healing_task_id not in self._tasks:
                raise NotFoundError("Unknown BA task")
            return self._tasks[healing_task_id]

    def fetch_artifact_bytes(self, artifact_ref: str) -> bytes:
        with self._lock:
            if artifact_ref not in self._artifacts:
                raise NotFoundError("Unknown BA artifact")
            return self._artifacts[artifact_ref]
