"""L4.0 统计层：分布、bootstrap 置信区间、lift、置换检验。

只接受**已过滤**的 `r_net` 序列（已入场、已平仓），不感知 Episode 与模式。
纯函数：同样的输入与 seed 必须给出同样的输出。

口径见 `.memory/04-evaluation.md` 第七、八节。
"""

from __future__ import annotations

import math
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


def wilson_interval(
    successes: int,
    total: int,
    z: float = 1.96,
) -> tuple[float, float] | None:
    """Wilson 比例置信区间；`total=0` 返回 None。"""
    if total < 0:
        raise ValueError("total 不能为负")
    if successes < 0 or successes > total:
        raise ValueError("successes 必须在 [0, total] 内")
    if total == 0:
        return None
    proportion = successes / total
    denominator = 1.0 + z * z / total
    center = (proportion + z * z / (2.0 * total)) / denominator
    half = (
        z
        * math.sqrt(
            proportion * (1.0 - proportion) / total
            + z * z / (4.0 * total * total)
        )
        / denominator
    )
    return (max(0.0, center - half), min(1.0, center + half))


def block_bootstrap_mean_draws(
    stamped: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int,
    seed: int,
) -> NDArray[np.float64] | None:
    """按时间块重采样的均值分布；空输入或只有一个块时返回 None。

    同一时间块内的样本同进同出，每块先汇总成 `(sum, count)`，抽样时按
    块和 / 块计数重算总体均值。固定 seed 时输出可复现。
    """
    if block_seconds <= 0:
        raise ValueError(f"block_seconds 必须为正，实际 {block_seconds}")
    if not stamped:
        return None
    blocks: dict[int, list[float]] = {}
    for stamp, value in stamped:
        blocks.setdefault(stamp // block_seconds, []).append(value)
    keys = sorted(blocks)
    if len(keys) < 2:
        return None
    sums = np.asarray(
        [float(np.sum(blocks[key])) for key in keys], dtype=np.float64
    )
    counts = np.asarray(
        [float(len(blocks[key])) for key in keys], dtype=np.float64
    )
    if counts.sum() <= 0.0:
        return None
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot, dtype=np.float64)
    for repeat in range(n_boot):
        picked = rng.integers(0, len(keys), len(keys))
        draws[repeat] = float(sums[picked].sum() / counts[picked].sum())
    return draws


def block_bootstrap_ci(
    stamped: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int = 2000,
    seed: int = 0,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """按时间块重采样的均值置信区间；单块或空输入返回退化区间。"""
    if not stamped:
        return (0.0, 0.0)
    draws = block_bootstrap_mean_draws(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    if draws is None:
        value = float(np.mean([value for _, value in stamped]))
        return (value, value)
    alpha = (1.0 - confidence) / 2.0
    low, high = np.quantile(draws, [alpha, 1.0 - alpha])
    return (float(low), float(high))


def block_bootstrap_p(
    stamped: Sequence[tuple[int, float]],
    *,
    block_seconds: int,
    n_boot: int = 2000,
    seed: int = 0,
) -> float:
    """单侧 p 值：块重采样均值 ≤ 0 的比例；样本不足时保守返回 1.0。"""
    draws = block_bootstrap_mean_draws(
        stamped, block_seconds=block_seconds, n_boot=n_boot, seed=seed
    )
    if draws is None:
        return 1.0
    return float((draws <= 0.0).mean())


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
