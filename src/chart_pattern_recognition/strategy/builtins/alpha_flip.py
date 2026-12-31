"""策略 #1：`is_breakout` 翻转（把 CLI 报告的逻辑固化进注册表）。

信号：`is_breakout` 且 `trend > 0` → 做多；`trend < 0` → 做空；反向突破即平旧开新。
`invert=1` 时方向取反（空信号做多），用于验证"反过来做"是否成立。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from pandas import DataFrame

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ..contracts import ExitMode, Lifecycle, ParamSpec, SignalFrame

_BREAKOUT_COLUMN = "is_breakout"
_TREND_COLUMN = "trend"


class AlphaBreakoutFlip:
    """AlphaTrend 趋势翻转策略。"""

    id: str = "alpha_breakout_flip"
    name: str = "AlphaTrend 突破翻转"
    description: str = "is_breakout 突破根入场，反向突破平仓并反手；单仓、永远在场。"
    version: str = "1.0.0"
    family: str = "strategy-alpha-breakout-flip"
    hypothesis_id: str = "ALPHA_BREAKOUT_FLIP"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.DYNAMIC
    params: tuple[ParamSpec, ...] = (
        ParamSpec(name="atr_period", label="ATR/MFI 周期", kind="int", default=8, min=2, max=50, step=1),
        ParamSpec(
            name="atr_multiple",
            label="ATR 倍数",
            kind="float",
            default=1.0,
            min=0.2,
            max=5.0,
            step=0.1,
        ),
        ParamSpec(name="invert", label="反向交易(0/1)", kind="bool", default=0, min=0, max=1, step=1),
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
        invert = params.get("invert", 0.0) >= 0.5

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)

        bullish = breakout & (trend > 0)
        bearish = breakout & (trend < 0)
        if invert:
            bullish, bearish = bearish, bullish

        return SignalFrame(
            entry_long=bullish.copy(),
            entry_short=bearish.copy(),
            exit_long=bearish.copy(),
            exit_short=bullish.copy(),
        )
