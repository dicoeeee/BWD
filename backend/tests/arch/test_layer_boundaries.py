from itertools import pairwise

import grimp
import pytest

DOMAINS = ("collector", "kb", "evaluation", "workbench", "release")
DOMAIN_TIERS = (("release", "workbench"), ("evaluation",), ("kb", "collector"))
DOMAIN_FORBIDDEN = ("minio", "boto3", "botocore", "celery", "kombu", "redis")
CLI_FORBIDDEN = (
    "bwd.apps.bootstrap",
    "bwd.apps.api",
    "bwd.apps.worker",
    "bwd.domains",
    "bwd.adapters",
    "sqlalchemy",
    "alembic",
    "psycopg",
    "onnx",
    "onnxruntime",
    "torch",
    "transformers",
    "sentence_transformers",
    *DOMAIN_FORBIDDEN,
    "fastapi",
    "uvicorn",
)


@pytest.fixture(scope="module")
def graph() -> grimp.ImportGraph:
    return grimp.build_graph("bwd", include_external_packages=True, cache_dir=None)


def forbid_chain(graph: grimp.ImportGraph, source: str, target: str) -> None:
    if target in graph.modules:
        chain = graph.find_shortest_chain(source, target, as_packages=True)
        assert not chain, " -> ".join(chain or ())


def in_package(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def test_top_down_layers(graph: grimp.ImportGraph) -> None:
    layers = ("bwd.apps", "bwd.domains", "bwd.ports", "bwd.kernel")
    for index, upper in enumerate(layers):
        for lower in layers[index + 1 :]:
            forbid_chain(graph, lower, upper)
    forbid_chain(graph, "bwd.kernel", "bwd.adapters")


def test_ports_and_adapters_isolated(graph: grimp.ImportGraph) -> None:
    for target in ("bwd.domains", "bwd.apps"):
        forbid_chain(graph, "bwd.adapters", target)
    for source in ("bwd.ports", "bwd.domains"):
        forbid_chain(graph, source, "bwd.adapters")


def test_only_bootstrap_imports_adapters(graph: grimp.ImportGraph) -> None:
    for target in sorted(graph.modules):
        if in_package(target, "bwd.adapters"):
            for source in graph.find_modules_that_directly_import(target):
                assert source == "bwd.apps.bootstrap" or in_package(source, "bwd.adapters"), (
                    f"{source} -> {target}"
                )


def test_domains_use_ports_for_external_infrastructure(graph: grimp.ImportGraph) -> None:
    for target in DOMAIN_FORBIDDEN:
        forbid_chain(graph, "bwd.domains", target)


def test_domains_expose_only_their_facade(graph: grimp.ImportGraph) -> None:
    for name in DOMAINS:
        domain = f"bwd.domains.{name}"
        for target in {domain, *graph.find_descendants(domain)} - {domain + ".facade"}:
            for source in graph.find_modules_that_directly_import(target):
                assert in_package(source, domain), f"{source} -> {target}"


def test_domain_order_and_independent_peers(graph: grimp.ImportGraph) -> None:
    for index, tier in enumerate(DOMAIN_TIERS):
        for name in tier:
            for upper in (domain for group in DOMAIN_TIERS[:index] for domain in group):
                forbid_chain(graph, f"bwd.domains.{name}", f"bwd.domains.{upper}")
        for left, right in pairwise(tier):
            forbid_chain(graph, f"bwd.domains.{left}", f"bwd.domains.{right}")
            forbid_chain(graph, f"bwd.domains.{right}", f"bwd.domains.{left}")


def test_cli_is_lightweight_even_through_helpers(graph: grimp.ImportGraph) -> None:
    for target in CLI_FORBIDDEN:
        forbid_chain(graph, "bwd.apps.cli", target)
