"""基率池契约（Phase 0 描述性事实层，base-rate-v4）。

口径见 `.memory/89-base-rate-pool.md`：

- 一格 = 情况（condition）× 结果定义（outcome）× 测量窗（window）在给定市场/周期下的
  成功次数与观测次数；只描述历史频率，不做预测、不做 Tier 判定。
- 池不含止损 / 目标 / 持有期 / 成本 / 仓位等策略参数；`STRATEGY_FIELDS` 逐层拒绝。
- 计数低于 `min_samples` 时状态为 `insufficient`：只报计数，`probability` / CI / lift 为 None。
- 可选诊断字段 `breadth`（广度）/ `leave_one_out_lift`（稀疏事件族留一品种 lift 下限）/
  `discovery_lift` / `holdout_lift`（分段 lift）只服务候选排序，不进 `cell_id`；
  `rank_candidates` 按 lift 的 Wald 95% 下限排序。
- 池不写 `evidence/`、不入 `trials.jsonl`、不占多重检验 M、不触碰 holdout。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import cast

from .stats import wilson_interval

__all__ = [
    "BASE_RATE_VERSION",
    "DEFAULT_BASE_RATE_SPEC",
    "STRATEGY_FIELDS",
    "BaseRateCandidate",
    "BaseRateCell",
    "BaseRateError",
    "BaseRateFamily",
    "BaseRatePool",
    "BaseRateSpec",
    "BaseRateStatus",
    "StrategyFieldError",
    "assert_no_strategy_fields",
    "candidate_to_dict",
    "cell_from_dict",
    "cell_report_dict",
    "cell_to_dict",
    "pool_from_dict",
    "pool_to_dict",
    "rank_candidates",
]

BASE_RATE_VERSION = "base-rate-v4"
DEFAULT_MIN_SAMPLES = 30
DEFAULT_MIN_BREADTH = 0.5


class BaseRateError(ValueError):
    """基率池契约违规（字段缺失、取值越界、重复格等）。"""


class StrategyFieldError(BaseRateError):
    """池文档中出现策略层字段（止损/目标/持有期/成本/仓位等）。"""


class BaseRateFamily(StrEnum):
    """基率统计族；新族只能加进枚举，不得用裸字符串。"""

    STRUCTURE_CONTAINMENT = "structure_containment"
    CONVERGENCE_FOLLOW = "convergence_follow"
    CONVERGENCE_REVERSE_BREAK = "convergence_reverse_break"
    CONVERGENCE_BREAKOUT = "convergence_breakout"
    VOLUME_BREAKOUT = "volume_breakout"
    STRUCTURE_ATLAS = "structure_atlas"
    SQUEEZE_EXPANSION = "squeeze_expansion"


class BaseRateStatus(StrEnum):
    """格的状态：达到样本门槛 / 样本不足（只报计数）。"""

    OK = "ok"
    INSUFFICIENT = "insufficient"


# 策略层参数名：池的任何层级都不得出现（止损 / 目标 / 持有期 / 成本 / 仓位 / 入场出场价）。
STRATEGY_FIELDS: frozenset[str] = frozenset(
    {
        "stop_loss",
        "stop_loss_atr",
        "sl",
        "take_profit",
        "target",
        "targets",
        "tp",
        "reward",
        "reward_r",
        "rr",
        "holding",
        "holding_period",
        "hold_bars",
        "max_holding_bars",
        "horizon_bars",
        "time_stop",
        "cost",
        "costs",
        "cost_round_trip",
        "fee",
        "fees",
        "slippage",
        "position",
        "position_size",
        "size",
        "sizing",
        "leverage",
        "risk",
        "risk_per_trade",
        "r_net",
        "r_gross",
        "entry",
        "entry_price",
        "exit",
        "exit_price",
    }
)


def assert_no_strategy_fields(payload: object) -> None:
    """递归拒绝任何层级出现策略字段名。"""
    if isinstance(payload, Mapping):
        mapping = cast(Mapping[object, object], payload)
        for key, value in mapping.items():
            name = str(key).strip().lower()
            if name in STRATEGY_FIELDS:
                raise StrategyFieldError(f"基率池不允许策略字段：{key}")
            assert_no_strategy_fields(value)
    elif isinstance(payload, (list, tuple)):
        for item in cast(Sequence[object], payload):
            assert_no_strategy_fields(item)


@dataclass(frozen=True, slots=True)
class BaseRateSpec:
    """池参数；建池后冻结。"""

    version: str = BASE_RATE_VERSION
    min_samples: int = DEFAULT_MIN_SAMPLES

    def __post_init__(self) -> None:
        if not self.version:
            raise BaseRateError("version 不能为空")
        if self.min_samples < 1:
            raise BaseRateError("min_samples 必须 >= 1")


DEFAULT_BASE_RATE_SPEC = BaseRateSpec()


@dataclass(frozen=True, slots=True)
class BaseRateCell:
    """一格基率：情况 → 结果，在固定测量窗内的历史频率。

    `window` 是测量口径（结果在什么观测范围内判定），不是策略持有期。

    可选诊断字段（只服务候选排序，不进 `cell_id`）：

    - `breadth`：支持结果方向的品种占比 `[0, 1]`；
    - `leave_one_out_lift`：稀疏事件族的稳健性——逐个剔除一个品种（该品种的事件与同口径
      bar 同时从分子与基线中扣除）后重算 lift，取全部留一折的最小值；`breadth` 不可测时
      由它替代广度核验（须 > 0）；
    - `discovery_lift` / `holdout_lift`：时间分半（如 discovery / holdout）各自的 lift。
    """

    family: BaseRateFamily
    market: str
    interval: str
    condition: str
    outcome: str
    window: str
    n: int
    successes: int
    baseline_n: int | None = None
    baseline_rate: float | None = None
    breadth: float | None = None
    leave_one_out_lift: float | None = None
    discovery_lift: float | None = None
    holdout_lift: float | None = None
    source: str = ""

    def __post_init__(self) -> None:
        for name in ("market", "interval", "condition", "outcome", "window"):
            if not str(getattr(self, name)).strip():
                raise BaseRateError(f"{name} 不能为空")
        if self.n < 0:
            raise BaseRateError("n 不能为负")
        if self.successes < 0 or self.successes > self.n:
            raise BaseRateError("successes 必须在 [0, n] 内")
        if (self.baseline_n is None) != (self.baseline_rate is None):
            raise BaseRateError("baseline_n 与 baseline_rate 必须同时给或同时缺省")
        if self.baseline_n is not None and self.baseline_n < 1:
            raise BaseRateError("baseline_n 必须 >= 1")
        if self.baseline_rate is not None and (
            not math.isfinite(self.baseline_rate)
            or not 0.0 <= self.baseline_rate <= 1.0
        ):
            raise BaseRateError("baseline_rate 必须在 [0, 1] 内")
        if self.breadth is not None and (
            not math.isfinite(self.breadth) or not 0.0 <= self.breadth <= 1.0
        ):
            raise BaseRateError("breadth 必须在 [0, 1] 内")
        for name in ("leave_one_out_lift", "discovery_lift", "holdout_lift"):
            value = getattr(self, name)
            if value is not None and (
                not math.isfinite(value) or not -1.0 <= value <= 1.0
            ):
                raise BaseRateError(f"{name} 必须在 [-1, 1] 内")

    @property
    def cell_id(self) -> str:
        """定义指纹：只含 family/market/interval/condition/outcome/window，不含计数与来源。"""
        payload = [
            self.family.value,
            self.market,
            self.interval,
            self.condition,
            self.outcome,
            self.window,
        ]
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()[:16]

    @property
    def rate(self) -> float | None:
        """原始计数比 `successes / n`；`n = 0` 时为 None（描述字段，不做门槛门控）。"""
        return None if self.n == 0 else self.successes / self.n

    @property
    def wilson(self) -> tuple[float, float] | None:
        """95% Wilson 区间；`n = 0` 时为 None。"""
        return wilson_interval(self.successes, self.n)

    @property
    def lift(self) -> float | None:
        """相对同口径基线的差值 `rate - baseline_rate`。"""
        rate = self.rate
        if rate is None or self.baseline_rate is None:
            return None
        return rate - self.baseline_rate

    def lift_ci(self, z: float = 1.96) -> tuple[float, float] | None:
        """lift 的 Wald 置信区间（两比例差的正态近似）；缺基线或 n=0 时为 None。

        `se = sqrt(p1(1-p1)/n + p0(1-p0)/baseline_n)`，区间截断在 `[-1, 1]`。
        这是描述性近似，不替代预注册后的正式检验。
        """
        rate = self.rate
        if rate is None or self.baseline_rate is None or self.baseline_n is None:
            return None
        lift = rate - self.baseline_rate
        variance = (
            rate * (1.0 - rate) / self.n
            + self.baseline_rate * (1.0 - self.baseline_rate) / self.baseline_n
        )
        if variance <= 0.0:
            return (lift, lift)
        half = z * math.sqrt(variance)
        return (max(-1.0, lift - half), min(1.0, lift + half))

    def status(self, min_samples: int = DEFAULT_MIN_SAMPLES) -> BaseRateStatus:
        return BaseRateStatus.OK if self.n >= min_samples else BaseRateStatus.INSUFFICIENT

    def probability(self, spec: BaseRateSpec = DEFAULT_BASE_RATE_SPEC) -> float | None:
        """可用概率；计数不足门槛时返回 None（只报计数）。"""
        if self.status(spec.min_samples) is not BaseRateStatus.OK:
            return None
        return self.rate


def _sort_key(cell: BaseRateCell) -> tuple[str, str, str, str, str, str]:
    return (
        cell.family.value,
        cell.market,
        cell.interval,
        cell.condition,
        cell.window,
        cell.outcome,
    )


@dataclass(frozen=True, slots=True)
class BaseRatePool:
    """一池格；`cell_id` 不得重复。"""

    spec: BaseRateSpec
    cells: tuple[BaseRateCell, ...]

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.cells, key=_sort_key))
        seen: set[str] = set()
        for cell in ordered:
            cell_id = cell.cell_id
            if cell_id in seen:
                raise BaseRateError(f"cell_id 重复：{cell_id}")
            seen.add(cell_id)
        object.__setattr__(self, "cells", ordered)

    def sorted_cells(self) -> tuple[BaseRateCell, ...]:
        return self.cells

    def cell(self, cell_id: str) -> BaseRateCell | None:
        for cell in self.cells:
            if cell.cell_id == cell_id:
                return cell
        return None

    def ok_cells(self) -> tuple[BaseRateCell, ...]:
        """达到样本门槛、可给出概率的格（稳定排序）。"""
        return tuple(
            cell
            for cell in self.sorted_cells()
            if cell.status(self.spec.min_samples) is BaseRateStatus.OK
        )


@dataclass(frozen=True, slots=True)
class BaseRateCandidate:
    """候选：达到门槛且 lift 的 Wald 95% 下限 > 0 的格。

    `unchecked` 记录因源报告缺数据而**未核验**的检查项：`breadth` / `split`。
    """

    cell: BaseRateCell
    lift_ci_low: float
    lift_ci_high: float
    unchecked: tuple[str, ...] = ()


def rank_candidates(
    pool: BaseRatePool,
    *,
    min_breadth: float = DEFAULT_MIN_BREADTH,
) -> tuple[BaseRateCandidate, ...]:
    """候选排序：只给「值得写预注册」的雷达项，不是信号。

    规则（全部满足才入候选）：

    - `n >= spec.min_samples`（状态 ok）；
    - 有同口径基线，且 `lift_ci()` 的下限 > 0；
    - 广度核验（二选一）：`breadth` 已知时须 `>= min_breadth`；`breadth` 不可测（None）但
      `leave_one_out_lift` 已知时，须 `leave_one_out_lift > 0`（稀疏事件族的替代核验）；
      两者都缺才记入 `unchecked`。`breadth` 已知时以 `breadth` 为准，不看留一值；
    - `discovery_lift` / `holdout_lift` 都已知时须同为正，缺项记入 `unchecked`。

    排序：`lift_ci_low` 降序 → `n` 降序 → `cell_id` 升序。
    """
    if not 0.0 <= min_breadth <= 1.0:
        raise BaseRateError("min_breadth 必须在 [0, 1] 内")
    candidates: list[BaseRateCandidate] = []
    for cell in pool.ok_cells():
        interval = cell.lift_ci()
        if interval is None or interval[0] <= 0.0:
            continue
        unchecked: list[str] = []
        if cell.breadth is not None:
            if cell.breadth < min_breadth:
                continue
        elif cell.leave_one_out_lift is not None:
            if cell.leave_one_out_lift <= 0.0:
                continue
        else:
            unchecked.append("breadth")
        if cell.discovery_lift is None or cell.holdout_lift is None:
            unchecked.append("split")
        elif cell.discovery_lift <= 0.0 or cell.holdout_lift <= 0.0:
            continue
        candidates.append(
            BaseRateCandidate(
                cell=cell,
                lift_ci_low=interval[0],
                lift_ci_high=interval[1],
                unchecked=tuple(unchecked),
            )
        )
    candidates.sort(
        key=lambda item: (-item.lift_ci_low, -item.cell.n, item.cell.cell_id)
    )
    return tuple(candidates)


# ---------------------------------------------------------------- 序列化


def cell_to_dict(cell: BaseRateCell) -> dict[str, object]:
    """纯计数契约字典（round-trip 用），派生值由属性计算。"""
    return {
        "cell_id": cell.cell_id,
        "family": cell.family.value,
        "market": cell.market,
        "interval": cell.interval,
        "condition": cell.condition,
        "outcome": cell.outcome,
        "window": cell.window,
        "n": cell.n,
        "successes": cell.successes,
        "baseline_n": cell.baseline_n,
        "baseline_rate": cell.baseline_rate,
        "breadth": cell.breadth,
        "leave_one_out_lift": cell.leave_one_out_lift,
        "discovery_lift": cell.discovery_lift,
        "holdout_lift": cell.holdout_lift,
        "source": cell.source,
    }


def cell_report_dict(cell: BaseRateCell, spec: BaseRateSpec) -> dict[str, object]:
    """报告文档格：计数 + 按门槛门控的派生值（`rate / ci / lift / lift_ci / status`）。"""
    status = cell.status(spec.min_samples)
    ok = status is BaseRateStatus.OK
    rate = cell.rate if ok else None
    interval = cell.wilson if ok else None
    lift = cell.lift if ok else None
    lift_interval = cell.lift_ci() if ok else None
    return {
        **cell_to_dict(cell),
        "status": status.value,
        "rate": rate,
        "ci_low": None if interval is None else interval[0],
        "ci_high": None if interval is None else interval[1],
        "lift": lift,
        "lift_ci_low": None if lift_interval is None else lift_interval[0],
        "lift_ci_high": None if lift_interval is None else lift_interval[1],
    }


def candidate_to_dict(candidate: BaseRateCandidate) -> dict[str, object]:
    """候选字典：格的定义/计数 + lift 区间 + 未核验项。"""
    cell = candidate.cell
    return {
        "cell_id": cell.cell_id,
        "family": cell.family.value,
        "market": cell.market,
        "interval": cell.interval,
        "condition": cell.condition,
        "outcome": cell.outcome,
        "window": cell.window,
        "n": cell.n,
        "successes": cell.successes,
        "baseline_n": cell.baseline_n,
        "baseline_rate": cell.baseline_rate,
        "rate": cell.rate,
        "lift": cell.lift,
        "lift_ci_low": candidate.lift_ci_low,
        "lift_ci_high": candidate.lift_ci_high,
        "breadth": cell.breadth,
        "leave_one_out_lift": cell.leave_one_out_lift,
        "discovery_lift": cell.discovery_lift,
        "holdout_lift": cell.holdout_lift,
        "unchecked": list(candidate.unchecked),
        "source": cell.source,
    }


def _require_key(data: Mapping[str, object], key: str) -> object:
    if key not in data:
        raise BaseRateError(f"缺少字段 {key}")
    return data[key]


def _require_str(data: Mapping[str, object], key: str) -> str:
    value = _require_key(data, key)
    if not isinstance(value, str):
        raise BaseRateError(f"{key} 必须是字符串")
    return value


def _require_int(data: Mapping[str, object], key: str) -> int:
    value = _require_key(data, key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BaseRateError(f"{key} 必须是整数")
    return value


def _optional_int(data: Mapping[str, object], key: str) -> int | None:
    value = _require_key(data, key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise BaseRateError(f"{key} 必须是整数或 null")
    return value


def _optional_float_or_null(data: Mapping[str, object], key: str) -> float | None:
    value = _require_key(data, key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BaseRateError(f"{key} 必须是数字或 null")
    return float(value)


def _optional_float(data: Mapping[str, object], key: str) -> float | None:
    """可选诊断字段：缺省视为 None（兼容 v1 文档）。"""
    if key not in data or data[key] is None:
        return None
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BaseRateError(f"{key} 必须是数字或 null")
    return float(value)


def _as_mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise BaseRateError(f"{name} 必须是对象")
    return cast(Mapping[str, object], value)


def cell_from_dict(data: Mapping[str, object]) -> BaseRateCell:
    """从契约字典还原；出现策略字段、缺字段或类型不符直接报错。"""
    assert_no_strategy_fields(data)
    raw_family = _require_str(data, "family")
    try:
        family = BaseRateFamily(raw_family)
    except ValueError as exc:
        raise BaseRateError(f"未知 family：{raw_family}") from exc
    return BaseRateCell(
        family=family,
        market=_require_str(data, "market"),
        interval=_require_str(data, "interval"),
        condition=_require_str(data, "condition"),
        outcome=_require_str(data, "outcome"),
        window=_require_str(data, "window"),
        n=_require_int(data, "n"),
        successes=_require_int(data, "successes"),
        baseline_n=_optional_int(data, "baseline_n"),
        baseline_rate=_optional_float_or_null(data, "baseline_rate"),
        breadth=_optional_float(data, "breadth"),
        leave_one_out_lift=_optional_float(data, "leave_one_out_lift"),
        discovery_lift=_optional_float(data, "discovery_lift"),
        holdout_lift=_optional_float(data, "holdout_lift"),
        source=_require_str(data, "source"),
    )


def pool_to_dict(pool: BaseRatePool, *, generated_at: datetime) -> dict[str, object]:
    """报告文档：版本 / 门槛 / 生成时间 / 稳定排序的格（含派生值）。"""
    return {
        "version": pool.spec.version,
        "min_samples": pool.spec.min_samples,
        "generated_at": generated_at.isoformat(),
        "cells": [cell_report_dict(cell, pool.spec) for cell in pool.sorted_cells()],
    }


def pool_from_dict(data: Mapping[str, object]) -> BaseRatePool:
    """从报告文档还原池；派生值字段忽略、按计数重算。"""
    assert_no_strategy_fields(data)
    spec = BaseRateSpec(
        version=_require_str(data, "version"),
        min_samples=_require_int(data, "min_samples"),
    )
    raw_cells = _require_key(data, "cells")
    if not isinstance(raw_cells, list):
        raise BaseRateError("cells 必须是数组")
    cells = tuple(
        cell_from_dict(_as_mapping(item, "cells 元素"))
        for item in cast(list[object], raw_cells)
    )
    return BaseRatePool(spec=spec, cells=cells)