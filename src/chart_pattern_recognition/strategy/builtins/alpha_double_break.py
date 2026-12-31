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

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
    TrailingStop,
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


def _fixed_risk_reward_targets(
    *,
    close: NDArray[np.float64],
    selection: DoubleBreakSelection,
    risk_reward: float | None,
) -> NDArray[np.float64]:
    """按入场根到止损的距离定义 1R，返回 `risk_reward` 倍处的止盈价。

    `risk_reward` 为 None 时全为 NaN（无固定止盈，只靠止损与反向突破出场）。
    """
    target = np.full(close.shape[0], np.nan, dtype=np.float64)
    if risk_reward is None:
        return target

    risk = np.abs(selection.stop - close)
    long_entry = selection.entry_long
    short_entry = selection.entry_short
    target[long_entry] = close[long_entry] + risk_reward * risk[long_entry]
    target[short_entry] = close[short_entry] - risk_reward * risk[short_entry]
    return target


def select_single_break_exits(
    *,
    alpha: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
    """有利翻转之后，新段里的第 1 次突破即离场。

    多头：出现看涨 `is_breakout`（进入上涨段）后，第一根收盘跌破 `alpha` 的
    非连续突破根 → `exit_long`；空头镜像（看跌翻转后第一次升破）。突破按段内
    「上一根不在 alpha 另一侧」计一次，不要求 alpha 棘轮继续推进。翻转当根不计突破。
    """
    length = len(close)
    if not (
        len(alpha) == len(close) == len(trend) == len(breakout)
    ):
        raise ValueError("alpha/close/trend/breakout 必须等长")

    exit_long = np.zeros(length, dtype=np.bool_)
    exit_short = np.zeros(length, dtype=np.bool_)
    direction = 0
    beyond = False
    armed_long = False
    armed_short = False

    for i in range(length):
        if breakout[i]:
            direction = 0 if trend[i] == 0 else (1 if trend[i] > 0 else -1)
            beyond = False
            if direction > 0:
                armed_long = True
                armed_short = False
            elif direction < 0:
                armed_short = True
                armed_long = False
            continue
        if direction == 0 or not np.isfinite(alpha[i]):
            continue

        is_beyond = direction * (float(close[i]) - float(alpha[i])) < 0.0
        if is_beyond and not beyond:
            if direction > 0 and armed_long:
                exit_long[i] = True
                armed_long = False
            elif direction < 0 and armed_short:
                exit_short[i] = True
                armed_short = False
        beyond = is_beyond

    return exit_long, exit_short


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
    exit_mode: ExitMode = ExitMode.HYBRID
    require_favorable: bool = False
    risk_reward: float | None = None
    exit_on_reversal: bool = True
    trail: TrailingStop | None = None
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

        alpha = out[_ALPHA_COLUMN].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        selection = select_double_break_entries(
            alpha=alpha,
            high=high,
            low=low,
            close=close,
            trend=trend,
            breakout=breakout,
            require_favorable=self.require_favorable,
        )

        empty = Barriers.empty(len(frame))
        exit_long, exit_short = self._exits(alpha, close, trend, breakout)
        target = _fixed_risk_reward_targets(
            close=close,
            selection=selection,
            risk_reward=self.risk_reward,
        )
        return SignalFrame(
            entry_long=selection.entry_long,
            entry_short=selection.entry_short,
            exit_long=exit_long,
            exit_short=exit_short,
            barriers=Barriers(
                stop=selection.stop,
                target=target,
                deadline=empty.deadline,
                trail=self.trail,
            ),
            position=PositionPolicy.SINGLE,
            frame_end=FrameEnd.DROP,
        )


    def _exits(
        self,
        alpha: NDArray[np.float64],
        close: NDArray[np.float64],
        trend: NDArray[np.int64],
        breakout: NDArray[np.bool_],
    ) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
        """信号出场：默认在「与持仓同向」的突破根平仓；V5/V6 覆写。"""
        del alpha, close
        if not self.exit_on_reversal:
            zeros = np.zeros(len(breakout), dtype=np.bool_)
            return zeros, zeros.copy()
        return breakout & (trend > 0), breakout & (trend < 0)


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


class AlphaDoubleBreakV3(AlphaDoubleBreakV2):
    """AlphaTrend 二次跌破 V3：V2 + 固定盈亏比 1:3 止盈。"""

    id: str = "alpha_double_break_v3"
    name: str = "AlphaTrend 二次跌破 V3"
    description: str = (
        "在 V2 基础上加固定盈亏比 1:3：以入场收盘到段极值止损为 1R，止盈放在 3R；"
        "同时关闭 V2 的反向突破出场，只留止损与 3R 止盈（单仓，反向入场会平旧仓）。"
    )
    family: str = "strategy-alpha-double-break-v3"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK_V3"
    exit_mode: ExitMode = ExitMode.STATIC
    risk_reward: float | None = 3.0
    exit_on_reversal: bool = False


class AlphaDoubleBreakV4(AlphaDoubleBreakV2):
    """AlphaTrend 二次跌破 V4：无止盈 + 保本移动止损。"""

    id: str = "alpha_double_break_v4"
    name: str = "AlphaTrend 二次跌破 V4"
    description: str = (
        "在 V2 基础上去掉固定止盈与反向突破出场，改为保本移动止损：浮盈达到 1R 后把"
        "止损移到入场价、之后不再移动；只剩止损、保本与反向入场平仓。"
    )
    family: str = "strategy-alpha-double-break-v4"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK_V4"
    exit_mode: ExitMode = ExitMode.STATIC
    risk_reward: float | None = None
    exit_on_reversal: bool = False
    trail: TrailingStop | None = TrailingStop(breakeven_r=1.0)


class AlphaDoubleBreakV5(AlphaDoubleBreakV2):
    """AlphaTrend 二次跌破 V5：V2 入场 + 只反向信号离场。

    V2 在「与持仓同向」的突破根平仓：多头遇看涨、空头遇看跌。趋势继续时，这个
    同向信号会提前把仓位平掉。V5 把参照系换成**持仓**：多头等下一个看跌突破、
    空头等下一个看涨突破才离场。止损仍取段内极值，无固定止盈、无移动止损，
    `SINGLE` + `DROP`。
    """

    id: str = "alpha_double_break_v5"
    name: str = "AlphaTrend 二次跌破 V5（反向信号离场）"
    description: str = (
        "V2 的二次跌破/升破入场与段极值止损不变；把出场从「同向突破」改为"
        "「持仓反向的突破」：多头等看跌、空头等看涨。无固定止盈、无移动止损，单仓。"
    )
    family: str = "strategy-alpha-double-break-v5"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK_V5"
    risk_reward: float | None = None
    trail: TrailingStop | None = None

    def _exits(
        self,
        alpha: NDArray[np.float64],
        close: NDArray[np.float64],
        trend: NDArray[np.int64],
        breakout: NDArray[np.bool_],
    ) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
        del alpha, close
        return breakout & (trend < 0), breakout & (trend > 0)


class AlphaDoubleBreakV6(AlphaDoubleBreakV2):
    """AlphaTrend 二次跌破 V6：有利翻转后，新段第 1 次突破离场。

    入场与 V2 相同（二次突破 + 段起点有利过滤 + 段极值止损）。出场改为：
    多头等到看涨翻转、空头等到看跌翻转，进入新段后**第 1 次**突破 `alpha_value`
    即全平；这次突破不要求 alpha 棘轮继续推进。无固定止盈、无移动止损，
    `SINGLE` + `DROP`。
    """

    id: str = "alpha_double_break_v6"
    name: str = "AlphaTrend 二次跌破 V6（翻转后单次突破离场）"
    description: str = (
        "V2 的二次突破入场与段极值止损不变；有利翻转（多头看涨、空头看跌）后，"
        "新段第一次突破 alpha_value 就离场。无固定止盈、无移动止损，单仓。"
    )
    family: str = "strategy-alpha-double-break-v6"
    hypothesis_id: str = "ALPHA_DOUBLE_BREAK_V6"
    risk_reward: float | None = None
    trail: TrailingStop | None = None

    def _exits(
        self,
        alpha: NDArray[np.float64],
        close: NDArray[np.float64],
        trend: NDArray[np.int64],
        breakout: NDArray[np.bool_],
    ) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
        return select_single_break_exits(
            alpha=alpha, close=close, trend=trend, breakout=breakout
        )
