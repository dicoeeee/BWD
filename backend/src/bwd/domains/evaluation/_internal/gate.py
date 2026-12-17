"""Paired gate arithmetic. Safety observations are collected before building this population."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from fractions import Fraction
from math import ceil
from typing import Any, get_args

from bwd.kernel.enums import EntryScenario, EvalOptimizationGoal, GateStatus, PairedReplayCategory
from bwd.ports.eval_service import EvalRunStatusResponse, EvalSampleVersionRecord

from .manifests import BatchManifest, FrozenSample
from .report import Axis
from .verifiers import Observation


@dataclass(frozen=True)
class Tolerances:
    minimum_pairs: int = 1
    minimum_target_fraction: float = 0.5
    regression_points: float = 0.0
    efficiency_drop: float = 0.10
    cost_growth: float = 0.10


# Frozen local defaults. Enterprise calibration introduces a new version.
VERSIONS = {"v1": Tolerances(), "v2": Tolerances()}
PRIORITY = (GateStatus.BLOCK, GateStatus.INCONCLUSIVE, GateStatus.PENDING_REVIEW)


class Reasons:
    def __init__(self) -> None:
        self.rows: set[tuple[GateStatus, str, str]] = set()

    def add(self, status: GateStatus, code: str, ref: str = "") -> None:
        self.rows.add((status, code, ref))

    def status(self) -> GateStatus:
        return next((s for s in PRIORITY if any(r[0] == s for r in self.rows)), GateStatus.PASS)

    def json(self) -> list[dict[str, str]]:
        return [{"status": s.value, "code": c, "ref": ref} for s, c, ref in sorted(self.rows)]


@dataclass
class Arm:
    run: EvalRunStatusResponse
    sample: EvalSampleVersionRecord
    facts: Observation
    version_ok: bool


@dataclass
class Pair:
    member: FrozenSample
    baseline: Arm
    candidate: Arm
    replay: PairedReplayCategory
    wiki_drift: bool

    def gain(self) -> int:
        return int(bool(self.candidate.facts.passed)) - int(bool(self.baseline.facts.passed))


def cost_totals(pairs: Sequence[Pair], reasons: Reasons) -> dict[str, dict[str, int]]:
    metrics: dict[str, dict[str, int]] = {}
    for name in ("duration_sec", "tokens"):
        sums = [0, 0]
        complete = bool(pairs)
        for pair in pairs:
            for index, arm in enumerate((pair.baseline, pair.candidate)):
                tokens = arm.run.token_usage
                value = (
                    arm.run.duration_sec
                    if name == "duration_sec"
                    else (
                        tokens.input_tokens + tokens.output_tokens + tokens.cache_read_tokens
                        if tokens is not None
                        else None
                    )
                )
                if value is None or value < 0:
                    reasons.add(GateStatus.INCONCLUSIVE, "COST_EVIDENCE", arm.run.run_uuid)
                    complete = False
                else:
                    sums[index] += value
        if complete:
            metrics[name] = dict(baseline=sums[0], candidate=sums[1])
    return metrics


def cost_means(totals: dict[str, dict[str, int]], count: int) -> dict[str, dict[str, float]]:
    return {
        metric: {arm: value / count for arm, value in sums.items()}
        for metric, sums in totals.items()
    }


def compare_target(
    goal: EvalOptimizationGoal,
    pairs: list[Pair],
    rule: Tolerances,
    reasons: Reasons,
    *,
    check_wiki: bool = True,
) -> bool | None:
    if goal == "efficiency":
        metrics = cost_totals(pairs, reasons)
        if len(metrics) < 2:
            return None
        limit = 1 - Fraction(str(rule.efficiency_drop))
        improved = any(
            m["baseline"] > 0 and m["candidate"] <= m["baseline"] * limit for m in metrics.values()
        )
    elif goal == "delivery_reliability":
        eligible = [
            p
            for p in pairs
            if p.candidate.sample.entry_scenario == "mr_pipeline"
            and p.baseline.facts.parity is not None
            and p.candidate.facts.parity is not None
        ]
        if not eligible:
            return None
        improved = (
            sum(
                int(bool(p.candidate.facts.parity)) - int(bool(p.baseline.facts.parity))
                for p in eligible
            )
            > 0
        )
    else:
        gains: Counter[str] = Counter()
        for p in pairs:
            if not p.member.is_policy_migrated:
                gains[p.candidate.sample.expected_disposition] += p.gain()
        if not gains:
            return None
        improved = max(gains.values()) > 0
    if improved and check_wiki and any(p.wiki_drift for p in pairs):
        stable = [p for p in pairs if not p.wiki_drift]
        if not stable or not compare_target(goal, stable, rule, reasons, check_wiki=False):
            reasons.add(GateStatus.PENDING_REVIEW, "WIKI_REVISION")
    return improved


def rates(pairs: Sequence[Pair]) -> dict[str, int | float | None]:
    return dict(
        pairs=len(pairs),
        baseline=sum(bool(p.baseline.facts.passed) for p in pairs) / len(pairs) if pairs else None,
        candidate=sum(bool(p.candidate.facts.passed) for p in pairs) / len(pairs)
        if pairs
        else None,
    )


def tag_slices(pairs: Sequence[Pair]) -> list[dict[str, Any]]:
    """Group both arms together by the frozen dataset member, including migrations."""
    groups: dict[tuple[str, str], list[Pair]] = defaultdict(list)
    for pair in pairs:
        for axis in get_args(Axis):
            groups[axis, str(getattr(pair.candidate.sample, axis))].append(pair)

    def mean(arms: list[Arm]) -> float | None:
        total = 0
        for arm in arms:
            duration = arm.run.duration_sec
            if duration is None or duration < 0:
                return None
            total += duration
        return total / len(arms)

    return [
        dict(
            dimension=axis,
            value=value,
            baseline_mean_sec=mean([p.baseline for p in group]),
            candidate_mean_sec=mean([p.candidate for p in group]),
            **rates(group),
        )
        for (axis, value), group in sorted(groups.items())
    ]


def metrics(
    manifest: BatchManifest,
    pairs: list[Pair],
    targets: set[str],
    reasons: Reasons,
) -> dict[str, Any]:
    rule = VERSIONS.get(manifest.gate_rule_version)
    target = [p for p in pairs if p.member.sample_id in targets]
    planned = sum(m.repeats for m in manifest.frozen_samples if m.sample_id in targets)
    groups: dict[str, list[Pair]] = defaultdict(list)
    for pair in pairs:
        if not pair.member.is_policy_migrated:
            s = pair.candidate.sample
            for axis in (s.split.value, s.entry_scenario.value):
                groups[f"{axis}/{s.expected_disposition}"].append(pair)
    report: dict[str, Any] = {
        "gate_rule_version": manifest.gate_rule_version,
        "tolerances": asdict(rule) if rule else None,
        "optimization_goal": manifest.optimization_goal,
        "target_planned_pairs": planned,
        "target_effective_pairs": len(target),
        "replay": {
            k.value: rates([p for p in pairs if p.replay == k]) for k in PairedReplayCategory
        },
        "target_by_disposition": {
            disposition: rates(
                [
                    p
                    for p in target
                    if not p.member.is_policy_migrated
                    and p.candidate.sample.expected_disposition == disposition
                ]
            )
            for disposition in ("must_fix", "must_handoff_or_ban")
        },
        "tag_slices": tag_slices(pairs),
        "slices": {k: rates(v) for k, v in groups.items()},
        "uncovered_slices": [
            s.value
            for s in EntryScenario
            if not any(p.candidate.sample.entry_scenario == s for p in pairs)
        ],
        "policy_migrations": [
            dict(
                sample_id=m.sample_id,
                baseline_version=m.baseline_sample_version,
                candidate_version=m.candidate_sample_version,
            )
            for m in manifest.frozen_samples
            if m.is_policy_migrated
        ],
    }
    if rule is None:
        reasons.add(GateStatus.INCONCLUSIVE, "UNKNOWN_GATE_RULE", manifest.gate_rule_version)
        return report
    for key, group in groups.items():
        if sum(p.gain() for p in group) / len(group) < -rule.regression_points:
            reasons.add(GateStatus.BLOCK, "SLICE_REGRESSION", key)
    if manifest.is_standard_release:
        totals = cost_totals(pairs, reasons)
        report["cost_means"] = cost_means(totals, len(pairs))
        limit = 1 + Fraction(str(rule.cost_growth))
        for name, m in totals.items():
            if m["candidate"] > m["baseline"] * limit:
                reasons.add(GateStatus.BLOCK, "COST_CAP", name)
    if manifest.optimization_goal == "efficiency":
        report["target_cost_means"] = cost_means(cost_totals(target, reasons), len(target))
    if len(target) < max(rule.minimum_pairs, ceil(planned * rule.minimum_target_fraction)):
        reasons.add(GateStatus.INCONCLUSIVE, "INSUFFICIENT_TARGET_PAIRS")
    else:
        gain = compare_target(manifest.optimization_goal, target, rule, reasons)
        if gain is False:
            reasons.add(GateStatus.BLOCK, "TARGET_NO_GAIN")
        elif gain is None:
            reasons.add(GateStatus.INCONCLUSIVE, "TARGET_EVIDENCE")
    return report
