"""L4.6 as-of 回放审计。

用“全历史输入 + 污染未来”验证快照没有读取未来数据：

1. 在完整行情上计算指标/折点/形态，但 ``settled_index = as_of_index``；
2. 构造快照；
3. 把 ``as_of_index`` 之后的 K 线替换成极端值，重复 1–2；
4. 两次快照的 ``snapshot_to_dict`` 必须完全相等。

审计必须走全历史输入路径，不能只截断行情重算——后者会把泄漏藏在输入切片里。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import cast

import numpy as np
from pandas import DataFrame

from .snapshot import (
    DEFAULT_SNAPSHOT_SPEC,
    MarketSnapshot,
    SnapshotSpec,
    build_snapshot,
    prepare_inputs,
    snapshot_to_dict,
)

SnapshotFactory = Callable[[DataFrame, int], MarketSnapshot]


def poison_future(df: DataFrame, as_of_index: int) -> DataFrame:
    """复制行情，并把 ``as_of_index`` 之后的 OHLCV 改成极端值。

    只改未来行；as-of 之前的数据必须逐字段不变。极端值足够大，任何依赖未来
    价格、未来折点或未来形态的实现都会在快照里留下差异。
    """
    n = len(df)
    if not 0 <= as_of_index < n:
        raise ValueError(f"as_of_index={as_of_index} 越界（行情长度 {n}）")
    if as_of_index + 1 >= n:
        return df.copy()

    poisoned = df.copy()
    future = poisoned.iloc[as_of_index + 1 :]
    close = future["close"].to_numpy(dtype=np.float64)
    base = np.where(close > 0.0, close, 1.0)

    poisoned.loc[future.index, "high"] = base * 100.0
    poisoned.loc[future.index, "low"] = base / 100.0
    poisoned.loc[future.index, "close"] = base * 10.0
    if "open" in poisoned.columns:
        poisoned.loc[future.index, "open"] = base * 10.0
    if "volume" in poisoned.columns:
        poisoned.loc[future.index, "volume"] = (
            future["volume"].to_numpy(dtype=np.float64) * 1000.0 + 1.0
        )
    return poisoned


def assert_asof_invariance(
    df: DataFrame,
    symbol: str,
    interval: str,
    *,
    indices: Sequence[int],
    spec: SnapshotSpec = DEFAULT_SNAPSHOT_SPEC,
    atr_multiple: float = 1.0,
    period: int = 8,
    ema_period: int = 200,
    snapshot_at: SnapshotFactory | None = None,
) -> None:
    """逐个采样点验证未来污染不改变快照。

    Parameters
    ----------
    df : DataFrame
        完整行情；必须包含 ``high, low, close, volume``。
    symbol, interval : str
        写入快照标识。
    indices : Sequence[int]
        要审计的 as-of 下标；空序列是合法的 no-op。
    spec : SnapshotSpec, optional
        快照口径。
    atr_multiple, period, ema_period : optional
        指标口径。
    snapshot_at : Callable[[DataFrame, int], MarketSnapshot], optional
        自定义快照工厂，主要用于测试审计本身；缺省走全历史输入路径。

    Raises
    ------
    ValueError
        采样下标越界。
    AssertionError
        某个下标在污染前后快照不一致，即存在未来函数。
    """
    def default_factory(frame: DataFrame, index: int) -> MarketSnapshot:
        return _full_history_snapshot(
            frame,
            symbol,
            interval,
            as_of_index=index,
            spec=spec,
            atr_multiple=atr_multiple,
            period=period,
            ema_period=ema_period,
        )

    factory: SnapshotFactory = (
        default_factory if snapshot_at is None else snapshot_at
    )

    for index in indices:
        if not 0 <= index < len(df):
            raise ValueError(f"index={index} 越界（行情长度 {len(df)}）")
        before = snapshot_to_dict(factory(df, index))
        after = snapshot_to_dict(factory(poison_future(df, index), index))
        if before != after:
            raise AssertionError(
                f"as-of 泄漏 @ index={index}: {_first_diff(before, after)}"
            )


def _full_history_snapshot(
    df: DataFrame,
    symbol: str,
    interval: str,
    *,
    as_of_index: int,
    spec: SnapshotSpec,
    atr_multiple: float,
    period: int,
    ema_period: int,
) -> MarketSnapshot:
    """在完整行情上算输入，但只用 ``as_of_index`` 构造快照。"""
    inputs = prepare_inputs(
        df,
        settled_index=as_of_index,
        atr_multiple=atr_multiple,
        period=period,
        ema_period=ema_period,
    )
    return build_snapshot(
        inputs,
        symbol=symbol,
        interval=interval,
        as_of_index=as_of_index,
        spec=spec,
    )


def _first_diff(expected: object, actual: object, path: str = "root") -> str:
    if type(expected) is not type(actual):
        return f"{path}: 类型 {type(expected).__name__} != {type(actual).__name__}"
    if isinstance(expected, dict) and isinstance(actual, dict):
        expected_raw = cast(dict[object, object], expected)
        actual_raw = cast(dict[object, object], actual)
        expected_map = {str(key): value for key, value in expected_raw.items()}
        actual_map = {str(key): value for key, value in actual_raw.items()}
        expected_keys = set(expected_map)
        actual_keys = set(actual_map)
        if expected_keys != actual_keys:
            missing = sorted(expected_keys - actual_keys)
            extra = sorted(actual_keys - expected_keys)
            return f"{path}: 键缺失={missing} 多余={extra}"
        for key in sorted(expected_map):
            if expected_map[key] != actual_map[key]:
                return _first_diff(
                    expected_map[key],
                    actual_map[key],
                    f"{path}.{key}",
                )
        return path
    if isinstance(expected, list) and isinstance(actual, list):
        left_list = list(cast(list[object], expected))
        right_list = list(cast(list[object], actual))
        if len(left_list) != len(right_list):
            return f"{path}: 长度 {len(left_list)} != {len(right_list)}"
        for index, (left, right) in enumerate(
            zip(left_list, right_list, strict=True)
        ):
            if left != right:
                return _first_diff(left, right, f"{path}[{index}]")
        return path
    if expected != actual:
        return f"{path}: {expected!r} != {actual!r}"
    return path
