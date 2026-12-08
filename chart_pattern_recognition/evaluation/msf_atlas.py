"""MSF 证伪 atlas：27 个格子、编码、判定与不依赖 IO 的统计。

本模块只做三件事：

1. 把 MSF 事实映射成可比较的数值代码（分桶边界在预注册里写死）；
2. 提供格子命中、层内置换、时间块 CI 与六条判定；
3. 定义报告数据类。

它不读行情、不写台账、不渲染 Markdown。IO 在 `msf_falsify_report`。

预注册：`.memory/42-preregistration-msf-falsification-atlas.md`
（`msf-atlas-v1`，指纹 `ae46453ae062689e`）。
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from ..analysis.market_structure import LegDegree
from ..analysis.structure_events import StructureEventKind
from ..analysis.structure_stats import WindowShape

FAMILY = "msf-falsify"
VERSION = "msf-atlas-v1"
INTERVAL = "4h"
MIN_N = 30
SESOI = 0.10
ALPHA = 0.05

_GRID_SEED = 20261209

__all__ = [
    "ALPHA",
    "CELLS",
    "FAMILY",
    "INTERVAL",
    "MIN_N",
    "SESOI",
    "VERSION",
    "CellRow",
    "CellState",
    "Fact",
    "FactCell",
    "Report",
    "bias_code",
    "block_mean_ci",
    "degree_code",
    "direction_code",
    "distance_code",
    "kind_code",
    "latest_known_position",
    "m_for_fdr",
    "overlap_code",
    "permutation_p",
    "shape_code",
    "since_code",
    "verdict_for",
]


class Fact(StrEnum):
    """atlas 允许条件化的事实。"""

    DIRECTION = "direction"
    KIND = "kind"
    BIAS = "bias"
    SHAPE = "shape"
    OVERLAP = "overlap"
    DEGREE = "degree"
    BREAK_DISTANCE = "break_distance_atr"
    SINCE_CONFIRM = "bars_since_confirm"


class CellState(StrEnum):
    """一个格子的证伪结论。"""

    SURVIVES = "survives"
    KILLED = "killed"
    INSUFFICIENT = "insufficient"


@dataclass(frozen=True, slots=True)
class FactCell:
    """一个事实分桶；`low <= code < high`。

    `label` 只用于展示与哈希，不参与判定。分类事实通过整数代码落进半开区间，
    因此所有格子共用同一种命中逻辑，没有 if/else 分支。
    """

    fact: Fact
    label: str
    low: float
    high: float

    def __post_init__(self) -> None:
        if not self.label:
            raise ValueError("label 不能为空")
        if not self.high > self.low:
            raise ValueError(f"区间必须非空，实际 [{self.low}, {self.high})")

    def contains(self, value: float | None) -> bool:
        """缺失值不落进任何桶。"""
        return value is not None and self.low <= value < self.high

    @property
    def cell_id(self) -> str:
        return f"{self.fact.value}:{self.label}"

    @property
    def spec_hash(self) -> str:
        raw = "|".join(
            (
                VERSION,
                self.fact.value,
                self.label,
                f"{self.low:g}",
                f"{self.high:g}",
                INTERVAL,
                "stop=1.0",
                "target=2.0",
                "horizon=60",
                "fee=0.0014",
                f"seed={_GRID_SEED}",
            )
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _buckets(
    fact: Fact,
    buckets: Sequence[tuple[str, float, float]],
) -> tuple[FactCell, ...]:
    return tuple(FactCell(fact, label, low, high) for label, low, high in buckets)


# 27 格，顺序固定；分桶边界复用 R-MSF-BREAK-001，不在本轮回调。
CELLS: tuple[FactCell, ...] = (
    *_buckets(Fact.DIRECTION, (("short", 0.0, 1.0), ("long", 1.0, 2.0))),
    *_buckets(Fact.KIND, (("bos", 0.0, 1.0), ("choch", 1.0, 2.0))),
    *_buckets(
        Fact.BIAS,
        (("falling", 0.0, 1.0), ("flat", 1.0, 2.0), ("rising", 2.0, 3.0)),
    ),
    *_buckets(
        Fact.SHAPE,
        (
            ("rising", 0.0, 1.0),
            ("falling", 1.0, 2.0),
            ("converging", 2.0, 3.0),
            ("expanding", 3.0, 4.0),
        ),
    ),
    *_buckets(
        Fact.OVERLAP,
        (
            ("na", -2.0, 0.0),
            ("narrow", 0.0, 1.0),
            ("mid", 1.0, 2.0),
            ("wide", 2.0, 3.0),
        ),
    ),
    *_buckets(
        Fact.DEGREE,
        (
            ("na", -2.0, 0.0),
            ("minor", 0.0, 1.0),
            ("small", 1.0, 2.0),
            ("medium", 2.0, 3.0),
            ("large", 3.0, 4.0),
            ("major", 4.0, 5.0),
        ),
    ),
    *_buckets(
        Fact.BREAK_DISTANCE,
        (("lt_0.25", 0.0, 1.0), ("mid", 1.0, 2.0), ("ge_0.75", 2.0, 3.0)),
    ),
    *_buckets(
        Fact.SINCE_CONFIRM,
        (("le_2", 0.0, 1.0), ("mid", 1.0, 2.0), ("gt_10", 2.0, 3.0)),
    ),
)


def direction_code(direction: int) -> float:
    """空头 0、多头 1。"""
    if direction == -1:
        return 0.0
    if direction == 1:
        return 1.0
    raise ValueError(f"direction 必须是 ±1，实际 {direction}")


def kind_code(kind: StructureEventKind) -> float:
    """BOS 0、CHoCH 1。"""
    return 0.0 if kind is StructureEventKind.BOS else 1.0


def bias_code(bias: int) -> float:
    """形状趋势：FALLING 0、CONVERGING/EXPANDING 1、RISING 2。"""
    if bias == -1:
        return 0.0
    if bias == 0:
        return 1.0
    if bias == 1:
        return 2.0
    raise ValueError(f"bias 必须是 -1/0/1，实际 {bias}")


def shape_code(shape: WindowShape) -> float:
    """四类窗口形状按预注册顺序编码。"""
    if shape is WindowShape.RISING:
        return 0.0
    if shape is WindowShape.FALLING:
        return 1.0
    if shape is WindowShape.CONVERGING:
        return 2.0
    return 3.0


def overlap_code(ratio: float | None) -> float:
    """重叠比：na −1、<0.25 0、0.25–0.75 1、≥0.75 2。"""
    if ratio is None:
        return -1.0
    if ratio < 0.25:
        return 0.0
    if ratio < 0.75:
        return 1.0
    return 2.0


def degree_code(degree: LegDegree | None) -> float:
    """末笔级别：na −1，MINOR..MAJOR 0..4。"""
    if degree is None:
        return -1.0
    return float(
        (
            LegDegree.MINOR,
            LegDegree.SMALL,
            LegDegree.MEDIUM,
            LegDegree.LARGE,
            LegDegree.MAJOR,
        ).index(degree)
    )


def distance_code(value: float) -> float:
    """破位距离：<0.25 0、0.25–0.75 1、≥0.75 2。"""
    if not isfinite(value) or value < 0.0:
        raise ValueError(f"break_distance_atr 必须是非负有限值，实际 {value}")
    if value < 0.25:
        return 0.0
    if value < 0.75:
        return 1.0
    return 2.0


def since_code(value: int) -> float:
    """确认滞后：≤2 0、3–10 1、>10 2。"""
    if value < 0:
        raise ValueError(f"bars_since_confirm 不能为负，实际 {value}")
    if value <= 2:
        return 0.0
    if value <= 10:
        return 1.0
    return 2.0


def latest_known_position(
    known_ats: Sequence[int], index: int
) -> int | None:
    """在按 `known_at` 升序排列的结构里，找严格早于 `index` 的最后一个位置。

    `known_at == index` 的确认根不能在同一根上被使用（与 `msf-v1.1` 的因果
    约束一致），因此用 `bisect_left` 而不是 `bisect_right`。
    """
    if not known_ats:
        return None
    position = bisect_left(known_ats, index) - 1
    return position if position >= 0 else None


def m_for_fdr(
    cell_hashes: Iterable[str], existing_hashes: Iterable[str]
) -> int:
    """BH 的 M：本轮格子与台账已有 spec 的并集，至少为 1。"""
    return max(1, len(set(cell_hashes) | set(existing_hashes)))


def block_mean_ci(
    stamped: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int = 2000,
    seed: int = 7,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """按时间块重采样的均值置信区间（块和/块计数向量化，避免逐块拼接）。

    与 `smc_ob_v2.block_bootstrap_ci` 的口径相同：同一时间块内样本同进同出；
    这里只把每块预算成 `(sum, count)`，使 27 个格子的重复调用可承受。
    """
    if not stamped:
        return (0.0, 0.0)
    if block_seconds <= 0:
        raise ValueError(f"block_seconds 必须为正，实际 {block_seconds}")
    blocks: dict[int, list[float]] = {}
    for stamp, value in stamped:
        blocks.setdefault(stamp // block_seconds, []).append(value)
    keys = sorted(blocks)
    sums = np.asarray(
        [float(np.sum(blocks[key])) for key in keys], dtype=np.float64
    )
    counts = np.asarray(
        [float(len(blocks[key])) for key in keys], dtype=np.float64
    )
    if counts.sum() <= 0.0:
        return (0.0, 0.0)
    if len(keys) < 2:
        value = float(sums.sum() / counts.sum())
        return (value, value)
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    for repeat in range(n_boot):
        picked = rng.integers(0, len(keys), len(keys))
        draws[repeat] = float(sums[picked].sum() / counts[picked].sum())
    alpha = (1.0 - confidence) / 2.0
    low, high = np.quantile(draws, [alpha, 1.0 - alpha])
    return (float(low), float(high))


def permutation_p(
    values: Sequence[float],
    treated: Sequence[bool],
    strata: Sequence[tuple[str, int]],
    *,
    n_perm: int = 2000,
    seed: int = 0,
) -> float:
    """层内重排“是否属于本格”的单侧 p：值越大越支持本格。

    只保留两条臂都非空的层；没有可用层时返回 1.0，宁可杀错也不放宽。
    """
    if not (len(values) == len(treated) == len(strata)):
        raise ValueError(
            "values / treated / strata 长度必须一致："
            f"{len(values)} / {len(treated)} / {len(strata)}"
        )
    if n_perm < 1:
        raise ValueError(f"n_perm 必须 >= 1，实际 {n_perm}")
    grouped: dict[tuple[str, int], tuple[list[float], list[bool]]] = {}
    for value, is_treated, key in zip(values, treated, strata, strict=True):
        group_values, group_treated = grouped.setdefault(key, ([], []))
        group_values.append(float(value))
        group_treated.append(bool(is_treated))
    prepared: list[tuple[NDArray[np.float64], NDArray[np.bool_], int]] = []
    for group_values, group_treated in grouped.values():
        outcomes = np.asarray(group_values, dtype=np.float64)
        mask = np.asarray(group_treated, dtype=np.bool_)
        count = int(mask.sum())
        if 0 < count < outcomes.size:
            prepared.append((outcomes, mask, count))
    if not prepared:
        return 1.0

    observed = _stratum_diff(prepared)
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(n_perm):
        sum_t = 0.0
        n_t = 0
        sum_c = 0.0
        n_c = 0
        for outcomes, _mask, count in prepared:
            picked = rng.choice(outcomes.size, size=count, replace=False)
            sum_t += float(outcomes[picked].sum())
            n_t += count
            sum_c += float(outcomes.sum()) - float(outcomes[picked].sum())
            n_c += outcomes.size - count
        if (sum_t / n_t - sum_c / n_c) >= observed - 1e-12:
            hits += 1
    return (1 + hits) / (1 + n_perm)


def _stratum_diff(
    prepared: Sequence[tuple[NDArray[np.float64], NDArray[np.bool_], int]],
) -> float:
    sum_t = 0.0
    n_t = 0
    sum_c = 0.0
    n_c = 0
    for outcomes, mask, count in prepared:
        sum_t += float(outcomes[mask].sum())
        n_t += count
        sum_c += float(outcomes[~mask].sum())
        n_c += outcomes.size - count
    if n_t == 0 or n_c == 0:
        return 0.0
    return sum_t / n_t - sum_c / n_c


def verdict_for(
    *,
    n: int,
    mean: float,
    ci_low: float,
    excess_low: float,
    p_adj: float | None,
    min_n: int = MIN_N,
    sesoi: float = SESOI,
    alpha: float = ALPHA,
) -> tuple[CellState, str]:
    """六条存活条件；任一失败即杀死，样本不足单列。"""
    if n < min_n:
        return CellState.INSUFFICIENT, f"n={n} < {min_n}"
    if mean <= 0.0:
        return CellState.KILLED, f"mean={mean:+.3f} <= 0"
    if ci_low <= 0.0:
        return CellState.KILLED, f"block CI low={ci_low:+.3f} <= 0"
    if excess_low <= 0.0:
        return CellState.KILLED, f"excess CI low={excess_low:+.3f} <= 0"
    if p_adj is None or p_adj >= alpha:
        value = "None" if p_adj is None else f"{p_adj:.4f}"
        return CellState.KILLED, f"p_adj={value} >= {alpha}"
    if mean < sesoi:
        return CellState.KILLED, f"mean={mean:+.3f} < SESOI {sesoi:+.2f}R"
    return CellState.SURVIVES, "六条全过；只是线索，必须另立预注册"


@dataclass(frozen=True, slots=True)
class CellRow:
    """一个格子的完整结果。"""

    cell: FactCell
    n: int
    mean: float
    ci_low: float
    ci_high: float
    control_n: int
    control_mean: float
    excess: float
    excess_low: float
    excess_high: float
    base_n: int
    base_mean: float
    p_raw: float | None
    p_adj: float | None
    state: CellState
    reason: str


@dataclass(frozen=True, slots=True)
class Report:
    """atlas 的完整产物。"""

    rows: tuple[CellRow, ...]
    n_events: int
    n_symbols: int
    data_start: str
    data_end: str
    generated_at: str
    n_level_breaks: int = 0

    @property
    def survivors(self) -> tuple[CellRow, ...]:
        return tuple(
            row for row in self.rows if row.state is CellState.SURVIVES
        )

    @property
    def killed(self) -> int:
        return sum(1 for row in self.rows if row.state is CellState.KILLED)

    @property
    def insufficient(self) -> int:
        return sum(
            1 for row in self.rows if row.state is CellState.INSUFFICIENT
        )
