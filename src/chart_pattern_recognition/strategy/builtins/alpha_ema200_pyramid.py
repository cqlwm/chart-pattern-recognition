"""策略：AlphaTrend 反转 + EMA200 顺势金字塔。

用户口径（5m、永续、1 倍名义）
------------------------------
1. 收盘价 < EMA200：`is_breakout` 每反转一次做空一层（不看 `trend` 正负，
   看涨反转也照样做空）。
2. 加仓只在**本次反转收盘价低于上一次做空成交价**时发生；更高则跳过，
   已有仓位不动。上一层浮盈才加下一层，与利弗莫尔金字塔一致。
3. 单边一段行情最多 `max_layers` 层（默认 10 层，对应 100U × 10 = 1000U）。
4. 收盘价 > EMA200：全部空头止盈；多头完全镜像（在均线上方逐层做多，
   只在更高价加仓，跌破 EMA200 全部止盈）。
5. 均线所在的第一根 K 线只平旧仓、不开新仓（用户要求「等下一根」）；
   同一段行情的层数与参考价在穿越均线后重置。

信号只使用当根及以前的收盘价，没有前视；撮合仍由 `engine.run_backtest` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ...core.atr import ema_series
from ..contracts import (
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
    frame_close,
)

_BREAKOUT_COLUMN = "is_breakout"


def build_signal_frame(
    *,
    breakout: NDArray[np.bool_],
    close: NDArray[np.float64],
    ema: NDArray[np.float64],
    max_layers: int = 10,
) -> SignalFrame:
    """把反转序列与 EMA200 翻译成金字塔信号。

    空头以「一段连续的均线下方行情」为一次会话：会话内按更低价逐层加仓，
    价格收盘回到均线上方时全部离场并重置会话。多头镜像。

    Raises
    ------
    ValueError
        三个输入数组不等长，或 `max_layers < 1`。
    """
    n = len(close)
    if not (len(breakout) == n and len(ema) == n):
        raise ValueError(
            f"breakout/close/ema 必须等长，实际 {len(breakout)}/{n}/{len(ema)}"
        )
    if max_layers < 1:
        raise ValueError(f"max_layers 必须 >= 1，实际 {max_layers}")

    with np.errstate(invalid="ignore"):
        below = close < ema
        above = close > ema

    previous_below = np.zeros(n, dtype=np.bool_)
    previous_below[1:] = below[:-1]
    previous_above = np.zeros(n, dtype=np.bool_)
    previous_above[1:] = above[:-1]

    # 均线某一侧的第一根 K 线只平旧仓，不开新仓；第 0 根没有旧仓可平。
    start_below = below & ~previous_below
    start_above = above & ~previous_above
    exit_long = start_below.copy()
    exit_short = start_above.copy()
    if n:
        exit_long[0] = False
        exit_short[0] = False

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    layers_long = 0
    layers_short = 0
    last_long = np.nan
    last_short = np.nan

    for i in range(n):
        if start_below[i] or not below[i]:
            layers_short = 0
            last_short = np.nan
        if start_above[i] or not above[i]:
            layers_long = 0
            last_long = np.nan

        if (
            breakout[i]
            and below[i]
            and not start_below[i]
            and layers_short < max_layers
            and (not np.isfinite(last_short) or close[i] < last_short)
        ):
            entry_short[i] = True
            layers_short += 1
            last_short = close[i]

        if (
            breakout[i]
            and above[i]
            and not start_above[i]
            and layers_long < max_layers
            and (not np.isfinite(last_long) or close[i] > last_long)
        ):
            entry_long[i] = True
            layers_long += 1
            last_long = close[i]

    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.MARK_OPEN,
    )


class AlphaEma200Pyramid:
    """AlphaTrend 反转 + EMA200 顺势金字塔策略。"""

    id: str = "alpha_ema200_pyramid"
    name: str = "AlphaTrend EMA200 顺势金字塔"
    description: str = (
        "5m 收盘在 EMA200 一侧时按 is_breakout 逐层顺势建仓，只在更有利的价格加仓，"
        "最多 max_layers 层，收盘穿越均线全部止盈；多头镜像。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-ema200-pyramid"
    hypothesis_id: str = "ALPHA_EMA200_PYRAMID"
    lifecycle: Lifecycle = Lifecycle.RETIRED
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.DYNAMIC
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
            name="ema_period",
            label="EMA 周期",
            kind="int",
            default=200,
            min=2,
            max=500,
            step=1,
        ),
        ParamSpec(
            name="max_layers",
            label="单边最多层数",
            kind="int",
            default=10,
            min=1,
            max=50,
            step=1,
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
        ema_period = int(params["ema_period"])
        max_layers = int(params["max_layers"])

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        close = frame_close(frame)
        ema = ema_series(close, ema_period)

        return build_signal_frame(
            breakout=breakout,
            close=close,
            ema=ema,
            max_layers=max_layers,
        )
