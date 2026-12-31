"""假设生成器：枚举 spec、先验闸门、与台账对齐的批次计划。

生成器**不计算收益、不写证据、不判定 Tier**。它只回答“下一批该跑哪些 spec”，
所有结论仍由 `zone_entry_report` / `setup_report` 那套证据函数给出。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import product

from ..research.ledger import TrialLedger
from .spec import HypothesisSpec, SpecRule

# 1h 上的结构常数：ATR/价格约 0.66%，往返成本 0.14%，因此 1R ≈ 0.66% 时成本 0.21R。
DEFAULT_ATR_PCT = 0.0066
DEFAULT_COST_PCT = 0.0014
class SkipReason(StrEnum):
    """候选被跳过的原因。"""

    INVALID_PARAMS = "invalid_params"
    COST_TOO_HIGH = "cost_too_high"
    ALREADY_TRIED = "already_tried"
    NEAR_DUPLICATE = "near_duplicate"
    BATCH_FULL = "batch_full"


@dataclass(frozen=True, slots=True)
class PriorConfig:
    """跑数据之前的可行性门槛。"""

    atr_pct: float = DEFAULT_ATR_PCT
    cost_pct: float = DEFAULT_COST_PCT
    max_cost_r: float = 0.35
    min_samples: int = 30

    def cost_r(self, stop_atr: float) -> float:
        """往返成本占 1R 的比例；stop_atr 越小，成本越重。"""
        if stop_atr <= 0.0:
            return float("inf")
        return self.cost_pct / (stop_atr * self.atr_pct)


DEFAULT_PRIORS = PriorConfig()


@dataclass(frozen=True, slots=True)
class Candidate:
    """一个候选及其可读结论。"""

    spec: HypothesisSpec
    accepted: bool
    reason: str


@dataclass(frozen=True, slots=True)
class BatchPlan:
    """一次计划：要跑的与不跑的，都必须有原因。"""

    accepted: tuple[Candidate, ...]
    skipped: tuple[Candidate, ...]



def enumerate_specs(
    grid: Mapping[str, Sequence[float]],
    *,
    rule: SpecRule = SpecRule.ZONE_ENTRY,
    family: str = "generated-zone-v1",
    version: str = "generated-v1",
) -> tuple[HypothesisSpec, ...]:
    """对参数网格做笛卡尔积；跳过结构上自相矛盾的组合。"""
    keys = sorted(grid)
    specs: list[HypothesisSpec] = []
    seen: set[str] = set()
    for values in product(*(grid[key] for key in keys)):
        params = {key: float(value) for key, value in zip(keys, values, strict=True)}
        if not parameter_sanity(params):
            continue
        spec = HypothesisSpec(
            rule=rule,
            family=family,
            version=version,
            params=params,
        )
        if spec.spec_hash in seen:
            continue
        seen.add(spec.spec_hash)
        specs.append(spec)
    return tuple(specs)


def parameter_sanity(params: Mapping[str, float]) -> bool:
    """结构自洽：区间非空、腿长有序、所有尺度和为正。"""
    if params["depth_min"] >= params["depth_max"]:
        return False
    if params["leg_min_atr"] >= params["leg_max_atr"]:
        return False
    return all(
        params[key] > 0.0
        for key in ("depth_min", "swing_min_atr", "stop_atr", "target_leg_mult")
    )


def apply_priors(
    specs: Sequence[HypothesisSpec],
    *,
    config: PriorConfig | None = None,
) -> tuple[Candidate, ...]:
    """先验闸门：只剔除“即使跑出来也不可信/不可执行”的组合。"""
    config = config or DEFAULT_PRIORS
    candidates: list[Candidate] = []
    for spec in specs:
        if not parameter_sanity(spec.params):
            candidates.append(
                Candidate(spec, False, SkipReason.INVALID_PARAMS.value)
            )
            continue
        cost_r = config.cost_r(spec.params["stop_atr"])
        if cost_r > config.max_cost_r:
            candidates.append(
                Candidate(
                    spec,
                    False,
                    f"{SkipReason.COST_TOO_HIGH.value}: cost={cost_r:.2f}R",
                )
            )
            continue
        candidates.append(Candidate(spec, True, "ok"))
    return tuple(candidates)


def plan_batch(
    candidates: Sequence[Candidate],
    ledger: TrialLedger,
    *,
    batch_size: int = 20,
    config: PriorConfig | None = None,
    include_tried: bool = False,
) -> BatchPlan:
    """与台账对齐：跳过已试、近邻、超预算的组合，只留本批要跑的。

    `include_tried=True` 用于重建产物（例如补导样本）：不改变台账的 M，
    只是允许对已记录的 spec 再跑一次。
    """
    config = config or DEFAULT_PRIORS
    accepted: list[Candidate] = []
    skipped: list[Candidate] = []
    for candidate in candidates:
        if not candidate.accepted:
            skipped.append(candidate)
            continue
        spec = candidate.spec
        if include_tried:
            if len(accepted) >= batch_size:
                skipped.append(
                    Candidate(spec, False, SkipReason.BATCH_FULL.value)
                )
                continue
            accepted.append(candidate)
            continue
        if ledger.has_spec(spec.spec_hash):
            skipped.append(
                Candidate(spec, False, SkipReason.ALREADY_TRIED.value)
            )
            continue
        near = ledger.near_duplicates(
            spec.params,
            spec.family,
        )
        if near:
            skipped.append(
                Candidate(
                    spec,
                    False,
                    f"{SkipReason.NEAR_DUPLICATE.value}: {near[0].trial_id}",
                )
            )
            continue
        if len(accepted) >= batch_size:
            skipped.append(
                Candidate(spec, False, SkipReason.BATCH_FULL.value)
            )
            continue
        accepted.append(candidate)
    return BatchPlan(accepted=tuple(accepted), skipped=tuple(skipped))


def estimated_samples(bars: int, hit_rate: float) -> int:
    """按历史触发频率估算样本量，用于“样本可达性”先验。"""
    if bars <= 0 or hit_rate <= 0.0:
        return 0
    return int(bars * hit_rate)
