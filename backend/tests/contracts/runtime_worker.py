"""Explicit child entry point for runtime/test_concurrent_cleanup.py."""

import json
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep

from sqlalchemy import text


def test_hold_resources(demo_targets, storage, migration_template, run_resources, pytestconfig):
    root = Path(pytestconfig.getoption("basetemp")).parent
    db, client, demo_bucket = demo_targets
    client.put_object(demo_bucket, "nested/demo", BytesIO(b"a"), 1)
    uri = storage.put_bytes("nested/contract", b"b")
    names = {
        "databases": sorted(run_resources.databases),
        "buckets": sorted(run_resources.buckets),
    }
    assert set(names["databases"]) == {db.url.database, migration_template}
    assert set(names["buckets"]) == {demo_bucket, storage.bucket}
    ready = root / "ready.json"
    pending = root / "ready.tmp"
    pending.write_text(json.dumps(names))
    pending.replace(ready)
    deadline = monotonic() + 60
    while not (root / "finish").exists():
        assert monotonic() < deadline, "parent did not release the probe"
        sleep(0.05)
    with db.connect() as conn:
        assert conn.scalar(text("SELECT current_database()")) == db.url.database
    assert client.stat_object(demo_bucket, "nested/demo").size == 1
    assert storage.get_bytes(uri) == b"b"
