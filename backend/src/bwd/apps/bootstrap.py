from dataclasses import dataclass
from functools import partial

from sqlalchemy import Connection, Engine

from bwd.adapters.enterprise.auth import EnterpriseSso
from bwd.adapters.enterprise.ba import EnterpriseBa
from bwd.adapters.enterprise.code_host import EnterpriseCodeHost
from bwd.adapters.enterprise.corp_wiki import EnterpriseCorpWiki
from bwd.adapters.enterprise.enterprise_agent_adapter import EnterpriseAgentAdapter
from bwd.adapters.enterprise.eval_service import EnterpriseEvalService, InternalEvalService
from bwd.adapters.enterprise.kb_git import EnterpriseGit
from bwd.adapters.enterprise.platform_a import EnterprisePlatformA
from bwd.adapters.enterprise.s3 import S3Storage
from bwd.adapters.enterprise.skill_harness import RealRepoHarness
from bwd.adapters.local_agent.discussion_acp import IcodeDiscussion
from bwd.adapters.local_agent.discussion_journal import DiscussionJournal
from bwd.adapters.local_agent.icode_adapter import IcodeAdapter
from bwd.adapters.mock.agent_stub import AgentStub
from bwd.adapters.mock.auth import MockHeaderAuth
from bwd.adapters.mock.ba import BaPlatformMock
from bwd.adapters.mock.code_host import CodeHostMrMock
from bwd.adapters.mock.collector_history import load_history
from bwd.adapters.mock.corp_wiki import CorpWikiMock
from bwd.adapters.mock.discussion_agent import DemoDiscussionAgent
from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.adapters.mock.kb_git import LocalBareGit
from bwd.adapters.mock.platform_a import PlatformAMock
from bwd.adapters.mock.platform_a import PlatformAMode as PlatformAMode
from bwd.adapters.mock.skill_harness import MiniFixtureHarness
from bwd.adapters.mock.storage import MinioStorage
from bwd.adapters.readiness import InfrastructureProbes
from bwd.adapters.skill_harness import check_skill_paths
from bwd.apps import release_hooks
from bwd.domains.collector.facade import Collector
from bwd.domains.evaluation.facade import Evaluation
from bwd.domains.kb.facade import KnowledgeBase, Retrieval, WikiMigrations
from bwd.domains.release.facade import Releases, Services
from bwd.domains.workbench.facade import (
    DiscussionRunner,
    Discussions,
    Materials,
    Proposals,
    S8Runner,
    Workbench,
)
from bwd.kernel.db import create_db_engine
from bwd.kernel.settings import Settings
from bwd.ports.agent_runtime import AgentRuntimePort
from bwd.ports.auth import AuthIdentityPort
from bwd.ports.ba import BaPlatformPort
from bwd.ports.code_host import CodeHostMrPort
from bwd.ports.corp_wiki import CorpWikiPort
from bwd.ports.eval_service import EvalServicePort
from bwd.ports.kb_git import KbGitPort
from bwd.ports.platform_a import PlatformAActiveState, PlatformAPort
from bwd.ports.readiness import ReadinessProbes
from bwd.ports.skill_harness import SkillEvalHarnessPort, SkillPathCheck
from bwd.ports.storage import ObjectStoragePort


def build_probes(settings: Settings) -> ReadinessProbes:
    return InfrastructureProbes(settings)


def build_storage(settings: Settings) -> ObjectStoragePort:
    return MinioStorage(settings) if settings.adapter_modes["storage"] == "minio" else S3Storage()


def build_auth(settings: Settings) -> AuthIdentityPort:
    return MockHeaderAuth() if settings.adapter_modes["auth"] == "mock_header" else EnterpriseSso()


def build_kb_git(settings: Settings) -> KbGitPort:
    if settings.adapter_modes["kb_git"] == "local_bare":
        return LocalBareGit(settings.demo_git_dir)
    return EnterpriseGit()


def build_kb(settings: Settings, *, engine: Engine | None = None) -> KnowledgeBase:
    return KnowledgeBase(
        engine or create_db_engine(settings),
        build_kb_git(settings),
        settings.kb_repo_ids,
        settings.kb_model_mode,
        model_dir=settings.kb_model_dir,
        encoder_pin=settings.kb_model_sha256,
        reranker_pin=settings.kb_reranker_sha256,
    )


def build_ba(settings: Settings) -> BaPlatformPort:
    if settings.adapter_modes["ba"] == "mock":
        return BaPlatformMock(settings.fixtures_dir / "ba_and_mr_samples")
    return EnterpriseBa()


def demo_history_tasks(settings: Settings) -> dict[str, bool]:
    history = load_history(settings.fixtures_dir / "ba_and_mr_samples")
    return {key: key in history.rule_hits for key in history.bundles}


def build_code_host(settings: Settings) -> CodeHostMrPort:
    if settings.adapter_modes["code_host"] == "mock":
        return CodeHostMrMock(settings.fixtures_dir / "ba_and_mr_samples")
    return EnterpriseCodeHost()


def build_collector(settings: Settings, *, engine: Engine | None = None) -> Collector:
    return Collector(
        engine or create_db_engine(settings),
        build_ba(settings),
        build_storage(settings),
        build_code_host(settings),
    )


@dataclass(frozen=True)
class Ports:
    ba: BaPlatformPort
    code_host: CodeHostMrPort
    platform_a: PlatformAPort
    corp_wiki: CorpWikiPort
    eval_service: EvalServicePort
    agent_runtime: AgentRuntimePort
    skill_harness: SkillEvalHarnessPort
    storage: ObjectStoragePort
    kb_git: KbGitPort
    auth: AuthIdentityPort


def build_wiki(settings: Settings) -> CorpWikiPort:
    if settings.adapter_modes["corp_wiki"] == "mock":
        return CorpWikiMock(settings.fixtures_dir / "ba_and_mr_samples")
    return EnterpriseCorpWiki()


def build_agent(settings: Settings) -> AgentRuntimePort:
    mode = settings.adapter_modes["agent_runtime"]
    if mode == "icode":
        return IcodeAdapter(settings.icode_bin, settings.icode_agent)
    return AgentStub() if mode == "stub" else EnterpriseAgentAdapter()


def build_discussions(settings: Settings, *, engine: Engine | None = None) -> Discussions:
    engine = engine or create_db_engine(settings)
    return Discussions(
        engine,
        Materials(
            settings,
            build_kb_git(settings),
            build_kb(settings, engine=engine),
            build_collector(settings, engine=engine),
        ),
    )


def build_discussion_runner(
    settings: Settings, *, engine: Engine | None = None
) -> DiscussionRunner:
    peer = (
        IcodeDiscussion(
            settings.icode_bin,
            settings.discussion_agent,
            settings.discussion_timeout_sec,
            settings.discussion_model,
        )
        if settings.discussion_mode == "icode"
        else DemoDiscussionAgent()
    )
    return DiscussionRunner(
        build_discussions(settings, engine=engine),
        DiscussionJournal(settings.discussion_dir, peer),
        build_auth(settings),
    )


def build_workbench(settings: Settings, *, engine: Engine | None = None) -> Workbench:
    return Workbench(
        engine or create_db_engine(settings),
        build_agent(settings),
        build_storage(settings),
        observation_weeks=settings.pattern_observation_weeks,
        settings=settings,
        drop_ratio=settings.pattern_drop_ratio,
        rebound_ratio=settings.pattern_rebound_ratio,
    )


def build_harness(settings: Settings) -> SkillEvalHarnessPort:
    return (
        MiniFixtureHarness(settings.s8_runtime_config)
        if settings.adapter_modes["skill_harness"] == "mini_fixture"
        else RealRepoHarness(settings.s8_runtime_config)
    )


def build_skill_path_check(settings: Settings, git: KbGitPort | None = None) -> SkillPathCheck:
    return partial(
        check_skill_paths,
        git=git or build_kb_git(settings),
        allowed_repos=settings.allowed_skill_repos,
    )


def build_proposals(
    settings: Settings, *, engine: Engine, connection: Connection | None = None
) -> Proposals:
    kb = build_kb(settings, engine=engine)
    samples = build_eval_service(settings, engine, build_storage(settings))
    return Proposals(
        connection if connection is not None else engine,
        build_agent(settings),
        S8Runner(
            settings, kb, build_harness(settings), samples, build_skill_path_check(settings, kb.git)
        ),
        build_auth(settings),
        Discussions(
            engine, Materials(settings, kb.git, kb, build_collector(settings, engine=engine))
        ),
    )


def build_retrieval(settings: Settings, kb: KnowledgeBase) -> Retrieval:
    return Retrieval(kb.engine, kb.models, build_wiki(settings), settings.snapshot_id)


def build_migrations(settings: Settings, kb: KnowledgeBase) -> WikiMigrations:
    return WikiMigrations(
        kb.engine,
        kb.git,
        build_wiki(settings),
        build_agent(settings),
        build_storage(settings),
        kb.repo_ids,
    )


def build_eval_service(
    settings: Settings, engine: Engine, storage: ObjectStoragePort
) -> EvalServicePort:
    mode = settings.adapter_modes["eval_service"]
    if mode == "mock":
        service = EvalServiceMock(
            engine,
            storage,
            settings.fixtures_dir / "mini_skill_repo",
            settings.eval_bundle_dir,
            settings.eval_concurrency,
            cross_scenario_tag=settings.eval_cross_scenario_tag,
            candidate_git=build_kb_git(settings),
            candidate_repos=settings.allowed_skill_repos,
        )
        service.fast_demo_mode = settings.eval_fast_demo_mode
        return service
    return InternalEvalService() if mode == "internal" else EnterpriseEvalService()


def build_evaluation(
    settings: Settings, *, engine: Engine | None = None, service_engine: Engine | None = None
) -> Evaluation:
    db = engine or create_db_engine(settings)
    storage = build_storage(settings)
    service = build_eval_service(settings, service_engine or db, storage)
    return Evaluation(
        db,
        service,
        settings.eval_cross_scenario_tag,
        storage=storage,
        validate_suite=build_skill_path_check(settings),
    )


def eval_demo_mode(service: EvalServicePort, enabled: bool | None = None) -> bool:
    if not isinstance(service, EvalServiceMock):
        raise ValueError("Demo controls require the mock evaluation service")
    if enabled is not None:
        service.fast_demo_mode = enabled
    return service.fast_demo_mode


def build_platform_a(settings: Settings) -> PlatformAPort:
    if settings.adapter_modes["platform_a"] != "mock":
        return EnterprisePlatformA()
    return PlatformAMock(
        settings.fixtures_dir / "mini_skill_repo", state_file=settings.platform_state_path
    )


def mock_faults_enabled(settings: Settings) -> bool:
    return settings.adapter_mode == "mock" and any(
        settings.adapter_modes[k] == "mock" for k in ("eval_service", "platform_a")
    )


def platform_mode(settings: Settings, mode: PlatformAMode | None = None) -> PlatformAMode | None:
    port = build_platform_a(settings)
    if not isinstance(port, PlatformAMock):
        if mode is not None:
            raise ValueError("Platform A mock is disabled")
        return None
    if mode is not None:
        port.set_mode(mode)
    return port.read_mode()


def build_ports(settings: Settings, *, engine: Engine | None = None) -> Ports:
    storage = build_storage(settings)
    return Ports(
        ba=build_ba(settings),
        code_host=build_code_host(settings),
        platform_a=build_platform_a(settings),
        corp_wiki=build_wiki(settings),
        storage=storage,
        eval_service=build_eval_service(settings, engine or create_db_engine(settings), storage),
        agent_runtime=build_agent(settings),
        skill_harness=build_harness(settings),
        kb_git=build_kb_git(settings),
        auth=build_auth(settings),
    )


def seed_platform(settings: Settings, states: dict[str, PlatformAActiveState], reset: bool) -> None:
    platform = build_platform_a(settings)
    if not isinstance(platform, PlatformAMock):
        raise ValueError("Demo requires a mock platform")
    platform.seed(states, reset)


def build_releases(settings: Settings, engine: Engine, external: Engine) -> Releases:
    kb = build_kb(settings, engine=engine)
    proposals = build_proposals(settings, engine=engine)
    return Releases(
        engine,
        Services(
            platform=build_platform_a(settings),
            evaluation=build_evaluation(settings, engine=engine, service_engine=external),
            kb=kb,
            tools=build_retrieval(settings, kb),
            candidate=partial(release_hooks.candidate, proposals),
            notify=release_hooks.notify,
            visible=partial(release_hooks.visible, settings),
            min_lineages=settings.live_obs_min_lineages,
        ),
    )
