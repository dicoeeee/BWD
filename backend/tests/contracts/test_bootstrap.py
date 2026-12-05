from dataclasses import fields
from inspect import signature
from typing import get_type_hints

import pytest

from bwd.apps.bootstrap import Ports, build_ports
from bwd.kernel.settings import Settings

BINDINGS = {
    "ba": ("BaPlatformMock", "EnterpriseBa"),
    "code_host": ("CodeHostMrMock", "EnterpriseCodeHost"),
    "platform_a": ("PlatformAMock", "EnterprisePlatformA"),
    "eval_service": ("EvalServiceMock", "EnterpriseEvalService"),
    "corp_wiki": ("CorpWikiMock", "EnterpriseCorpWiki"),
    "agent_runtime": ("AgentStub", "EnterpriseAgentAdapter"),
    "skill_harness": ("MiniFixtureHarness", "RealRepoHarness"),
    "storage": ("MinioStorage", "S3Storage"),
    "kb_git": ("LocalBareGit", "EnterpriseGit"),
    "auth": ("MockHeaderAuth", "EnterpriseSso"),
}


@pytest.mark.parametrize("global_mode", ["mock", "enterprise"])
def test_global_binding_table(global_mode, monkeypatch):
    monkeypatch.setenv("BWD_ADAPTER_MODE", global_mode)
    for name in BINDINGS:
        monkeypatch.setenv(f"BWD_{name.upper()}_ADAPTER", "")
    ports = build_ports(Settings())
    assert {f.name for f in fields(ports)} == set(BINDINGS)
    for name, types in BINDINGS.items():
        instance = getattr(ports, name)
        assert type(instance).__name__ == types[int(global_mode == "enterprise")]
        protocol = get_type_hints(Ports)[name]
        for method in vars(protocol):
            if not method.startswith("_"):
                actual = getattr(type(instance), method)
                assert signature(actual) == signature(getattr(protocol, method))


@pytest.mark.parametrize("name", BINDINGS)
def test_individual_override(name, monkeypatch):
    for global_mode, local_mode in [("enterprise", "mock"), ("mock", "enterprise")]:
        default = Settings(adapter_mode=local_mode, **{f"{name}_adapter": None}).adapter_modes[name]
        monkeypatch.setenv(f"BWD_{name.upper()}_ADAPTER", default)
        ports = build_ports(Settings(adapter_mode=global_mode))
        assert (
            type(getattr(ports, name)).__name__ == BINDINGS[name][int(local_mode == "enterprise")]
        )


def test_reserved_bindings_and_explicit_failure():
    ports = build_ports(
        Settings(
            adapter_mode="enterprise",
            eval_service_adapter="internal",
            agent_runtime_adapter="icode",
        )
    )
    assert type(ports.eval_service).__name__ == "InternalEvalService"
    assert type(ports.agent_runtime).__name__ == "IcodeAdapter"
    with pytest.raises(NotImplementedError):
        ports.eval_service.get_sample_heatmap()
    with pytest.raises(NotImplementedError):
        ports.ba.list_updated_tasks()
