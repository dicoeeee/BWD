import tarfile
import zipfile
from pathlib import Path
from threading import RLock
from typing import Literal, get_args

from bwd.adapters.mock.bundles import bundle_digest
from bwd.kernel.errors import (
    ConflictError,
    NotFoundError,
    PlatformATerminalError,
    PlatformATimeoutError,
)
from bwd.ports.platform_a import PlatformAActivateReceipt, PlatformAActiveState

PlatformAMode = Literal[
    "normal",
    "explicit_terminal_failure",
    "timeout_but_activated",
    "timeout_and_old_not_in_flight",
    "timeout_and_in_flight_old",
    "timeout_and_digest_mismatch",
    "timeout_and_query_fails",
    "timeout_and_third_version",
]


class PlatformAMock:
    def __init__(self, initial_package: Path, mode: PlatformAMode = "normal") -> None:
        self.mode = mode
        self._initial = initial_package
        self._lock = RLock()
        self._active: dict[str, PlatformAActiveState] = {}
        self._versions: dict[tuple[str, str], str] = {}
        self._uploads: dict[str, tuple[PlatformAActivateReceipt, PlatformAMode]] = {}
        self._unreachable: set[str] = set()

    def get_active_version(self, skill_name: str) -> PlatformAActiveState:
        with self._lock:
            if skill_name in self._unreachable and self.mode == "timeout_and_query_fails":
                raise PlatformATimeoutError("Cannot query Platform A")
            self._unreachable.discard(skill_name)
            if skill_name not in self._active:
                digest = bundle_digest(self._initial)
                self._versions[skill_name, "demo-1"] = digest
                self._active[skill_name] = PlatformAActiveState(
                    active_version="demo-1",
                    active_enterprise_bundle_sha256=digest,
                )
            return self._active[skill_name]

    def upload_and_activate(
        self,
        skill_name: str,
        version: str,
        bundle_archive_path: Path,
        expected_enterprise_bundle_sha256: str,
        idempotency_key: str,
    ) -> PlatformAActivateReceipt:
        with self._lock:
            if not idempotency_key:
                raise ValueError("Missing upload idempotency key")
            if idempotency_key in self._uploads:
                receipt, mode = self._uploads[idempotency_key]
                if (skill_name, version, expected_enterprise_bundle_sha256) != (
                    receipt.skill_name,
                    receipt.active_version,
                    receipt.active_enterprise_bundle_sha256,
                ):
                    raise ConflictError("Upload key already bound")
                return self._response(receipt, mode)
            try:
                digest = bundle_digest(bundle_archive_path)
            except (ValueError, OSError, tarfile.TarError, zipfile.BadZipFile) as error:
                raise PlatformATerminalError("Invalid bundle") from error
            if digest != expected_enterprise_bundle_sha256:
                raise PlatformATerminalError("Bundle digest mismatch")
            old = self.get_active_version(skill_name)
            if self._versions.get((skill_name, version), digest) != digest:
                raise ConflictError("Version already bound to another bundle")
            return self._switch(skill_name, old, version, digest, idempotency_key)

    def rollback_to_version(
        self,
        skill_name: str,
        target_version: str,
        expected_current_version: str,
    ) -> PlatformAActivateReceipt:
        with self._lock:
            old = self.get_active_version(skill_name)
            if old.active_version != expected_current_version:
                raise ConflictError("Active version changed")
            if (skill_name, target_version) not in self._versions:
                raise NotFoundError("Unknown rollback target")
            return self._switch(
                skill_name, old, target_version, self._versions[skill_name, target_version]
            )

    def _switch(
        self,
        name: str,
        old: PlatformAActiveState,
        version: str,
        digest: str,
        key: str | None = None,
    ) -> PlatformAActivateReceipt:
        mode = self.mode
        if mode not in get_args(PlatformAMode):
            raise ValueError("Invalid Platform A fault mode")
        target = PlatformAActiveState(
            active_version=version, active_enterprise_bundle_sha256=digest
        )
        receipt = PlatformAActivateReceipt(
            **target.model_dump(), skill_name=name, previous_version=old.active_version
        )
        if key:
            self._uploads[key] = receipt, mode
        if mode in ("normal", "timeout_but_activated"):
            self._active[name] = target
            self._versions[name, version] = digest
        elif mode == "timeout_and_old_not_in_flight":
            self._active[name] = old.model_copy(update={"in_flight": False})
        elif mode == "timeout_and_in_flight_old":
            self._active[name] = old.model_copy(update={"in_flight": True})
        elif mode == "timeout_and_digest_mismatch":
            wrong = ("0" if digest[0] != "0" else "1") + digest[1:]
            self._active[name] = target.model_copy(
                update={"active_enterprise_bundle_sha256": wrong}
            )
        elif mode == "timeout_and_third_version":
            third = f"{old.active_version}-{version}-other"
            self._active[name] = old.model_copy(update={"active_version": third})
        elif mode == "timeout_and_query_fails":
            self._unreachable.add(name)
        return self._response(receipt, mode)

    @staticmethod
    def _response(
        receipt: PlatformAActivateReceipt, mode: PlatformAMode
    ) -> PlatformAActivateReceipt:
        if mode == "explicit_terminal_failure":
            raise PlatformATerminalError("Switch rejected")
        if mode != "normal":
            raise PlatformATimeoutError("Switch timed out")
        return receipt
