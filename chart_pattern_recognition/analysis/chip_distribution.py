"""近似筹码分布：成交量按价格区间分配 + 固定半衰期衰减。

加密永续/现货没有流通股本历史，算不出真实换手率；本模块用固定半衰期
替代换手衰减，把每根 K 线的成交量按三角分布（峰值在 (H+L+C)/3，均值
与 平均成本 同源）分配到对数价格格子上，逐根递推：

    chips[t] = chips[t-1] * decay + volume[t] * bar_dist[t]
    decay = 0.5 ** (1 / half_life_bars)

只使用 `<= index` 的 K 线，天然满足 `known_at` 因果要求。
`volume_profile` 是同一分配方式的无衰减静态版本，供逐笔筹码（`leg_chips`）复用。
`version = "chip-distribution-v1"` 之后不得原地调参；输出只做描述/展示，
不是交易信号，也不进 evidence。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, isfinite, log

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = [
    "DEFAULT_CHIP_SPEC",
    "ChipBin",
    "ChipPeak",
    "ChipSnapshot",
    "ChipSpec",
    "VolumeProfile",
    "chip_distribution",
    "volume_profile",
]


@dataclass(frozen=True, slots=True)
class ChipSpec:
    """筹码分布口径；`chip-distribution-v1` 之后不得原地调参。"""

    version: str = "chip-distribution-v1"
    lookback_bars: int = 2160
    half_life_bars: int = 540
    n_bins: int = 160
    peak_cluster_ratio: float = 0.35
    peak_min_share: float = 0.02
    range_mass: float = 0.90

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.lookback_bars < 1:
            raise ValueError("lookback_bars 必须 >= 1")
        if self.half_life_bars < 1:
            raise ValueError("half_life_bars 必须 >= 1")
        if self.n_bins < 2:
            raise ValueError("n_bins 必须 >= 2")
        if (
            not isfinite(self.peak_cluster_ratio)
            or not 0.0 < self.peak_cluster_ratio <= 1.0
        ):
            raise ValueError("peak_cluster_ratio 必须在 (0, 1]")
        if not isfinite(self.peak_min_share) or not 0.0 < self.peak_min_share <= 1.0:
            raise ValueError("peak_min_share 必须在 (0, 1]")
        if not isfinite(self.range_mass) or not 0.0 < self.range_mass < 1.0:
            raise ValueError("range_mass 必须在 (0, 1)")


DEFAULT_CHIP_SPEC = ChipSpec()


@dataclass(frozen=True, slots=True)
class ChipBin:
    """一个价格格子及其归一化后的筹码占比。"""

    low: float
    high: float
    center: float
    weight: float


@dataclass(frozen=True, slots=True)
class ChipPeak:
    """筹码密集区（峰区）：高密度连通格子的加权均价、价格范围与占比。"""

    price: float
    low: float
    high: float
    share: float


@dataclass(frozen=True, slots=True)
class ChipSnapshot:
    """某根 K 线收盘后的筹码分布快照（只依赖 `<= index` 的 K 线）。"""

    close: float
    average_cost: float
    poc: float
    poc_share: float
    peaks: tuple[ChipPeak, ...]
    range_low: float
    range_high: float
    concentration: float
    profit_ratio: float
    bins: tuple[ChipBin, ...]


@dataclass(frozen=True, slots=True)
class VolumeProfile:
    """一组 K 线的静态成交量-价格分布（无时间衰减，归一化权重）。"""

    total_volume: float
    average_cost: float
    poc: float
    poc_share: float
    peaks: tuple[ChipPeak, ...]
    bins: tuple[ChipBin, ...]


def chip_distribution(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    index: int | None = None,
    spec: ChipSpec = DEFAULT_CHIP_SPEC,
) -> ChipSnapshot | None:
    """返回第 `index` 根 K 线收盘后的筹码分布快照；窗口内无成交量时为 None。

    Raises
    ------
    ValueError
        OHLCV 不等长、`index` 越界、窗口内有非有限值、负成交量、
        `high < low` 或非正价格。
    """
    high_arr, low_arr, close_arr, volume_arr = _series(
        high, low, close, volume, allow_empty=False
    )
    size = high_arr.shape[0]
    position = size - 1 if index is None else index
    if not 0 <= position < size:
        raise ValueError("index 越界")

    start = max(0, position - spec.lookback_bars + 1)
    high_w = high_arr[start : position + 1]
    low_w = low_arr[start : position + 1]
    close_w = close_arr[start : position + 1]
    volume_w = volume_arr[start : position + 1]
    _validate_window(high_w, low_w, close_w, volume_w)
    edges, log_edges, centers = _grid(
        float(np.min(low_w)), float(np.max(high_w)), spec.n_bins
    )

    chips = np.zeros(spec.n_bins, dtype=np.float64)
    decay = 0.5 ** (1.0 / spec.half_life_bars)
    for offset in range(high_w.shape[0]):
        chips *= decay
        bar_volume = float(volume_w[offset])
        if bar_volume <= 0.0:
            continue
        masses = _bar_masses(
            edges,
            float(high_w[offset]),
            float(low_w[offset]),
            float(close_w[offset]),
        )
        chips += bar_volume * masses

    total = float(chips.sum())
    if total <= 0.0:
        return None
    weights = chips / total
    cumulative = np.cumsum(weights)
    tail = (1.0 - spec.range_mass) / 2.0
    range_low = _price_at_cumulative(edges, log_edges, cumulative, tail)
    range_high = _price_at_cumulative(edges, log_edges, cumulative, 1.0 - tail)
    poc_index = int(np.argmax(weights))
    peaks = _cluster_peaks(
        edges, centers, weights, spec.peak_cluster_ratio, spec.peak_min_share
    )
    last_close = float(close_w[-1])

    return ChipSnapshot(
        close=last_close,
        average_cost=float(np.dot(weights, centers)),
        poc=float(centers[poc_index]),
        poc_share=float(weights[poc_index]),
        peaks=peaks,
        range_low=range_low,
        range_high=range_high,
        concentration=(range_high - range_low) / (range_high + range_low),
        profit_ratio=_mass_below(log_edges, weights, last_close),
        bins=_bins(edges, centers, weights),
    )


def volume_profile(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    *,
    n_bins: int,
    peak_cluster_ratio: float,
    peak_min_share: float,
) -> VolumeProfile | None:
    """一组 K 线的静态成交量-价格分布；总成交量为 0 时为 None。

    与 `chip_distribution` 共用三角分配与对数价格格子，但不做时间衰减：
    每根 K 线的成交量等权累加（逐笔筹码即"这一笔自己堆出来的筹码"）。
    """
    if n_bins < 2:
        raise ValueError("n_bins 必须 >= 2")
    if not isfinite(peak_cluster_ratio) or not 0.0 < peak_cluster_ratio <= 1.0:
        raise ValueError("peak_cluster_ratio 必须在 (0, 1]")
    if not isfinite(peak_min_share) or not 0.0 < peak_min_share <= 1.0:
        raise ValueError("peak_min_share 必须在 (0, 1]")
    high_arr, low_arr, close_arr, volume_arr = _series(
        high, low, close, volume, allow_empty=False
    )
    _validate_window(high_arr, low_arr, close_arr, volume_arr)
    edges, _, centers = _grid(
        float(np.min(low_arr)), float(np.max(high_arr)), n_bins
    )

    chips = np.zeros(n_bins, dtype=np.float64)
    for offset in range(high_arr.shape[0]):
        bar_volume = float(volume_arr[offset])
        if bar_volume <= 0.0:
            continue
        masses = _bar_masses(
            edges,
            float(high_arr[offset]),
            float(low_arr[offset]),
            float(close_arr[offset]),
        )
        chips += bar_volume * masses
    total = float(chips.sum())
    if total <= 0.0:
        return None
    weights = chips / total
    poc_index = int(np.argmax(weights))
    return VolumeProfile(
        total_volume=total,
        average_cost=float(np.dot(weights, centers)),
        poc=float(centers[poc_index]),
        poc_share=float(weights[poc_index]),
        peaks=_cluster_peaks(
            edges, centers, weights, peak_cluster_ratio, peak_min_share
        ),
        bins=_bins(edges, centers, weights),
    )


def _series(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    volume: ArrayLike,
    *,
    allow_empty: bool,
) -> tuple[
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
]:
    high_arr = _vector(high, "high")
    low_arr = _vector(low, "low")
    close_arr = _vector(close, "close")
    volume_arr = _vector(volume, "volume")
    size = high_arr.shape[0]
    if not (
        low_arr.shape == (size,)
        and close_arr.shape == (size,)
        and volume_arr.shape == (size,)
    ):
        raise ValueError("high / low / close / volume 必须等长")
    if size == 0 and not allow_empty:
        raise ValueError("至少需要一根 K 线")
    return high_arr, low_arr, close_arr, volume_arr


def _vector(values: ArrayLike, name: str) -> NDArray[np.float64]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列")
    return arr


def _validate_window(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    volume: NDArray[np.float64],
) -> None:
    for name, values in (
        ("high", high),
        ("low", low),
        ("close", close),
        ("volume", volume),
    ):
        if not bool(np.all(np.isfinite(values))):
            raise ValueError(f"{name} 窗口内存在非有限值")
    if bool(np.any(volume < 0.0)):
        raise ValueError("volume 不能为负")
    if bool(np.any(high < low)):
        raise ValueError("high 不能小于 low")
    if bool(np.any(low <= 0.0)):
        raise ValueError("价格必须为正")


def _grid(
    price_low: float, price_high: float, n_bins: int
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    # 全窗口同价时保留极小跨度，避免几何网格退化
    upper = max(price_high, price_low * (1.0 + 1e-9))
    edges = np.geomspace(price_low, upper, n_bins + 1)
    centers = np.sqrt(edges[:-1] * edges[1:])
    return edges, np.log(edges), centers


def _bar_masses(
    edges: NDArray[np.float64], bar_high: float, bar_low: float, bar_close: float
) -> NDArray[np.float64]:
    """一根 K 线的成交量在各格子的归一化分配（总质量为 1）。"""
    size = edges.shape[0] - 1
    masses = np.zeros(size, dtype=np.float64)
    if bar_high <= bar_low:
        masses[_locate(edges, bar_low)] = 1.0
        return masses
    typical = min(max((bar_low + bar_high + bar_close) / 3.0, bar_low), bar_high)
    cdf = _triangular_cdf(
        np.clip(edges, bar_low, bar_high), bar_low, bar_high, typical
    )
    return np.maximum(np.diff(cdf), 0.0)


def _locate(edges: NDArray[np.float64], price: float) -> int:
    position = int(np.searchsorted(edges, price, side="right")) - 1
    return min(max(position, 0), edges.shape[0] - 2)


def _triangular_cdf(
    x: NDArray[np.float64], low: float, high: float, mode: float
) -> NDArray[np.float64]:
    """三角分布 CDF，x 已裁剪到 [low, high]。"""
    total = high - low
    left = mode - low
    right = high - mode
    if left <= 0.0:
        return 1.0 - (high - x) ** 2 / (total * right)
    if right <= 0.0:
        return (x - low) ** 2 / (total * left)
    result = np.empty_like(x)
    lower = x <= mode
    result[lower] = (x[lower] - low) ** 2 / (total * left)
    result[~lower] = 1.0 - (high - x[~lower]) ** 2 / (total * right)
    return result


def _price_at_cumulative(
    edges: NDArray[np.float64],
    log_edges: NDArray[np.float64],
    cumulative: NDArray[np.float64],
    quantile: float,
) -> float:
    """按对数价格线性插值取累计权重达到 `quantile` 的价位。"""
    if quantile <= 0.0:
        return float(edges[0])
    if quantile >= 1.0:
        return float(edges[-1])
    index = int(np.searchsorted(cumulative, quantile, side="left"))
    index = min(index, edges.shape[0] - 2)
    previous = float(cumulative[index - 1]) if index > 0 else 0.0
    width = float(cumulative[index]) - previous
    fraction = (quantile - previous) / width if width > 0.0 else 0.0
    log_price = float(log_edges[index]) + fraction * float(
        log_edges[index + 1] - log_edges[index]
    )
    return exp(log_price)


def _mass_below(
    log_edges: NDArray[np.float64], weights: NDArray[np.float64], price: float
) -> float:
    """价格 `price` 以下的筹码占比；格内按对数价格线性分配。"""
    if price <= float(exp(log_edges[0])):
        return 0.0
    if price >= float(exp(log_edges[-1])):
        return 1.0
    index = int(np.searchsorted(log_edges, log(price), side="right")) - 1
    index = min(max(index, 0), weights.shape[0] - 1)
    fraction = (log(price) - float(log_edges[index])) / float(
        log_edges[index + 1] - log_edges[index]
    )
    return float(weights[:index].sum() + weights[index] * fraction)


def _bins(
    edges: NDArray[np.float64],
    centers: NDArray[np.float64],
    weights: NDArray[np.float64],
) -> tuple[ChipBin, ...]:
    return tuple(
        ChipBin(
            low=float(edges[i]),
            high=float(edges[i + 1]),
            center=float(centers[i]),
            weight=float(weights[i]),
        )
        for i in range(weights.shape[0])
    )


def _cluster_peaks(
    edges: NDArray[np.float64],
    centers: NDArray[np.float64],
    weights: NDArray[np.float64],
    ratio: float,
    min_share: float,
) -> tuple[ChipPeak, ...]:
    """把 `weight >= ratio * max(weight)` 的连通格子合并为峰区，按占比降序。

    合并后占比小于 `min_share` 的峰区丢弃（过滤尾部小噪点）。
    """
    peak_weight = float(weights.max())
    if peak_weight <= 0.0:
        return ()
    threshold = ratio * peak_weight
    peaks: list[ChipPeak] = []
    start: int | None = None
    for i in range(weights.shape[0] + 1):
        above = i < weights.shape[0] and float(weights[i]) >= threshold
        if above and start is None:
            start = i
        if not above and start is not None:
            stop = i - 1
            block = weights[start : stop + 1]
            block_share = float(block.sum())
            if block_share >= min_share:
                peaks.append(
                    ChipPeak(
                        price=float(
                            np.dot(block, centers[start : stop + 1]) / block_share
                        ),
                        low=float(edges[start]),
                        high=float(edges[stop + 1]),
                        share=block_share,
                    )
                )
            start = None
    return tuple(sorted(peaks, key=lambda peak: peak.share, reverse=True))