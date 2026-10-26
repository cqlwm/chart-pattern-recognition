"""L4.0 统计层：分布、bootstrap 置信区间、lift、置换检验。

只接受**已过滤**的 `r_net` 序列（已入场、已平仓），不感知 Episode 与模式。
纯函数：同样的输入与 seed 必须给出同样的输出。

口径见 `.memory/04-evaluation.md` 第七、八节。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class StatsConfig:
    """统计参数。

    Attributes
    ----------
    block_size : int
        circular block bootstrap 的块长，以**样本**计。Episode 天然非重叠，默认 1；
        怀疑相邻样本序列相关时调大。
    n_boot : int
        重采样次数。
    n_perm : int
        置换检验次数。
    seed : int
        随机种子，保证结果可复现。
    min_samples : int
        低于该样本量只报"样本不足"，不下结论。
    """

    block_size: int = 1
    n_boot: int = 2000
    n_perm: int = 2000
    seed: int = 0
    min_samples: int = 30


DEFAULT_STATS_CONFIG = StatsConfig()


@dataclass(frozen=True, slots=True)
class Distribution:
    """一组 R 倍数的摘要。"""

    n: int
    mean: float
    median: float
    win_rate: float
    ci_low: float
    ci_high: float


@dataclass(frozen=True, slots=True)
class LiftReport:
    """形态组相对基线的增量。

    `sufficient=False` 时 `lift` 与 `p_value` 只作参考，不得作为结论。
    """

    pattern: Distribution
    baseline: Distribution
    lift: float
    p_value: float
    sufficient: bool


def summarize(
    values: Sequence[float],
    config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> Distribution:
    """计算均值、中位数、胜率与 95% 置信区间。

    Raises
    ------
    ValueError
        样本为空或含非有限值。
    """
    return _summarize_array(_as_array(values, "样本"), config)


def compare(
    pattern: Sequence[float],
    baseline: Sequence[float],
    config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> LiftReport:
    """形态组 vs 基线组：lift = 均值之差，p 值用置换检验。

    Raises
    ------
    ValueError
        任一组为空或含非有限值。
    """
    pattern_arr = _as_array(pattern, "形态样本")
    baseline_arr = _as_array(baseline, "基线样本")

    pattern_dist = _summarize_array(pattern_arr, config)
    baseline_dist = _summarize_array(baseline_arr, config)

    return LiftReport(
        pattern=pattern_dist,
        baseline=baseline_dist,
        lift=pattern_dist.mean - baseline_dist.mean,
        p_value=_permutation_p(pattern_arr, baseline_arr, config),
        sufficient=(
            min(pattern_dist.n, baseline_dist.n) >= config.min_samples
        ),
    )


def _summarize_array(
    arr: NDArray[np.float64],
    config: StatsConfig,
) -> Distribution:
    ci_low, ci_high = _bootstrap_ci(arr, config)

    return Distribution(
        n=int(arr.size),
        mean=float(arr.mean()),
        median=float(np.median(arr)),
        win_rate=float(np.count_nonzero(arr > 0) / arr.size),
        ci_low=ci_low,
        ci_high=ci_high,
    )


def _as_array(values: Sequence[float], name: str) -> NDArray[np.float64]:
    arr = np.asarray(values, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        raise ValueError(f"{name}不能为空")
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"{name}含非有限值，需先清洗")
    return arr


def _bootstrap_ci(
    arr: NDArray[np.float64],
    config: StatsConfig,
) -> tuple[float, float]:
    """circular block bootstrap 的 2.5% / 97.5% 分位。"""
    n = int(arr.size)
    if n == 1:
        value = float(arr[0])
        return value, value

    rng = np.random.default_rng(config.seed)
    block = min(max(config.block_size, 1), n)
    n_blocks = -(-n // block)

    starts = rng.integers(0, n, size=(config.n_boot, n_blocks))
    offsets = np.arange(block)
    indices = (starts[:, :, None] + offsets) % n
    indices = indices.reshape(config.n_boot, -1)[:, :n]

    means = arr[indices].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def _permutation_p(
    pattern: NDArray[np.float64],
    baseline: NDArray[np.float64],
    config: StatsConfig,
) -> float:
    """两组均值差的双侧置换检验。"""
    pooled = np.concatenate([pattern, baseline])
    observed = abs(float(pattern.mean()) - float(baseline.mean()))
    n_pattern = int(pattern.size)

    rng = np.random.default_rng(config.seed + 1)
    hits = 0
    for _ in range(config.n_perm):
        permuted = rng.permutation(pooled)
        diff = abs(float(permuted[:n_pattern].mean()) - float(permuted[n_pattern:].mean()))
        if diff >= observed - 1e-12:
            hits += 1

    return (hits + 1) / (config.n_perm + 1)
