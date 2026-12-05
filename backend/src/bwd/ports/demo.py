"""Local fixture provisioning only."""

from typing import Protocol


class DemoArtifactWriter(Protocol):
    def store(self, key: str, data: bytes, *, reset: bool) -> str: ...
