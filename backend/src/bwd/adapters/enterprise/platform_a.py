from pathlib import Path

from bwd.ports.platform_a import PlatformAActivateReceipt, PlatformAActiveState


class EnterprisePlatformA:
    def get_active_version(self, skill_name: str) -> PlatformAActiveState:
        raise NotImplementedError("EnterprisePlatformA is not configured")

    def upload_and_activate(
        self,
        skill_name: str,
        version: str,
        bundle_archive_path: Path,
        expected_enterprise_bundle_sha256: str,
        idempotency_key: str,
    ) -> PlatformAActivateReceipt:
        raise NotImplementedError("EnterprisePlatformA is not configured")

    def rollback_to_version(
        self,
        skill_name: str,
        target_version: str,
        expected_current_version: str,
    ) -> PlatformAActivateReceipt:
        raise NotImplementedError("EnterprisePlatformA is not configured")
