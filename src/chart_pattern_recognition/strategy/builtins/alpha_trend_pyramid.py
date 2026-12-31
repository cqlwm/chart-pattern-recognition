"""策略：AlphaTrend 顺势逐层加仓 + 每层 1% 止损 / 10% 止盈 + 本轮 10U 组合止盈。

规则
----
- 信号：`is_breakout` 且 `trend > 0` 做多，`trend < 0` 做空；反向信号忽略。
- 首层 10U，后续每层 100U，单轮**同时持有**最多 10 层；层离场后释放名额。
- 同向加仓必须比上一层成交价更有利（多更高、空更低）。
- 每层独立 1% 价格止损与 10% 价格止盈，盘中触及只平该层；同根双触止损优先。
- 本轮已实现 + 在场合计扣成本净盈亏收盘 >= 10U 时全平。
- 全部层离场后本轮结束，下一次信号重新按首层 10U 开仓。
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
    LayerSlotMode,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    PyramidPlan,
    SignalFrame,
)

_BREAKOUT_COLUMN = "is_breakout"
_TREND_COLUMN = "trend"


class AlphaTrendPyramid:
    """AlphaTrend 同向突破逐层加仓策略。"""

    id: str = "alpha_trend_pyramid"
    name: str = "AlphaTrend 顺势金字塔"
    description: str = (
        "is_breakout 顺势逐层加仓：首层 10U、后续每层 100U，同时最多 10 层；"
        "只在更有利价格加仓；每层 1% 止损 / 10% 止盈，止盈后释放名额；"
        "本轮净盈亏 >=10U 收盘全平；反向信号忽略。"
    )
    version: str = "1.1.0"
    family: str = "strategy-alpha-trend-pyramid"
    hypothesis_id: str = "ALPHA_TREND_PYRAMID"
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
            name="first_notional",
            label="首层名义(U)",
            kind="float",
            default=10.0,
            min=1.0,
            max=100000.0,
            step=1.0,
        ),
        ParamSpec(
            name="add_notional",
            label="每层加仓名义(U)",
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
            name="stop_pct",
            label="每层止损比例",
            kind="float",
            default=0.01,
            min=0.001,
            max=0.2,
            step=0.001,
        ),
        ParamSpec(
            name="take_profit_pct",
            label="每层止盈比例",
            kind="float",
            default=0.10,
            min=0.001,
            max=0.5,
            step=0.001,
        ),
        ParamSpec(
            name="target_net",
            label="本轮净止盈(U)",
            kind="float",
            default=10.0,
            min=0.1,
            max=100000.0,
            step=0.1,
        ),
        ParamSpec(
            name="better_price_only",
            label="仅更有利价加仓(0/1)",
            kind="bool",
            default=1,
            min=0,
            max=1,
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
        plan = PyramidPlan(
            first_notional=float(params["first_notional"]),
            add_notional=float(params["add_notional"]),
            max_layers=int(params["max_layers"]),
            slot_mode=LayerSlotMode.CONCURRENT,
            price_mode=(
                LayerPriceMode.BETTER
                if params["better_price_only"] >= 0.5
                else LayerPriceMode.ANY
            ),
            stop_pct=float(params["stop_pct"]),
            take_profit_pct=float(params["take_profit_pct"]),
            target_net=float(params["target_net"]),
        )

        out = alpha_trend_indicator(frame, atr_multiple=multiple, period=period)
        breakout = out[_BREAKOUT_COLUMN].to_numpy(dtype=np.bool_)
        trend = out[_TREND_COLUMN].to_numpy(dtype=np.int64)
        zeros = np.zeros(len(frame), dtype=np.bool_)

        return SignalFrame(
            entry_long=breakout & (trend > 0),
            entry_short=breakout & (trend < 0),
            exit_long=zeros.copy(),
            exit_short=zeros.copy(),
            pyramid=plan,
            position=PositionPolicy.INDEPENDENT,
            frame_end=FrameEnd.MARK_OPEN,
        )
