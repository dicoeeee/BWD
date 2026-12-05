import pytest

from bwd.kernel.errors import NotFoundError


def test_binary_roundtrip_and_missing(storage):
    uri = storage.put_bytes("runs/证据.bin", b"\x00\xff")
    assert storage.exists(uri) and storage.get_bytes(uri) == b"\x00\xff"
    assert not storage.exists(uri + ".missing")
    with pytest.raises(NotFoundError):
        storage.get_bytes(uri + ".missing")


def test_reject_other_bucket_or_unsafe_key(storage):
    with pytest.raises(ValueError):
        storage.get_bytes("s3://other-bucket/key")
    with pytest.raises(ValueError):
        storage.put_bytes("../bad", b"")
