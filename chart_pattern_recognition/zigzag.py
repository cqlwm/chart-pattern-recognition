"""基于 AlphaTrend 趋势段的 zigzag 折点。

AlphaTrend 的 `trend` 是带符号累积计数：符号即方向，`is_breakout` 标记每段方向的
第一根 K 线。因此 `trend` 的极大同号区间天然构成严格交替的趋势段：
空头段 → 多头段 → 空头段 …… 取每段的价格极值并按段序连接，即得高低交替的
zigzag 折线。

口径（详见 `.memory/02-domain-model.md`）：

- 段区间为 `[start_k, start_{k+1} - 1]`：含段首突破根，不含下一段突破根。
- 空头段取段内 `low` 最低点，多头段取段内 `high` 最高点；并列取最早一根。
- 折点位置为极值 K 线，价格即该根 `low` / `high`（不取 close）。
- 折点的**可知时刻**是下一段的突破根，记在 `confirm_index`；末折点尚不可知，为 None。
- 最后一段尚未闭合，输出 `confirmed=False` 的临时折点，可能随新 K 线移动；
  其余折点一经产出不再改变（无重绘）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

from .alpha_trend_indicator_v2 import alpha_trend_indicator

_high = "high"
_low = "low"
_trend = "trend"
_is_breakout = "is_breakout"
_datetime = "datetime"
_zigzag = "zigzag"


class PivotKind(IntEnum):
    """折点类型，取值与 trend 的符号一致。"""

    LOW = -1
    HIGH = 1


@dataclass(frozen=True, slots=True)
class ZigzagPivot:
    """一个 zigzag 折点（值对象）。

    Attributes
    ----------
    index : int
        极值所在 K 线的位置（0-based，相对输入序列），不是 DataFrame 的标签。
    datetime : pd.Timestamp | None
        极值 K 线时间；输入无 `datetime` 列时为 None。
    price : float
        极值价格：空头段为 `low`，多头段为 `high`。
    kind : PivotKind
        折点类型，LOW（空头段低点）/ HIGH（多头段高点）。
    confirmed : bool
        该段是否已闭合。False 表示最后一段尚未出现下一段突破根，折点可能变化。
    confirm_index : int | None
        该折点**可知**的 K 线位置，即下一段的突破根。未闭合时为 None。
        任何"当时能看到什么"的判断必须用它，不能用 `index`。
    """

    index: int
    datetime: pd.Timestamp | None
    price: float
    kind: PivotKind
    confirmed: bool
    confirm_index: int | None


@dataclass(slots=True)
class ZigzagResult:
    """zigzag 计算结果。

    Attributes
    ----------
    df : DataFrame
        AlphaTrend 指标列的副本，额外包含 `zigzag` 折线列（折点处为价格，其余 NaN）。
    pivots : list[ZigzagPivot]
        按时间顺序排列的折点，相邻折点构成一条腿。
    """

    df: DataFrame
    pivots: list[ZigzagPivot]


def build_zigzag(
    high: ArrayLike,
    low: ArrayLike,
    trend: ArrayLike,
    is_breakout: ArrayLike,
    datetimes: Sequence[pd.Timestamp] | None = None,
) -> list[ZigzagPivot]:
    """由 AlphaTrend 的方向状态构造 zigzag 折点。

    Parameters
    ----------
    high : ArrayLike
        最高价序列。
    low : ArrayLike
        最低价序列。
    trend : ArrayLike
        AlphaTrend 累积计数，符号为方向；0 / NaN 视为无方向（warmup）。
    is_breakout : ArrayLike
        方向段第一根的布尔掩码，为 True 且 `trend != 0` 的位置作为段首。
    datetimes : Sequence[Timestamp], optional
        与行情等长的时间序列，仅用于填充折点时间戳。

    Returns
    -------
    list[ZigzagPivot]
        按时间顺序排列的折点；空输入或无有效段时为空列表。

    Raises
    ------
    ValueError
        四个行情序列长度不一致，或 `datetimes` 长度不一致。
    """
    high_arr = np.asarray(high, dtype=np.float64)
    low_arr = np.asarray(low, dtype=np.float64)
    breakout_arr = np.asarray(is_breakout, dtype=np.bool_)
    trend_sign = _trend_sign(trend)

    n = high_arr.shape[0]
    if (
        low_arr.shape[0] != n
        or trend_sign.shape[0] != n
        or breakout_arr.shape[0] != n
    ):
        raise ValueError("high/low/trend/is_breakout 长度必须一致")
    if datetimes is not None and len(datetimes) != n:
        raise ValueError("datetimes 与行情序列长度必须一致")

    starts = [
        i for i in range(n) if bool(breakout_arr[i]) and int(trend_sign[i]) != 0
    ]

    pivots: list[ZigzagPivot] = []
    for k, start in enumerate(starts):
        confirmed = k + 1 < len(starts)
        end = starts[k + 1] - 1 if confirmed else n - 1

        if trend_sign[start] < 0:
            offset = int(np.argmin(low_arr[start : end + 1]))
            kind = PivotKind.LOW
            price = float(low_arr[start + offset])
        else:
            offset = int(np.argmax(high_arr[start : end + 1]))
            kind = PivotKind.HIGH
            price = float(high_arr[start + offset])

        index = start + offset
        pivots.append(
            ZigzagPivot(
                index=index,
                datetime=datetimes[index] if datetimes is not None else None,
                price=price,
                kind=kind,
                confirmed=confirmed,
                confirm_index=starts[k + 1] if confirmed else None,
            )
        )

    return pivots


def zigzag_indicator(
    df: DataFrame,
    atr_multiple: float = 1.0,
    period: int = 8,
) -> ZigzagResult:
    """计算 AlphaTrend 并输出 zigzag 折点与折线列。

    Parameters
    ----------
    df : DataFrame
        必须包含 `high, low, close, volume` 列；可选 `datetime` 列用于折点时间戳。
    atr_multiple : float, optional
        透传给 AlphaTrend 的 ATR 倍数，默认 1.0。
    period : int, optional
        透传给 AlphaTrend 的 ATR/MFI 周期，默认 8。

    Returns
    -------
    ZigzagResult
        `df` 为入参副本（含 AlphaTrend 全部指标列与 `zigzag` 折线列），
        `pivots` 为折点列表。入参 DataFrame 不会被修改。
    """
    enriched = alpha_trend_indicator(df, atr_multiple=atr_multiple, period=period)

    datetimes: list[pd.Timestamp] | None = None
    if _datetime in enriched.columns:
        datetimes = [pd.Timestamp(value) for value in enriched[_datetime]]

    pivots = build_zigzag(
        high=enriched[_high],
        low=enriched[_low],
        trend=enriched[_trend],
        is_breakout=enriched[_is_breakout],
        datetimes=datetimes,
    )

    line = np.full(len(enriched), np.nan, dtype=np.float64)
    for pivot in pivots:
        line[pivot.index] = pivot.price
    enriched[_zigzag] = line

    return ZigzagResult(df=enriched, pivots=pivots)


def _trend_sign(trend: ArrayLike) -> NDArray[np.float64]:
    """把 trend 归一为 -1 / 0 / +1，NaN 视为 0（无方向）。"""
    signs = np.sign(np.asarray(trend, dtype=np.float64))
    return np.where(np.isnan(signs), 0.0, signs)
