"""L0.2 衍生品 parquet 存储：按市场/指标/品种/周期隔离，增量合并与缺口统计。

路径 `.data/derivatives/{market}/{metric}/{symbol}_{period}.parquet`；
写入使用临时文件 + `replace` 原子替换；文件缺失或损坏按空表处理。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pandas as pd
from pandas import DataFrame

from ..core.instruments import Market
from ..core.intervals import interval_seconds
from .contracts import METRIC_SPECS, Metric, MetricSpec, empty_metric_frame
from .frames import merge_metric_frames

DEFAULT_DATA_DIR = Path(".data/derivatives")


class DerivativeStore:
    """一个 `(market, metric, symbol, period)` 对应一个 parquet 文件。"""

    def __init__(self, root: Path = DEFAULT_DATA_DIR) -> None:
        self.root = root

    def path(
        self,
        metric: Metric,
        symbol: str,
        period: str,
        *,
        market: Market = Market.USDM,
    ) -> Path:
        if not symbol.isalnum():
            raise ValueError(f"symbol 只能包含字母和数字：{symbol!r}")
        interval_seconds(period)
        return self.root / market.value / metric.value / f"{symbol}_{period}.parquet"

    def read(
        self,
        metric: Metric,
        symbol: str,
        period: str,
        *,
        market: Market = Market.USDM,
    ) -> DataFrame:
        spec = METRIC_SPECS[metric]
        path = self.path(metric, symbol, period, market=market)
        if not path.exists():
            return empty_metric_frame(spec)
        try:
            frame = pd.read_parquet(path)
        except (OSError, ValueError):
            return empty_metric_frame(spec)
        return merge_metric_frames(spec, [frame])

    def write(
        self,
        metric: Metric,
        symbol: str,
        period: str,
        frame: DataFrame,
        *,
        market: Market = Market.USDM,
    ) -> None:
        spec = METRIC_SPECS[metric]
        merged = merge_metric_frames(spec, [frame])
        if merged.empty:
            return

        path = self.path(metric, symbol, period, market=market)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".parquet.tmp")
        merged.to_parquet(temp, index=False)
        temp.replace(path)


def merge_frames(spec: MetricSpec, frames: Sequence[DataFrame]) -> DataFrame:
    """`merge_metric_frames` 的公开别名，供测试与调用方使用。"""
    return merge_metric_frames(spec, frames)


def missing_bars(frame: DataFrame, period: str) -> int:
    """首末时间之间缺失的周期数；不足两行返回 0。"""
    if len(frame) < 2:
        return 0
    step = interval_seconds(period)
    times = frame["time"].astype("int64").drop_duplicates().sort_values().to_numpy()
    expected = (int(times[-1]) - int(times[0])) // step + 1
    return max(0, expected - int(times.size))
