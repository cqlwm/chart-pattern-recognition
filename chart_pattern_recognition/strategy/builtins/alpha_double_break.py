"""策略：AlphaTrend 二次跌破（`alpha_value` 棘轮计数）。

上涨段内收盘第二次跌破 `alpha_value`（且第二次跌破时的 alpha 严格高于上一次计数的
alpha）做空，止损取段内最高 `high`；下跌段镜像做多，止损取段内最低 `low`；
下一次反向 `is_breakout` 收盘平仓。单仓、止损无效时跳过该笔入场、帧末未平仓丢弃。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...alpha_trend_indicator import alpha_trend_indicator
from ..contracts import (
    Barriers,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_ALPHA_COLUMN = "alpha_value"
_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"


@dataclass(frozen=True, slots=True)
class DoubleBreakSelection:
    """二次跌破的选择结果：两个入场掩码与逐 bar 止损价（仅入场根非 NaN）。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    stop: NDArray[np.float64]


def select_double_break_entries(
    *,
    alpha: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    require_favorable: bool = False,
) -> DoubleBreakSelection:
    """段内「第二次跌破/升破」入场与段极值止损。

    段由 `is_breakout` 切分，方向取该根 `trend` 的符号，段起点只重置状态不参与判定。
    段内维护五个量：段极值（多头段最高 high / 空头段最低 low）、段起点锚价（该根收盘）、
    当前是否已在 alpha 另一侧、上一次已计数的 alpha、本段是否已消耗。同一段内连续待在
    alpha 另一侧只算一次事件；只有 alpha 严格抬高（空头侧）/ 严格走低（多头侧）才计为
    下一次。第 2 次即入场并消耗掉本段；第 3 次及以后不再触发。段极值不在入场价正确
    一侧时止损无效，该笔入场作废。

    `require_favorable=True` 时，事件还须收在段起点锚价的有利一侧（多头段 `close > 锚价`，
    空头段 `close <`）；不合格的事件直接丢弃，不占计数、也不更新已计数的 alpha。
    """
    length = close.shape[0]
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)

    direction = 0  # 0=未起段, 1=多头段, -1=空头段
    extreme = np.nan
    origin = np.nan
    counted_alpha = np.nan
    consumed = False
    beyond = False

    for i in range(length):
        if breakout[i]:
            direction = 0 if trend[i] == 0 else (1 if trend[i] > 0 else -1)
            extreme = float(high[i]) if direction > 0 else float(low[i])
            origin = float(close[i])
            counted_alpha = np.nan
            consumed = False
            beyond = False
            continue
        if direction == 0:
            continue

        extreme = (
            max(extreme, float(high[i])) if direction > 0 else min(extreme, float(low[i]))
        )
        if consumed or not np.isfinite(alpha[i]):
            continue
        if direction * (float(close[i]) - float(alpha[i])) >= 0.0:
            beyond = False
            continue
        if beyond:
            continue
        beyond = True

        if require_favorable and direction * (float(close[i]) - origin) <= 0.0:
            continue
        if not np.isfinite(counted_alpha):
            counted_alpha = float(alpha[i])
            continue
        if direction * (float(alpha[i]) - counted_alpha) <= 0.0:
            continue

        counted_alpha = float(alpha[i])
        consumed = True
        if direction * (extreme - float(close[i])) > 0.0:
            stop[i] = extreme
            if direction > 0:
                entry_short[i] = True
            else:
                entry_long[i] = True

    return DoubleBreakSelection(
        entry_long=entry_long, entry_short=entry_short, stop=stop
    )


class AlphaDoubleBreak:
    """AlphaTrend 二次跌破策略。"""

    id: str = "alpha_double_break"
    name: str = "AlphaTrend 二次跌破"
    description: str = (
        "上涨段第二次跌破 alpha 做空、下跌段第二次升破做多（要求 alpha 棘轮同向推进）；"
        "止损取段内极值，反向突破平仓；单仓。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-double-break"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    require_favorable: bool = False
    params: tuple[ParamSpec, ...] = (
        ParamSpec(
            name="atr_period",
            label="ATR/MFI 周期",
            kind="int",
            default=8,
            min=2,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="atr_multiple",
            label="ATR 倍数",
            kind="float",
            default=1.0,
            min=0.2,
            max=5.0,
            step=0.1,
        ),
    )

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        period = int(params["atr_period"])
        multiple = float(params["atr_multiple"])

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)

        selection = select_double_break_entries(
            alpha=out[_ALPHA_COLUMN].to_numpy(dtype=np.float64),
            high=frame["high"].to_numpy(dtype=np.float64),
            low=frame["low"].to_numpy(dtype=np.float64),
            close=frame["close"].to_numpy(dtype=np.float64),
            trend=trend,
            breakout=breakout,
            require_favorable=self.require_favorable,
        )

        empty = Barriers.empty(len(frame))
        return SignalFrame(
            entry_long=selection.entry_long,
            entry_short=selection.entry_short,
            exit_long=breakout & (trend > 0),
            exit_short=breakout & (trend < 0),
            barriers=Barriers(
                stop=selection.stop, target=empty.target, deadline=empty.deadline
            ),
            position=PositionPolicy.SINGLE,
            frame_end=FrameEnd.DROP,
        )


class AlphaDoubleBreakV2(AlphaDoubleBreak):
    """AlphaTrend 二次跌破 V2：跌破事件须仍在段起点有利一侧才计数。"""

    id: str = "alpha_double_break_v2"
    name: str = "AlphaTrend 二次跌破 V2"
    description: str = (
        "在 V1 基础上要求每次跌破/升破都收在趋势段起点价格的有利一侧："
        "多头段须高于起点收盘、空头段须低于起点收盘，否则该次不计入；"
        "其余（alpha 棘轮推进、段内极值止损、反向突破平仓、单仓）与 V1 相同。"
    )
    family: str = "strategy-alpha-double-break-v2"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK_V2"
    require_favorable: bool = True
