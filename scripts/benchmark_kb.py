"""Measure case retrieval against independent expected refs on the seeded snapshot."""

import json
from math import ceil
from time import perf_counter
from typing import Literal

from bwd.apps.bootstrap import build_kb, build_retrieval
from bwd.domains.kb.facade import HumanSearch
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import KbDocType
from bwd.kernel.settings import ROOT, Settings


def main() -> None:
    settings = Settings()
    service = build_retrieval(settings, build_kb(settings))
    queries = json.loads((ROOT / "fixtures/kb_retrieval/queries.json").read_text())
    print(f"Fixture queries={len(queries)} mode={settings.kb_model_mode} K=3")
    print("Recall@3 = expected case in top 3. False association = other cases / returned cases.")
    print("Expanded metrics also count related cases reached through permitted graph edges.")
    snapshot = settings.snapshot_id
    modes: list[tuple[str, Literal[1, 2], bool]] = [
        ("base", 1, False),
        ("rerank+1hop", 1, True),
        ("rerank+2hop", 2, True),
    ]
    for name, hops, enhanced in modes:
        latencies = []
        top1_wrong = 0
        hits = expanded_hits = wrong = count = expanded_wrong = expanded_count = 0
        for product, project, query, expected in queries:
            who = TrustedCallerIdentity(
                user_id="benchmark",
                allowed_products=frozenset({product}),
                allowed_projects=frozenset({project}),
            )
            request = HumanSearch(
                product=product,
                project=project,
                snapshot_id=snapshot,
                query=query,
                hops=hops,
                limit=3,
                node_type=KbDocType.CASE,
            )
            started = perf_counter()
            result = service.human_search(who, request, enhanced=enhanced)
            latencies.append((perf_counter() - started) * 1000)
            snapshot = result.snapshot_id
            target = "bwd-kb-" + expected
            ranked = {c.node_ref for c in result.items}
            expanded = ranked | {r for r in result.expanded_node_refs if ":CASE-" in r}
            top1_wrong += int(bool(result.items) and result.items[0].node_ref != target)
            hits += int(target in ranked)
            expanded_hits += int(target in expanded)
            wrong += len(ranked - {target})
            count += len(ranked)
            expanded_wrong += len(expanded - {target})
            expanded_count += len(expanded)
            print(
                f"{name} {product}/{project} {query} | target={target} | "
                f"ranked={','.join(c.node_ref for c in result.items)}"
            )
        p95 = sorted(latencies)[ceil(len(latencies) * 0.95) - 1]
        print(
            f"{name} snapshot={snapshot} recall@3={hits}/{len(queries)} "
            f"wrong_top1={top1_wrong}/{len(queries)} false_association={wrong}/{count} "
            f"expanded_recall={expanded_hits}/{len(queries)} "
            f"expanded_false_association={expanded_wrong}/{expanded_count} P95_ms={p95:.1f}"
        )


if __name__ == "__main__":
    main()
