"""Strict CLI framing and offline JSON Schema validation."""

import json
import math
from typing import Any

from jsonschema import validators  # type: ignore[import-untyped]
from referencing import Registry


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def _object(data: str) -> dict[str, Any]:
    result = json.loads(
        data, object_pairs_hook=_unique, parse_float=_number, parse_constant=_number
    )
    if not isinstance(result, dict):
        raise ValueError("Expected one JSON object")
    return result


def parse_output(stdout: str) -> dict[str, Any]:
    envelope = _object(stdout)
    if "session_id" in envelope:
        if (
            set(envelope) != {"session_id", "duration", "result"}
            or not isinstance(envelope["session_id"], str)
            or type(envelope["duration"]) not in (int, float)
            or not isinstance(envelope["result"], str)
        ):
            raise ValueError("Invalid icode JSON envelope")
        return _object(envelope["result"])
    return envelope


def validate(result: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    validator = validators.validator_for(schema)
    validator.check_schema(schema)
    # No network retrieval for external schema references.
    if not validator(schema, registry=Registry()).is_valid(result):
        raise ValueError("Agent result failed JSON Schema validation")
    return result
