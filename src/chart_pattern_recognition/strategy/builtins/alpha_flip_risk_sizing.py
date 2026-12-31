"""策略：AlphaTrend 趋势翻转 + 确认高低点止损（含成本）+ 10R 目标 + 可用资金风险定仓。

规则
----
- 入场：AlphaTrend 趋势翻转根收盘——空转多（多头翻转）做多、多转空（空头翻转）
  做空，每个翻转独立开仓，不因已有持仓而跳过。
- 结构过滤：翻转时已确认的最近同向折点必须符合结构方向——多头要求确认低点为
  HL（高于上一个已确认低点），空头要求确认高点为 LH（低于上一个已确认高点）；
  不满足或缺少上一个已确认同向折点则跳过该次入场。
- 止损：入场时点已确认的最近同向折点——多头取前低、空头取前高；折点不在
  入场价正确一侧或尚无已确认折点则跳过该次入场。
- 含成本风险距离：`d = |入场价 − 止损价| + 入场价 × round_trip`，即把往返
  手续费与滑点折算成价格距离并入 1R。
- 仓位：每笔风险金额 = 可用资金（初始资金 + 已实现平仓盈亏）× `risk_pct`；
  名义价值 = 风险金额 × 入场价 ÷ d，使触发止损时净亏损恰为风险金额（而非
  价差亏损再叠加成本）。
- 止盈：目标价距离 = `reward_multiple × d + 入场价 × round_trip`（默认 10 倍），
  使触发止盈时净利润恰为 `reward_multiple × 风险金额`；交易 R 口径以 d 为单位，
  止损为 -1R、止盈为 +`reward_multiple` R。目标价由引擎按实际成本模型计算。
- 移动止损：浮盈达到 `trail_start_r`（默认 3R）后启用，止损先移至入场价，再按
  `trail_distance_r`（默认 1R）追踪最有利价；R 以 d 为单位，同根止损优先于止盈。
  设为 0 可关闭。
- 时间屏障：入场后 `max_hold_bars` 根（默认 500，0=关闭）到期按收盘平仓；到期根
  尚未触发止损则按收盘超时，不再判止盈。
- 以上两条用于兜底「目标价 <= 0 的不可达空单」等极端止损过宽场景，避免无限期持仓。
- 持仓：`INDEPENDENT`，不限并发、可多空同持；无反向信号平仓。
- 信号只使用当根及以前的收盘价；撮合由 `engine.run_backtest` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.zigzag import PivotKind, zigzag_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    RiskSizingPlan,
    SignalFrame,
    TrailingStop,
)
from ..levels import visible_pivot_pair_series

_TREND_COLUMN = "trend"
_BREAKOUT_COLUMN = "is_breakout"


@dataclass(frozen=True, slots=True)
class FlipRiskSelection:
    """翻转风险定仓的入场选择：两个掩码与逐 bar 止损（仅入场根非 NaN）。"""

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    stop: NDArray[np.float64]


def select_flip_risk_entries(
    *,
    bull_flip: NDArray[np.bool_],
    bear_flip: NDArray[np.bool_],
    prior_low: NDArray[np.float64],
    previous_low: NDArray[np.float64],
    prior_high: NDArray[np.float64],
    previous_high: NDArray[np.float64],
    close: NDArray[np.float64],
) -> FlipRiskSelection:
    """选出有效翻转入场，并给出已确认折点止损。

    多头要求当前已确认低点为 HL（高于上一个已确认低点），空头要求当前已确认
    高点为 LH（低于上一个已确认高点）；不满足或缺少上一折点时跳过。

    Raises
    ------
    ValueError
        各序列长度不一致。
    """
    lengths = {
        bull_flip.shape[0],
        bear_flip.shape[0],
        prior_low.shape[0],
        previous_low.shape[0],
        prior_high.shape[0],
        previous_high.shape[0],
        close.shape[0],
    }
    if len(lengths) != 1:
        raise ValueError(
            "bull_flip/bear_flip/prior_low/previous_low/prior_high/previous_high/close "
            f"长度必须一致，实际 {sorted(lengths)}"
        )

    length = close.shape[0]
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)

    for raw_index in np.flatnonzero(bull_flip):
        index = int(raw_index)
        price = float(close[index])
        level = float(prior_low[index])
        previous = float(previous_low[index])
        if not np.isfinite(price) or price <= 0.0:
            continue
        if not np.isfinite(level) or level >= price:
            continue
        if not np.isfinite(previous) or level <= previous:
            continue
        entry_long[index] = True
        stop[index] = level

    for raw_index in np.flatnonzero(bear_flip):
        index = int(raw_index)
        price = float(close[index])
        level = float(prior_high[index])
        previous = float(previous_high[index])
        if not np.isfinite(price) or price <= 0.0:
            continue
        if not np.isfinite(level) or level <= price:
            continue
        if not np.isfinite(previous) or level >= previous:
            continue
        entry_short[index] = True
        stop[index] = level

    return FlipRiskSelection(
        entry_long=entry_long,
        entry_short=entry_short,
        stop=stop,
    )


class AlphaFlipRiskSizing:
    """AlphaTrend 趋势翻转风险定仓策略。"""

    id: str = "alpha_flip_risk_sizing"
    name: str = "AlphaTrend 翻转风险定仓（10R）"
    description: str = (
        "AlphaTrend 翻转根收盘入场；空头翻转要求确认高点为 LH（更低高点），"
        "多头翻转要求确认低点为 HL（更高低点），否则跳过；止损取最近已确认前低/前高，"
        "无效则跳过；含成本风险距离 = 价差 + 入场价 × 往返成本，名义按风险金额反推使"
        "止损净亏恰为可用资金 risk_pct；止盈按含成本风险距离的 reward_multiple 倍并覆盖"
        "往返成本，使净利润恰为风险金额的 10 倍；浮盈 3R 启动 1R 移动止损、最多持仓 500 根"
        "超时，兜底目标不可达的极端宽止损；不限并发、可多空同持。"
    )
    version: str = "1.3.0"
    family: str = "strategy-alpha-flip-risk-sizing"
    hypothesis_id: str = "ALPHA_FLIP_RISK_SIZING"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.STATIC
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
        ParamSpec(
            name="risk_pct",
            label="单笔风险（% 可用资金）",
            kind="float",
            default=1.0,
            min=0.1,
            max=5.0,
            step=0.1,
        ),
        ParamSpec(
            name="reward_multiple",
            label="止盈倍数（×止损距离）",
            kind="float",
            default=10.0,
            min=0.5,
            max=100.0,
            step=0.5,
        ),
        ParamSpec(
            name="trail_start_r",
            label="移动止损启动浮盈(R，0=关闭)",
            kind="float",
            default=3.0,
            min=0.0,
            max=50.0,
            step=0.5,
        ),
        ParamSpec(
            name="trail_distance_r",
            label="移动止损回撤距离(R)",
            kind="float",
            default=1.0,
            min=0.1,
            max=20.0,
            step=0.1,
        ),
        ParamSpec(
            name="max_hold_bars",
            label="最大持仓K线数(0=关闭)",
            kind="int",
            default=500,
            min=0,
            max=100_000,
            step=1,
        ),
        ParamSpec(
            name="initial_capital",
            label="初始资金（U）",
            kind="float",
            default=100_000.0,
            min=100.0,
            max=100_000_000.0,
            step=1_000.0,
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
        risk_pct = float(params["risk_pct"])
        reward_multiple = float(params["reward_multiple"])
        trail_start_r = float(params["trail_start_r"])
        trail_distance_r = float(params["trail_distance_r"])
        max_hold_bars = int(params["max_hold_bars"])
        initial_capital = float(params["initial_capital"])

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        trend = result.df[_TREND_COLUMN].to_numpy(dtype=np.int64)
        breakout = result.df[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        close = frame["close"].to_numpy(dtype=np.float64)
        length = len(close)

        prior_low, previous_low = visible_pivot_pair_series(
            result.pivots, length, PivotKind.LOW
        )
        prior_high, previous_high = visible_pivot_pair_series(
            result.pivots, length, PivotKind.HIGH
        )
        selection = select_flip_risk_entries(
            bull_flip=breakout & (trend > 0),
            bear_flip=breakout & (trend < 0),
            prior_low=prior_low,
            previous_low=previous_low,
            prior_high=prior_high,
            previous_high=previous_high,
            close=close,
        )
        empty = np.zeros(length, dtype=np.bool_)
        deadline = Barriers.empty(length).deadline
        entries = selection.entry_long | selection.entry_short
        if max_hold_bars > 0:
            deadline[entries] = np.flatnonzero(entries) + max_hold_bars
        trail = (
            TrailingStop(breakeven_r=trail_start_r, trail_r=trail_distance_r)
            if trail_start_r > 0.0
            else None
        )
        return SignalFrame(
            entry_long=selection.entry_long,
            entry_short=selection.entry_short,
            exit_long=empty.copy(),
            exit_short=empty.copy(),
            barriers=Barriers(
                stop=selection.stop,
                target=np.full(length, np.nan, dtype=np.float64),
                deadline=deadline,
                trail=trail,
            ),
            position=PositionPolicy.INDEPENDENT,
            frame_end=FrameEnd.DROP,
            sizing=RiskSizingPlan(
                initial_capital=initial_capital,
                risk=risk_pct / 100.0,
                reward_multiple=reward_multiple,
            ),
        )
