from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from minio import Minio
from minio.deleteobjects import DeleteError, DeleteObject, DeleteResult

from bwd.kernel.settings import Settings

BUCKET = "bwd-test-cleanup"


@pytest.mark.parametrize("size", [0, 1003], ids=["empty", "two-batches"])
def test_recursive_delete_uses_sdk_batching(monkeypatch, size):
    from runtime_resources import empty_and_remove_bucket

    client = Minio("127.0.0.1:9000", secure=False)
    keys = [f"nested/{i}" for i in range(size)]
    listing = Mock(return_value=(SimpleNamespace(object_name=key) for key in keys))
    delete = Mock(return_value=DeleteResult([], []))
    remove = Mock()
    monkeypatch.setattr(client, "list_objects", listing)
    monkeypatch.setattr(client, "_delete_objects", delete)
    monkeypatch.setattr(client, "remove_bucket", remove)
    empty_and_remove_bucket(client, BUCKET)
    listing.assert_called_once_with(BUCKET, recursive=True)
    batches = [call.args[1] for call in delete.call_args_list]
    assert [len(batch) for batch in batches] == ([1000, 3] if size else [])
    assert [obj for batch in batches for obj in batch] == [DeleteObject(key) for key in keys]
    remove.assert_called_once_with(BUCKET)


def test_partial_delete_consumes_every_error_before_reporting():
    from runtime_resources import empty_and_remove_bucket

    client = Mock()
    client.list_objects.return_value = []
    client.remove_objects.return_value = iter(
        [
            DeleteError("AccessDenied", None, "nested/a", None),
            DeleteError("InternalError", None, "nested/b", None),
        ]
    )
    with pytest.raises(RuntimeError) as caught:
        empty_and_remove_bucket(client, BUCKET)
    assert all(
        s in str(caught.value)
        for s in (BUCKET, "nested/a", "AccessDenied", "nested/b", "InternalError")
    )
    client.remove_bucket.assert_not_called()


@pytest.mark.parametrize("failure", ["listing", "request"])
def test_direct_delete_exception_keeps_its_identity(failure):
    from runtime_resources import empty_and_remove_bucket

    error = OSError(failure)
    client = Mock()

    def objects(*args, **kwargs):
        yield SimpleNamespace(object_name="nested/first")
        if failure == "listing":
            raise error

    def delete(bucket, entries):
        list(entries)
        raise error

    client.list_objects.side_effect = objects
    client.remove_objects.side_effect = delete
    with pytest.raises(OSError) as caught:
        empty_and_remove_bucket(client, BUCKET)
    assert caught.value is error
    client.remove_bucket.assert_not_called()


def test_non_loopback_bucket_refused_before_creation():
    from runtime_resources import local_bucket

    client = Mock()
    settings = Settings(storage_endpoint="https://outside.invalid", storage_bucket=BUCKET)
    with pytest.raises(ValueError, match="loopback"), local_bucket(client, settings):
        pytest.fail("Non-loopback bucket was created")
    client.make_bucket.assert_not_called()


def test_interrupt_after_make_bucket_registers_and_removes(monkeypatch, run_resources):
    from uuid import uuid4

    from runtime_resources import local_bucket

    from bwd.adapters.mock.storage import MinioStorage

    bucket = f"bwd-test-{uuid4().hex}"
    settings = Settings(storage_bucket=bucket)
    client = MinioStorage(settings).client
    real_make = client.make_bucket

    def make_then_interrupt(name, *args, **kwargs):
        real_make(name, *args, **kwargs)
        raise KeyboardInterrupt

    monkeypatch.setattr(client, "make_bucket", make_then_interrupt)
    with pytest.raises(KeyboardInterrupt), local_bucket(client, settings):
        pytest.fail("Interrupted bucket creation should not yield")
    assert bucket in run_resources.buckets
    assert not client.bucket_exists(bucket)
