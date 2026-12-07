"""Offline BGE inference. The pinned manifest covers both graph and tokenizer bytes."""

import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from .documents import AdmissionError

STUB_VERSION = "v1-stub512"
ENCODER = "BAAI/bge-small-zh-v1.5"
CROSS_ENCODER = "BAAI/bge-reranker-base"


def stub_vector(text: str) -> list[float]:
    raw = hashlib.shake_256(text.encode()).digest(512)
    values = [byte - 127.5 for byte in raw]
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


def verified(path: Path, digest: str | None) -> bytes:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Offline model checksum mismatch: {path.name}")
    return data


class OfflineSession:
    def __init__(self, directory: Path, model: str, pin: str | None) -> None:
        import onnxruntime as ort  # type: ignore[import-untyped]
        from tokenizers import Tokenizer

        root = directory / model
        manifest = json.loads(verified(root / "manifest.json", pin))
        if manifest["model_id"] != model:
            raise ValueError("Unexpected offline model identifier")
        self.tokenizer = Tokenizer.from_str(
            verified(root / "tokenizer.json", manifest["tokenizer_sha256"]).decode()
        )
        self.tokenizer.enable_truncation(max_length=512)
        pad = self.tokenizer.token_to_id("<pad>" if model == CROSS_ENCODER else "[PAD]")
        if pad is None:
            raise ValueError("Missing model padding token")
        self.tokenizer.enable_padding(pad_id=pad)
        ort.disable_telemetry_events()
        self.session = ort.InferenceSession(
            verified(root / "model.onnx", manifest["onnx_sha256"]),
            providers=["CPUExecutionProvider"],
        )

    def run(self, texts: Sequence[str | tuple[str, str]]) -> NDArray[Any]:
        encodings = self.tokenizer.encode_batch(list(texts))
        fields = {
            "input_ids": "ids",
            "attention_mask": "attention_mask",
            "token_type_ids": "type_ids",
        }
        feed = {
            param.name: np.array(
                [getattr(e, fields[param.name]) for e in encodings], dtype=np.int64
            )
            for param in self.session.get_inputs()
        }
        return np.asarray(self.session.run(None, feed)[0])


@dataclass(frozen=True)
class Models:
    mode: str = "stub"
    directory: Path | None = None
    encoder_pin: str | None = None
    reranker_pin: str | None = None

    @property
    def indexer_version(self) -> str:
        if self.mode == "stub":
            return STUB_VERSION
        if self.mode != "local_onnx" or not self.encoder_pin:
            raise AdmissionError("Pinned local embedding model required")
        return f"v2-bge512-{self.encoder_pin}"

    def for_snapshot(self, version: str) -> "Models":
        if version == self.indexer_version:
            return self
        if version == STUB_VERSION:
            return Models()
        pin = version.removeprefix("v2-bge512-")
        if self.directory is None or not re.fullmatch(r"[0-9a-f]{64}", pin) or pin == version:
            raise AdmissionError("Snapshot embedding version is unavailable")
        return archived_encoder(self.directory, pin)

    def load(self, model: str, pin: str | None) -> OfflineSession:
        if self.directory is None or not pin:
            raise ValueError("Configure offline model directory and SHA256 pins")
        return OfflineSession(self.directory, model, pin)

    @cached_property
    def encoder(self) -> OfflineSession:
        return self.load(ENCODER, self.encoder_pin)

    @cached_property
    def cross_encoder(self) -> OfflineSession:
        return self.load(CROSS_ENCODER, self.reranker_pin)

    def embed(self, text: str, *, query: bool = False) -> list[float]:
        if self.mode == "stub":
            return stub_vector(text)
        if query:
            text = "为这个句子生成表示以用于检索相关文章：" + text
        output = self.encoder.run([text])
        cls = output[0, 0] if output.ndim == 3 else output[0]
        norm = float(np.linalg.norm(cls))
        if cls.shape != (512,) or not math.isfinite(norm) or norm <= 0:
            raise ValueError("Expected a finite, nonzero 512-dimensional CLS embedding")
        return [float(v) / norm for v in cls]


@lru_cache(maxsize=4)
def archived_encoder(directory: Path, pin: str) -> Models:
    return Models("local_onnx", directory / "archive" / pin, pin)
