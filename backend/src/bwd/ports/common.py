"""Immutable facts shared across external systems. Collections serialize as JSON."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer

from bwd.kernel.dtos import RepoFileRef


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        if any(not isinstance(k, str) for k in value):
            raise ValueError("JSON object keys must be strings")
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    if value is None or isinstance(value, (bool, str, int, float)):
        return value
    raise ValueError("Expected a JSON value")


def _dump(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _dump(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_dump(v) for v in value]
    return value


JsonObject = Annotated[Mapping[str, Any], AfterValidator(_freeze), PlainSerializer(_dump)]
StringMap = Annotated[Mapping[str, str], AfterValidator(_freeze), PlainSerializer(_dump)]
Identifier = Annotated[str, Field(min_length=1, pattern=r"\S")]


class ReproEnvMeta(Record):
    container_image_ref: Identifier
    repro_build_cmd: Identifier
    expected_failure_fingerprint: Identifier
    preexisting_dirty_files: tuple[RepoFileRef | str, ...]


class TokenUsage(Record):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
