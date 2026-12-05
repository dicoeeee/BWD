from bwd.adapters.mock.demo import MinioDemoArtifacts
from bwd.adapters.readiness import InfrastructureProbes
from bwd.kernel.settings import Settings
from bwd.ports.demo import DemoArtifactWriter
from bwd.ports.readiness import ReadinessProbes


def build_probes(settings: Settings) -> ReadinessProbes:
    return InfrastructureProbes(settings)


def build_demo_artifacts(settings: Settings) -> DemoArtifactWriter:
    return MinioDemoArtifacts(settings)
