"""策略：AlphaTrend 突破翻转 × 三线无重叠（`alpha_breakout_no_overlap`）。

冻结规则见 `.memory/22-preregistration-alpha-breakout-no-overlap-v2.md`：

- 折点 = `zigzag_indicator(period=8, atr_multiple=1.0)` 的已确认 `pivots`；
  折点 `P_j` 在 `B = P_j.confirm_index` 可知，`B` 也是新段的突破根。
- `P_j.kind == LOW` → 新段向上，做多；`HIGH` → 新段向下，做空。
- 取以 `P_j` 结尾的最近三条折点腿：
  `P_{j-3}→P_{j-2}`、`P_{j-2}→P_{j-1}`、`P_{j-1}→P_j`；
  每条腿区间 = `[min(P_i, P_{i+1}), max(P_i, P_{i+1})]`。
- 三腿无共同价格区域 ⇔ `max(三腿下沿) > min(三腿上沿)`（严格大于）。
  相邻腿共享折点必然相交，因此等价于“第一腿与第三腿不相交”。
- 只在通过过滤器的确认根收盘入场；不足三条腿时不入场。
- 止损 = 最近一个与持仓方向相反的已确认折点极值：做多取最近 `LOW` 的
  `price`，做空取最近 `HIGH` 的 `price`；折点价格即极值 K 线的 low/high。
- 止盈 = 入场价 ± `risk_reward` × R，`R = |入场价 − 止损价|`；盈亏比默认 3，
  由参数 `risk_reward` 配置。
- 入场根收盘若已不在止损的正确一侧（`R <= 0`），跳过该信号。
- 反向突破收盘不再无条件平仓；持仓只由止损、3R 止盈结束；单仓，
  新的有效反向入场仍按 `SINGLE` 规则先平旧仓再开新仓。
- `require_no_overlap=0` 关闭过滤器，只保留同一套入场/止损/止盈骨架；
  `invert=1` 只作镜像诊断，止损取与反向后方向相反的最近确认折点。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)

_LEGS = 3
_DEFAULT_RISK_REWARD = 3.0


def leg_range(pivots: Sequence[ZigzagPivot], index: int) -> tuple[float, float]:
    """第 `index` 条折点腿（`P_index → P_{index+1}`）的价格区间。"""
    if index < 0 or index + 1 >= len(pivots):
        raise ValueError(f"腿下标 {index} 超出折点范围 0..{len(pivots) - 2}")
    start = pivots[index].price
    end = pivots[index + 1].price
    return (min(start, end), max(start, end))


def has_no_common_overlap(
    pivots: Sequence[ZigzagPivot], last: int, *, legs: int = _LEGS
) -> bool:
    """以 `pivots[last]` 结尾的最近 `legs` 条腿是否没有共同价格区域。

    严格大于：三腿刚好在某个价格点相接（`max(low) == min(high)`）仍算有重叠。
    折点不足 `legs + 1` 个时返回 False。
    """
    if legs < 1:
        raise ValueError(f"legs 必须为正，实际 {legs}")
    if last < 0 or last >= len(pivots):
        raise ValueError(f"折点下标 {last} 超出范围 0..{len(pivots) - 1}")
    if last < legs:
        return False

    ranges = [leg_range(pivots, index) for index in range(last - legs, last)]
    lower = max(low for low, _ in ranges)
    upper = min(high for _, high in ranges)
    return lower > upper


def plan_signals(
    pivots: Sequence[ZigzagPivot],
    close: NDArray[np.float64],
    *,
    require_no_overlap: bool = True,
    invert: bool = False,
    risk_reward: float = _DEFAULT_RISK_REWARD,
) -> SignalFrame:
    """把已确认折点装配成入场信号、结构止损与固定盈亏比止盈；纯函数，便于测试。

    `close` 同时定义帧长与各确认根的入场价（引擎按入场根收盘成交）。

    Raises
    ------
    ValueError
        `close` 不是一维，`risk_reward` 非正，或某个确认根落在
        `[0, len(close))` 之外。
    """
    if close.ndim != 1:
        raise ValueError(f"close 必须是一维，实际 {close.ndim} 维")
    if risk_reward <= 0.0:
        raise ValueError(f"盈亏比必须为正，实际 {risk_reward}")

    length = int(close.shape[0])
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    exit_long = np.zeros(length, dtype=np.bool_)
    exit_short = np.zeros(length, dtype=np.bool_)
    stop = np.full(length, np.nan, dtype=np.float64)
    target = np.full(length, np.nan, dtype=np.float64)

    latest_low: float | None = None
    latest_high: float | None = None

    for index, pivot in enumerate(pivots):
        confirm = pivot.confirm_index
        if confirm is None:
            continue
        if not 0 <= confirm < length:
            raise ValueError(
                f"第 {index} 个折点的确认根 {confirm} 超出帧长 {length}"
            )

        if pivot.kind is PivotKind.LOW:
            latest_low = pivot.price
        else:
            latest_high = pivot.price

        # 折点类型与下一步方向相反：LOW 之后新段向上，HIGH 之后新段向下。
        new_long = pivot.kind is PivotKind.LOW
        if invert:
            new_long = not new_long

        if require_no_overlap and not has_no_common_overlap(pivots, index):
            continue

        entry_price = float(close[confirm])
        stop_price = latest_low if new_long else latest_high
        if stop_price is None:
            continue
        risk = entry_price - stop_price if new_long else stop_price - entry_price
        if risk <= 0.0:
            continue

        stop[confirm] = stop_price
        if new_long:
            entry_long[confirm] = True
            target[confirm] = entry_price + risk_reward * risk
        else:
            entry_short[confirm] = True
            target[confirm] = entry_price - risk_reward * risk

    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        barriers=Barriers(
            stop=stop,
            target=target,
            deadline=np.full(length, -1, dtype=np.int64),
        ),
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.DROP,
    )


class AlphaBreakoutNoOverlap:
    """AlphaTrend 突破翻转，只用最近三腿无共同价格区域的强趋势确认。

    v2 出场：最近确认折点极值止损 + 可配置盈亏比止盈；反向确认不再无条件平仓。
    """

    id: str = "alpha_breakout_no_overlap"
    name: str = "AlphaTrend 突破翻转 × 三线无重叠"
    description: str = (
        "折点确认根入场；仅当最近三条已确认折点腿没有共同价格区域时交易；"
        "止损放最近确认折点极值，止盈按盈亏比参数；反向确认不再无条件平仓；单仓。"
    )
    version: str = "2.1.0"
    family: str = "strategy-alpha-breakout-no-overlap"
    hypothesis_id: str = "ALPHA_BREAKOUT_NO_OVERLAP"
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
            name="risk_reward",
            label="盈亏比",
            kind="float",
            default=_DEFAULT_RISK_REWARD,
            min=0.5,
            max=10.0,
            step=0.1,
        ),
        ParamSpec(
            name="require_no_overlap",
            label="三线无重叠过滤(0/1)",
            kind="bool",
            default=1,
            min=0,
            max=1,
        ),
        ParamSpec(
            name="invert",
            label="反向交易(0/1)",
            kind="bool",
            default=0,
            min=0,
            max=1,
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
        risk_reward = float(params.get("risk_reward", _DEFAULT_RISK_REWARD))
        require_no_overlap = params.get("require_no_overlap", 1.0) >= 0.5
        invert = params.get("invert", 0.0) >= 0.5

        result = zigzag_indicator(frame, atr_multiple=multiple, period=period)
        close = frame["close"].to_numpy(dtype=np.float64)
        return plan_signals(
            result.pivots,
            close,
            require_no_overlap=require_no_overlap,
            invert=invert,
            risk_reward=risk_reward,
        )
