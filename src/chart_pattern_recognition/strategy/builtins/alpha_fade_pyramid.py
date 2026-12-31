"""策略：AlphaTrend 逆势逐层加仓 + 每层 +1% 止盈 + 本轮 -10U 组合止损。

规则
----
- 信号：`is_breakout` 且 `trend > 0` 做空，`trend < 0` 做多（逆势 fade）。
- 每层固定 100U；同向加仓必须比上一层成交价更不利（空更高、多更低）。
- 每层 +1% 固定价格止盈，盘中触及只平该层；没有单层止损。
- 本轮已实现 + 在场合计扣成本净盈亏收盘 <= -10U 时全部平仓。
- 最多 10 层；反向信号忽略；全部层离场后下一次信号重新开首层。
- 信号只使用当根及以前的收盘价；撮合由 `engine.run_backtest` 完成。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from pandas import DataFrame

from ...core.alpha_trend_indicator import alpha_trend_indicator
from ..contracts import (
    ExitMode,
    FrameEnd,
    LayerPriceMode,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    PyramidPlan,
    SignalFrame,
)

_BREAKOUT_COLUMN = "is_breakout"
_TREND_COLUMN = "trend"


class AlphaFadePyramid:
    """AlphaTrend 逆势逐层加仓策略。"""

    id: str = "alpha_fade_pyramid"
    name: str = "AlphaTrend 逆势金字塔"
    description: str = (
        "AlphaTrend 反向信号逐层加仓：多信号做空、空信号做多；每层 100U；"
        "只在更不利价格加仓；每层 +1% 止盈；本轮净亏损 >=10U 收盘全平；"
        "无单层止损；最多 10 层。"
    )
    version: str = "1.0.0"
    family: str = "strategy-alpha-fade-pyramid"
    hypothesis_id: str = "ALPHA_FADE_PYRAMID"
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
            name="layer_notional",
            label="每层名义(U)",
            kind="float",
            default=100.0,
            min=1.0,
            max=100000.0,
            step=1.0,
        ),
        ParamSpec(
            name="max_layers",
            label="单轮最多层数",
            kind="int",
            default=10,
            min=1,
            max=50,
            step=1,
        ),
        ParamSpec(
            name="take_profit_pct",
            label="每层止盈比例",
            kind="float",
            default=0.01,
            min=0.001,
            max=0.2,
            step=0.001,
        ),
        ParamSpec(
            name="stop_loss_net",
            label="本轮净止损(U)",
            kind="float",
            default=10.0,
            min=0.1,
            max=100000.0,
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
        notional = float(params["layer_notional"])
        plan = PyramidPlan(
            first_notional=notional,
            add_notional=notional,
            max_layers=int(params["max_layers"]),
            price_mode=LayerPriceMode.WORSE,
            stop_pct=None,
            take_profit_pct=float(params["take_profit_pct"]),
            target_net=None,
            max_loss_net=float(params["stop_loss_net"]),
        )

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
        zeros = np.zeros(len(frame), dtype=np.bool_)

        return SignalFrame(
            entry_long=breakout & (trend < 0),
            entry_short=breakout & (trend > 0),
            exit_long=zeros.copy(),
            exit_short=zeros.copy(),
            pyramid=plan,
            position=PositionPolicy.INDEPENDENT,
            frame_end=FrameEnd.MARK_OPEN,
        )
