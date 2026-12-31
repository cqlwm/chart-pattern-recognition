"""AlphaTrend 二次跌破 V6（`alpha_double_break_v6`）的单元与集成测试。

V6 = V2 的入场、`require_favorable` 与段极值止损 + 有利翻转后「新段第 1 次突破」离场：
多头等到看涨翻转、空头等到看跌翻转，进入新段后第一次收盘穿到 alpha 另一侧即全平；
这次突破不要求 alpha 棘轮继续推进。无固定止盈、无移动止损，`SINGLE` + `DROP`。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_double_break import (
    AlphaDoubleBreakV2,
    AlphaDoubleBreakV6,
    select_single_break_exits,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    FrameEnd,
    PositionPolicy,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)

_SPOT = Instrument(Market.SPOT, "TESTUSDT")


def _frame(seed: int = 27, length: int = 1600) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    index = np.arange(length, dtype=np.float64)
    close = 100.0 * np.exp(
        np.cumsum(
            0.0015 * np.sign(np.sin(index / 70.0)) + 0.01 * rng.standard_normal(length)
        )
    )
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.15
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def _exits(
    *,
    alpha: list[float],
    close: list[float],
    trend: list[int],
    breakout: list[bool],
) -> tuple[list[int], list[int]]:
    long_exit, short_exit = select_single_break_exits(
        alpha=np.asarray(alpha, dtype=np.float64),
        close=np.asarray(close, dtype=np.float64),
        trend=np.asarray(trend, dtype=np.int64),
        breakout=np.asarray(breakout, dtype=np.bool_),
    )
    return (
        np.flatnonzero(long_exit).tolist(),
        np.flatnonzero(short_exit).tolist(),
    )


# ---------------------------------------------------------------------------
# 单次突破出场
# ---------------------------------------------------------------------------


def test_long_exits_on_the_first_break_after_a_bullish_flip() -> None:
    long_exit, short_exit = _exits(
        alpha=[100.0] * 6,
        close=[100.0, 105.0, 95.0, 96.0, 95.0, 94.0],
        trend=[1] * 6,
        breakout=[True, False, False, False, False, False],
    )

    assert long_exit == [2], "看涨翻转后第一次跌破 alpha 就离场"
    assert short_exit == []


def test_long_exit_is_disarmed_after_the_first_break() -> None:
    long_exit, _ = _exits(
        alpha=[100.0] * 5,
        close=[100.0, 105.0, 95.0, 105.0, 95.0],
        trend=[1] * 5,
        breakout=[True, False, False, False, False],
    )

    assert long_exit == [2], "回到 alpha 上方后再次跌破也不再触发"


def test_no_exit_without_a_favorable_flip() -> None:
    long_exit, short_exit = _exits(
        alpha=[100.0] * 5,
        close=[100.0, 105.0, 95.0, 96.0, 95.0],
        trend=[1] * 5,
        breakout=[False] * 5,
    )

    assert long_exit == []
    assert short_exit == []


def test_short_exits_on_the_first_break_after_a_bearish_flip() -> None:
    long_exit, short_exit = _exits(
        alpha=[100.0] * 5,
        close=[100.0, 95.0, 105.0, 104.0, 105.0],
        trend=[-1] * 5,
        breakout=[True, False, False, False, False],
    )

    assert short_exit == [2], "看跌翻转后第一次升破 alpha（105）就离场"
    assert long_exit == []


def test_exit_counts_the_first_break_in_the_newest_segment() -> None:
    long_exit, short_exit = _exits(
        alpha=[100.0] * 6,
        close=[100.0, 101.0, 100.0, 101.0, 100.0, 95.0],
        trend=[1, 1, -1, -1, 1, 1],
        breakout=[True, False, True, False, True, False],
    )

    # bar2 看跌翻转后，bar3 升破 alpha 平空；bar4 看涨翻转后，bar5 跌破 alpha 平多。
    assert short_exit == [3]
    assert long_exit == [5]


def test_exit_break_does_not_require_alpha_ratchet() -> None:
    long_exit, _ = _exits(
        alpha=[100.0, 100.0, 100.0],
        close=[100.0, 101.0, 99.0],
        trend=[1, 1, 1],
        breakout=[True, False, False],
    )

    assert long_exit == [2], "alpha 没有继续抬高也应触发"


# ---------------------------------------------------------------------------
# 与 V2 的关系、契约与引擎
# ---------------------------------------------------------------------------


def test_v6_entries_and_stops_match_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v6 = AlphaDoubleBreakV6().signals(frame, resolve_params(AlphaDoubleBreakV6(), {}))

    assert np.array_equal(v6.entry_long, v2.entry_long)
    assert np.array_equal(v6.entry_short, v2.entry_short)
    assert v6.barriers is not None and v2.barriers is not None
    assert np.array_equal(v6.barriers.stop, v2.barriers.stop, equal_nan=True)


def test_v6_has_no_target_no_trailing_and_single_policy() -> None:
    frame = _frame()
    v6 = AlphaDoubleBreakV6().signals(frame, resolve_params(AlphaDoubleBreakV6(), {}))

    assert v6.barriers is not None
    assert np.all(np.isnan(v6.barriers.target))
    assert v6.barriers.trail is None
    assert v6.position is PositionPolicy.SINGLE
    assert v6.frame_end is FrameEnd.DROP
    assert v6.exit_long.sum() > 0 and v6.exit_short.sum() > 0


def test_signal_exits_fire_in_the_favorable_segment() -> None:
    frame = _frame()
    trend = alpha_trend_indicator(frame)["trend"].to_numpy(dtype=np.int64)
    v6 = AlphaDoubleBreakV6().signals(frame, resolve_params(AlphaDoubleBreakV6(), {}))

    trades = run_backtest(frame, v6, _SPOT).trades

    signal_exits = [trade for trade in trades if trade.exit_kind is ExitKind.SIGNAL]
    assert signal_exits, "夹具应产出至少一笔信号出场"
    for trade in signal_exits:
        assert int(np.sign(trend[trade.exit_index])) == trade.direction, (
            f"第 {trade.exit_index} 根信号出场应发生在持仓有利段："
            f"dir={trade.direction}, trend={trend[trade.exit_index]}"
        )


def test_v6_holds_longer_than_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v6 = AlphaDoubleBreakV6().signals(frame, resolve_params(AlphaDoubleBreakV6(), {}))

    v2_bars = [trade.bars for trade in run_backtest(frame, v2, _SPOT).trades]
    v6_bars = [trade.bars for trade in run_backtest(frame, v6, _SPOT).trades]

    assert v2_bars and v6_bars
    assert float(np.median(v6_bars)) > float(np.median(v2_bars)), (
        f"V6 应比 V2 持有更久：V6 中位 {np.median(v6_bars)}，V2 中位 {np.median(v2_bars)}"
    )


def test_v6_is_registered_with_v2_entry_and_no_target() -> None:
    strategy = get_strategy("alpha_double_break_v6")

    assert isinstance(strategy, AlphaDoubleBreakV6)
    assert strategy.require_favorable is True
    assert strategy.risk_reward is None
    assert strategy.trail is None
    assert param_defaults(strategy) == param_defaults(get_strategy("alpha_double_break_v2"))
    assert set(strategy.intervals) == {"1m", "5m", "15m", "1h", "4h", "1d"}
