"""L4.10 逐根回放·市场视图：某一根收盘时能看到什么。

`ReplaySession` 对整段行情只做一次 `prepare_inputs`，之后每一帧只是 `build_snapshot` 的
可见性过滤；这与「把行情物理截断到第 i 根再算」逐位一致（由测试守门），但快两个数量级。
时间轴是 numpy 数组，`seek` 用它把时间戳映射成下标——切周期时各周期 parquet 独立，
只能按时间对齐，不能按下标。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..analysis.snapshot import (
    DEFAULT_PATTERN_SPEC,
    DEFAULT_SNAPSHOT_SPEC,
    MarketSnapshot,
    SnapshotSpec,
    bar_times,
    build_snapshot,
    prepare_inputs,
)


@dataclass(frozen=True, slots=True)
class ReplayFrame:
    """回放中的一帧：第 ``index`` 根收盘时的市场快照。"""

    index: int
    time: int
    snapshot: MarketSnapshot


class ReplaySession:
    """市场视图：`frame(i)` 回答「第 i 根收盘时看到什么」。

    最后一根 K 线视为未收盘，不参与回放，因此 ``length = len(df) - 1``（单根行情为 1）。
    只能按整数下标取帧；回退/重放靠再次取帧（LRU 缓存），没有可变状态。
    """

    __slots__ = ("_build", "_inputs", "_interval", "_length", "_spec", "_symbol", "_times")

    def __init__(
        self,
        df: DataFrame,
        *,
        symbol: str,
        interval: str,
        atr_multiple: float = 1.0,
        period: int = 8,
        ema_period: int = 200,
        pattern_min_score: float = DEFAULT_PATTERN_SPEC.min_score,
        spec: SnapshotSpec = DEFAULT_SNAPSHOT_SPEC,
        cache_size: int = 64,
    ) -> None:
        """
        Raises
        ------
        ValueError
            行情为空、没有时间轴（``time`` / ``datetime`` 列）、时间轴乱序或 ``cache_size`` 为负。
        """
        n = len(df)
        if n == 0:
            raise ValueError("行情为空")
        if cache_size < 0:
            raise ValueError(f"cache_size={cache_size} 不能为负")
        axis = bar_times(df)
        if axis is None:
            raise ValueError("回放需要时间轴：行情缺少 time 或 datetime 列")

        settled_index = n - 2 if n >= 2 else 0
        times = axis[: settled_index + 1]
        if times.size > 1 and bool(np.any(np.diff(times) < 0)):
            raise ValueError("时间轴必须非递减")
        times.setflags(write=False)

        self._inputs = prepare_inputs(
            df,
            settled_index=settled_index,
            atr_multiple=atr_multiple,
            period=period,
            ema_period=ema_period,
            pattern_min_score=pattern_min_score,
        )
        self._symbol = symbol
        self._interval = interval
        self._spec = spec
        self._length = settled_index + 1
        self._times = times
        self._build: Callable[[int], ReplayFrame] = lru_cache(maxsize=cache_size)(self._compute)

    @property
    def length(self) -> int:
        """可回放的根数（不含最后一根未收盘 K 线）。"""
        return self._length

    @property
    def times(self) -> NDArray[np.int64]:
        """可回放范围的时间轴（UTC 秒，只读）。"""
        return self._times

    def frame(self, index: int) -> ReplayFrame:
        """第 ``index`` 根收盘时的市场快照；越界抛 ``ValueError``。"""
        if not 0 <= index < self._length:
            raise ValueError(f"index={index} 越界（可回放 {self._length} 根）")
        return self._build(index)

    def seek(self, timestamp: int) -> int:
        """把时间戳映射为「开盘时间不晚于它的最后一根」的下标，两端夹到可回放范围。"""
        position = int(np.searchsorted(self._times, timestamp, side="right")) - 1
        return min(max(position, 0), self._length - 1)

    def _compute(self, index: int) -> ReplayFrame:
        snapshot = build_snapshot(
            self._inputs,
            symbol=self._symbol,
            interval=self._interval,
            as_of_index=index,
            spec=self._spec,
        )
        return ReplayFrame(index=index, time=int(self._times[index]), snapshot=snapshot)
