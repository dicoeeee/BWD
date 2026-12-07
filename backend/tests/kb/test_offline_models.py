import hashlib
import json
import shutil
import socket

import numpy as np
import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from bwd.domains.kb._internal.embedding import CROSS_ENCODER, ENCODER, Models
from bwd.domains.kb._internal.reranker import scores
from bwd.kernel.settings import ROOT


def bundle(root, model, fixture):
    path = root / model
    path.mkdir(parents=True)
    tokenizer = Tokenizer(
        WordLevel({"[UNK]": 0, "[PAD]": 1, "<pad>": 2, "Java": 3, "编译": 4}, "[UNK]")
    )
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(path / "tokenizer.json"))
    shutil.copyfile(ROOT / "fixtures/kb_models" / fixture, path / "model.onnx")
    manifest = {
        "model_id": model,
        "onnx_sha256": hashlib.sha256((path / "model.onnx").read_bytes()).hexdigest(),
        "tokenizer_sha256": hashlib.sha256((path / "tokenizer.json").read_bytes()).hexdigest(),
    }
    data = json.dumps(manifest).encode()
    (path / "manifest.json").write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def test_offline_cpu_graphs_use_pins_512d_and_true_pairs(tmp_path, monkeypatch):
    def offline(*args):
        raise AssertionError("Network attempted by local inference")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    embed = bundle(tmp_path, ENCODER, "encoder.onnx")
    rank = bundle(tmp_path, CROSS_ENCODER, "reranker.onnx")
    models = Models("local_onnx", tmp_path, embed, rank)
    for mode in (Models(), models):
        vector = mode.embed("Java 编译", query=True)
        assert len(vector) == 512 and np.linalg.norm(vector) == pytest.approx(1)
        assert vector == mode.embed("Java 编译", query=True)
    assert models.indexer_version != Models().indexer_version
    assert scores(models, "Java", ["Java", "编译"]) == [6, 7]
    assert models.indexer_version == Models("local_onnx", tmp_path, embed, "0" * 64).indexer_version
    assert models.indexer_version != Models("local_onnx", tmp_path, "0" * 64, rank).indexer_version
    with pytest.raises(ValueError, match="checksum"):
        Models("local_onnx", tmp_path, "0" * 64, rank).embed("wrong pin")
    archive = tmp_path / "archive" / embed / ENCODER
    shutil.copytree(tmp_path / ENCODER, archive)
    newer = Models("local_onnx", tmp_path, "1" * 64, rank)
    assert newer.for_snapshot(models.indexer_version).embed("old snapshot") == models.embed(
        "old snapshot"
    )
    (tmp_path / ENCODER / "tokenizer.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        Models("local_onnx", tmp_path, embed, rank).embed("tampered")


def test_pinned_local_index_and_online_search_replay(tmp_path, repos, kb, engine, caller):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from bwd.apps import bootstrap
    from bwd.domains.kb.facade import HumanSearch, KnowledgeBase
    from bwd.kernel.models.kb import KbBlob
    from bwd.kernel.settings import Settings

    base = kb.build(repos.heads)
    encoder = bundle(tmp_path, ENCODER, "encoder.onnx")
    reranker = bundle(tmp_path, CROSS_ENCODER, "reranker.onnx")
    local = KnowledgeBase(
        engine,
        repos.host,
        kb.repo_ids,
        "local_onnx",
        model_dir=tmp_path,
        encoder_pin=encoder,
        reranker_pin=reranker,
    )
    candidate = local.build(repos.heads)
    assert candidate.snapshot_id != base.snapshot_id
    with Session(engine) as db:
        vectors = db.scalars(
            select(KbBlob.summary_embedding).where(
                KbBlob.indexer_version == local.models.indexer_version, KbBlob.node_type == "case"
            )
        ).all()
        assert vectors and all(
            len(v) == 512 and np.linalg.norm(v) == pytest.approx(1) for v in vectors
        )
    service = bootstrap.build_retrieval(Settings(), local)
    for snapshot in (candidate, base):
        result = service.human_search(
            caller, HumanSearch(query="Java", snapshot_id=snapshot.snapshot_id)
        )
        assert result.snapshot_id == snapshot.snapshot_id and result.items
