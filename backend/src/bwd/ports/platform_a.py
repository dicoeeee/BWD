from pathlib import Path
from typing import Protocol

from bwd.kernel.dtos import Sha256
from bwd.ports.common import Record


class PlatformAActiveState(Record):
    active_version: str
    active_enterprise_bundle_sha256: Sha256
    in_flight: bool = False


class PlatformAActivateReceipt(PlatformAActiveState):
    skill_name: str
    previous_version: str


class PlatformAPort(Protocol):
    def get_active_version(self, skill_name: str) -> PlatformAActiveState: ...
    def upload_and_activate(
        self,
        skill_name: str,
        version: str,
        bundle_archive_path: Path,
        expected_enterprise_bundle_sha256: str,
        idempotency_key: str,
    ) -> PlatformAActivateReceipt: ...
    def rollback_to_version(
        self,
        skill_name: str,
        target_version: str,
        expected_current_version: str,
    ) -> PlatformAActivateReceipt: ...
