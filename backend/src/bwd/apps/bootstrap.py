from bwd.adapters.readiness import InfrastructureProbes
from bwd.kernel.settings import Settings
from bwd.ports.readiness import ReadinessProbes


def build_probes(settings: Settings) -> ReadinessProbes:
    return InfrastructureProbes(settings)
