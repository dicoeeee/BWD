"""Record live loopback HTTP responses and isolated make seed / demo-reset runs."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from sqlalchemy import text

from bwd.apps.bootstrap import build_storage
from bwd.kernel.settings import ROOT, Settings

sys.path.insert(0, str(ROOT / "backend/tests"))
from eval_fixtures import sample
from runtime_resources import disposable_database, local_bucket, upgrade
from s8_fixtures import CAT, EVAL, PROFILE, WB, patch, profile_change

OUT = Path(__file__).resolve().parent


def save(name, document):
    # Keep complete JSON bodies, including server-issued request IDs.
    parts = [json.dumps(k) + ": " + json.dumps(v, ensure_ascii=False) for k, v in document.items()]
    (OUT / name).write_text("{\n  " + ",\n  ".join(parts) + "\n}\n")


def make(target, env):
    print("make " + target, flush=True)
    subprocess.run(["make", target], cwd=ROOT, env=env, check=True)


@contextmanager
def api(env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "bwd.apps.api.main:app", "--fd", str(sock.fileno())],
            pass_fds=[sock.fileno()],
            env=env,
            cwd=ROOT / "backend",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            with httpx.Client(
                base_url=endpoint, headers={"x-bwd-user": "reviewer"}, trust_env=False, timeout=60
            ) as client:
                for _ in range(200):
                    if process.poll() is not None:
                        raise RuntimeError("Loopback API exited during startup")
                    try:
                        if client.get("/healthz", timeout=0.2).is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Loopback API did not become ready")
                yield client
        finally:
            process.terminate()
            process.wait(timeout=15)


def request(client, method, path, payload=None, *, status=200):
    response = client.request(method, path, json=payload)
    assert response.status_code == status, (method, path, response.status_code, response.text)
    return {
        "request": {
            "method": method,
            "path": response.request.url.raw_path.decode(),
            "body": json.loads(response.request.content) if response.request.content else None,
        },
        "response": {
            "status": response.status_code,
            "request_id": response.headers["x-request-id"],
            "body": response.json(),
        },
    }


def demo(env, engine):
    make("seed", env)
    with api(env) as http:

        def state():
            result = request(http, "GET", WB + "/proposals?week_key=2026-W48")
            rows = {p["proposal_id"]: p for p in result["response"]["body"]}
            return result, rows

        before, rows = state()
        receipts = request(http, "GET", WB + "/s8b/receipts")
        (r,) = receipts["response"]["body"]
        proof_id = r["receipt_id"]
        with engine.connect() as conn:
            summary = (
                conn.execute(
                    text(
                        "SELECT verified_baseline_json, check_summary_json FROM s8_check_receipts WHERE receipt_id=:id"
                    ),
                    {"id": proof_id},
                )
                .mappings()
                .one()
            )
        save("s8b-receipt.json", receipts | {"persisted_receipt": dict(summary)})
        make("seed", env)
        after, replay = state()
        assert (
            rows == replay
            and receipts["response"]["body"]
            == request(http, "GET", WB + "/s8b/receipts")["response"]["body"]
        )
        p = replay["demo-11-guide"]
        mutation = request(
            http,
            "POST",
            WB + "/proposals/" + p["proposal_id"] + "/review",
            {
                "action": "reject",
                "expected_diff_sha256": p["diff_sha256"],
                "expected_s8a_receipt_id": p["s8a_receipt_id"],
            },
        )
        assert mutation["response"]["body"]["status"] == "rejected"
        make("demo-reset", env)
        restored, actual = state()
        fields = (
            "status",
            "diff_sha256",
            "risk_level",
            "affected_eval_sample_ids",
            "policy_migrations",
        )
        assert {k: [v[f] for f in fields] for k, v in rows.items()} == {
            k: [v[f] for f in fields] for k, v in actual.items()
        }
        rr = request(http, "GET", WB + "/s8b/receipts")
        assert r == rr["response"]["body"][0]
        weekly = request(http, "GET", WB + "/overview/weekly?week_key=2026-W48")
        gate = request(http, "GET", EVAL + "/batches/demo-gate-09")
        assert gate["response"]["body"]["s8b_receipt_id"] == proof_id
        spec = actual["demo-11-spec"]
        confirmation = request(
            http,
            "POST",
            WB + "/proposals/demo-11-spec/review",
            {
                "action": "approve",
                "expected_diff_sha256": spec["diff_sha256"],
                "expected_s8a_receipt_id": spec["s8a_receipt_id"],
                "confirmed_clause_ids": [i["behavior_id"] for i in spec["spec_review_items"]],
            },
        )
        assert confirmation["response"]["body"]["status"] == "approved"
        save(
            "spec-review.json",
            {
                "pending_queue": restored,
                "selected_proposal_id": spec["proposal_id"],
                "confirmation": confirmation,
            },
        )
        save(
            "seed-report.json",
            {
                "weekly": weekly,
                "first_seed": before,
                "repeat_seed": after,
                "review_before_reset": mutation,
                "reset": restored,
                "gate": gate,
            },
        )
        print(
            "Repeated seed preserved all four proposals and their receipts. Reset restored the rejected demo proposal and retained the immutable candidate.",
            flush=True,
        )


def paired(env, engine):
    with api(env) as http:
        key = "acceptance-11-policy"
        for disp, route in [("must_handoff_or_ban", "policy_ban"), ("must_fix", "standard_flow")]:
            body = sample(
                key,
                is_must_pass=False,
                status="active",
                eval_category_code="build/toolchain",
                expected_disposition=disp,
                expected_route=route,
            ).model_dump(mode="json")
            request(http, "POST", EVAL + "/samples", body)
        ds = request(http, "POST", EVAL + "/datasets/freeze", {"dataset_version": "acceptance-11"})
        profile = (ROOT / "fixtures/enterprise_configs" / PROFILE).read_text()
        create = request(
            http,
            "POST",
            WB + "/proposals",
            {
                "target_repo": "enterprise-configs",
                "target_files": [PROFILE],
                "base_version": "main",
                "revision_reason": "确认工具链处置变更与旧新评测版本",
                "recommended_eval_tags": [{"filters": {"language": "rust"}}],
                "git_diff_text": patch(PROFILE, profile, profile_change(profile)),
                "week_key": "2026-W48",
            },
        )
        p = create["response"]["body"]
        reviewed = request(
            http,
            "POST",
            WB + "/proposals/" + p["proposal_id"] + "/review",
            {
                "action": "approve",
                "expected_diff_sha256": p["diff_sha256"],
                "expected_s8a_receipt_id": p["s8a_receipt_id"],
                "confirmed_migration_ids": [key],
            },
        )
        verified = request(http, "POST", WB + "/s8b/verify", {"proposal_ids": [p["proposal_id"]]})
        receipt = verified["response"]["body"]
        ref = {k: receipt[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
        data = dict(
            batch_run_id="acceptance-11-rejected",
            dataset_version="acceptance-11",
            dataset_manifest_sha256=ds["response"]["body"]["manifest_sha256"],
            optimization_goal="efficiency",
            gate_rule_version="v1",
            baseline_skill_ref=ref
            | {"skill_download_config": {"candidate_tag": receipt["candidate_tag"]}},
            candidate_skill_ref=ref,
            rules=[{"filters": {"language": "rust"}}],
            s8b_receipt_id=p["s8a_receipt_id"],
        )

        def counts():
            with engine.connect() as conn:
                return {
                    name: conn.execute(
                        text("SELECT count(*) FROM " + table + " WHERE batch_run_id=:id"),
                        {"id": data["batch_run_id"]},
                    ).scalar_one()
                    for name, table in [
                        ("trials", "legacy_eval.eval_runs"),
                        ("manifests", "public.eval_batch_manifests"),
                    ]
                }

        prior = counts()
        rejected = request(http, "POST", EVAL + "/batches", data, status=409)
        after = counts()
        assert prior == after == {"trials": 0, "manifests": 0}
        save("batch-409-zero-trials.json", rejected | {"before": prior, "after": after})
        ok = request(
            http,
            "POST",
            EVAL + "/batches",
            data | {"s8b_receipt_id": receipt["receipt_id"], "batch_run_id": "acceptance-11-pair"},
        )
        manifest = ok["response"]["body"]
        assert manifest["paired_runs"] == 1 and manifest["total_executions"] == 2
        assert not any(
            r["code"] == "S8B_EVIDENCE" for r in manifest["gate_report_json"]["gate_reasons"]
        )
        save(
            "policy-migrations.json",
            {"create": create, "review": reviewed, "verify": verified, "batch": ok},
        )
        cases = (ROOT / "fixtures/mini_skill_repo" / CAT).read_text()
        bad = request(
            http,
            "POST",
            WB + "/proposals",
            {
                "target_repo": "mini_skill_repo",
                "target_files": [CAT],
                "base_version": "refs/bwd/seed",
                "revision_reason": "核对重复用例拦截",
                "git_diff_text": patch(CAT, cases, json.dumps(json.loads(cases) * 2) + "\n"),
            },
        )
        assert bad["response"]["body"]["status"] == "s8a_blocked"
        save("duplicate-case.json", bad)
        print(
            "Real S8b gate accepted one old/new pair. An S8a ID returned 409 with zero manifest rows and zero trials.",
            flush=True,
        )


def live():
    from bwd.kernel.db import create_db_engine

    db = create_db_engine(Settings())
    try:
        with db.connect() as conn:
            batch_id = conn.execute(
                text("""
                SELECT m.batch_run_id FROM eval_batch_manifests m JOIN s8_check_receipts r
                ON r.receipt_id=m.s8b_receipt_id
                WHERE r.stage='s8b' AND r.blocking_error IS NULL AND m.batch_run_id LIKE 'demo-gate-%'
                AND r.check_summary_json -> 'proposal_ids' = '["demo-11-candidate"]'::jsonb
                ORDER BY m.created_at DESC LIMIT 1""")
            ).scalar_one()
        with api(os.environ.copy()) as http:
            listed = request(http, "GET", WB + "/s8b/receipts")
            detail = request(http, "GET", EVAL + "/batches/" + batch_id)
            body = detail["response"]["body"]
            assert body["s8b_receipt_id"] in {r["receipt_id"] for r in listed["response"]["body"]}
            save("live-seed.json", {"candidates": listed, "batch": detail})
    finally:
        db.dispose()


def main():
    if "--live" in sys.argv:
        live()
        return
    settings = Settings(storage_bucket="bwd-11-" + uuid4().hex)
    storage = build_storage(settings)
    with TemporaryDirectory(prefix="bwd-11-") as tmp, local_bucket(storage.client, settings):
        env = os.environ | {
            "BWD_DEMO_GIT_DIR": str(Path(tmp) / "repos"),
            "BWD_STORAGE_BUCKET": settings.storage_bucket,
        }
        for capture in (demo, paired):
            with disposable_database() as engine:
                upgrade(engine)
                capture(
                    env | {"BWD_DATABASE_URL": engine.url.render_as_string(hide_password=False)},
                    engine,
                )


if __name__ == "__main__":
    main()
