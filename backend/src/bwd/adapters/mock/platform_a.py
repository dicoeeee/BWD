import fcntl
import json
import os
import tarfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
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
    def __init__(
        self,
        initial_package: Path,
        mode: PlatformAMode = "normal",
        *,
        state_file: Path | None = None,
    ) -> None:
        self._mode = mode
        self._path = state_file
        self._initial = initial_package
        self._lock = RLock()
        self._active: dict[str, PlatformAActiveState] = {}
        self._versions: dict[tuple[str, str], str] = {}
        self._uploads: dict[str, tuple[PlatformAActivateReceipt, PlatformAMode]] = {}
        self._unreachable: set[str] = set()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        # Lock an inode independent of the JSON file. Atomic replacement makes a
        # process death leave either the old state or the full new receipt.
        with self._lock:
            path = self._path
            if path is None:
                yield
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.with_suffix(path.suffix + ".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if path.exists():
                    data = json.loads(path.read_bytes())
                    self._mode = data["mode"]
                    self._active = {
                        k: PlatformAActiveState.model_validate(v) for k, v in data["active"].items()
                    }
                    self._uploads = {
                        k: (PlatformAActivateReceipt.model_validate(v), mode)
                        for k, (v, mode) in data["uploads"].items()
                    }
                    self._versions = {(name, ver): digest for name, ver, digest in data["versions"]}
                    self._unreachable = set(data["unreachable"])
                before = self._dump()
                try:
                    yield
                finally:
                    # Timeouts are deliberate, durable outcomes too.
                    after = self._dump()
                    if after != before:
                        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                            tmp.write(after)
                            tmp.flush()
                            os.fsync(tmp.fileno())
                        os.replace(tmp.name, path)

    def _dump(self) -> bytes:
        return json.dumps(
            dict(
                mode=self._mode,
                active={k: v.model_dump() for k, v in self._active.items()},
                uploads={k: (v.model_dump(), m) for k, (v, m) in self._uploads.items()},
                versions=[(*key, val) for key, val in self._versions.items()],
                unreachable=sorted(self._unreachable),
            ),
            sort_keys=True,
        ).encode()

    def read_mode(self) -> PlatformAMode:
        with self._transaction():
            return self._mode

    def set_mode(self, value: PlatformAMode) -> None:
        if value not in get_args(PlatformAMode):
            raise ValueError("Unknown Platform A mode")
        with self._transaction():
            self._mode = value

    mode = property(read_mode, set_mode)

    def seed(self, states: dict[str, PlatformAActiveState], reset: bool) -> None:
        with self._transaction():
            if reset:
                self._mode = "normal"
                self._uploads = {
                    k: v for k, v in self._uploads.items() if v[0].skill_name not in states
                }
                self._versions = {k: v for k, v in self._versions.items() if k[0] not in states}
                self._unreachable.difference_update(states)
            for name, state in states.items():
                if reset or name not in self._active:
                    self._active[name] = state
                    self._versions[name, state.active_version] = (
                        state.active_enterprise_bundle_sha256
                    )

    def get_active_version(self, skill_name: str) -> PlatformAActiveState:
        with self._transaction():
            return self._current(skill_name)

    def _current(self, skill_name: str) -> PlatformAActiveState:
        if skill_name in self._unreachable and self._mode == "timeout_and_query_fails":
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
        with self._transaction():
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
            old = self._current(skill_name)
            if self._versions.get((skill_name, version), digest) != digest:
                raise ConflictError("Version already bound to another bundle")
            return self._switch(skill_name, old, version, digest, idempotency_key)

    def rollback_to_version(
        self,
        skill_name: str,
        target_version: str,
        expected_current_version: str,
    ) -> PlatformAActivateReceipt:
        with self._transaction():
            old = self._current(skill_name)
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
        mode = self._mode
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
