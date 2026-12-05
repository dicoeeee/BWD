from bwd.ports.ba import BaTaskBundle, BaTaskPage


class EnterpriseBa:
    def list_updated_tasks(self, cursor: str | None = None, limit: int = 200) -> BaTaskPage:
        raise NotImplementedError("EnterpriseBa is not configured")

    def get_task_bundle(self, healing_task_id: str) -> BaTaskBundle:
        raise NotImplementedError("EnterpriseBa is not configured")

    def fetch_artifact_bytes(self, artifact_ref: str) -> bytes:
        raise NotImplementedError("EnterpriseBa is not configured")
