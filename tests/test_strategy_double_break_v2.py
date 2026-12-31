"""AlphaTrend 二次跌破 V2（`alpha_double_break_v2`）的单元与集成测试。

与 V1 的唯一差别：一次跌破 / 升破只有在**价格仍处于段起点有利一侧**时才计入。
多头段要求 `close > 段起始根 close`（空头段 `close <`），整段固定不更新；不满足的
事件直接丢弃，不占计数、也不更新「上一次已计数的 alpha」。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_double_break import (
    AlphaDoubleBreak,
    AlphaDoubleBreakV2,
    select_double_break_entries,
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

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _f(values: Sequence[float]) -> NDArray[np.float64]:
    return np.array(values, dtype=np.float64)


def _i(values: Sequence[int]) -> NDArray[np.int64]:
    return np.array(values, dtype=np.int64)


def _b(values: Sequence[bool]) -> NDArray[np.bool_]:
    return np.array(values, dtype=np.bool_)


def _select(
    *,
    alpha: Sequence[float],
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    trend: Sequence[int],
    breakout: Sequence[bool],
    require_favorable: bool,
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.float64]]:
    selection = select_double_break_entries(
        alpha=_f(alpha),
        high=_f(high),
        low=_f(low),
        close=_f(close),
        trend=_i(trend),
        breakout=_b(breakout),
        require_favorable=require_favorable,
    )
    return selection.entry_long, selection.entry_short, selection.stop


def _frame(length: int = 1200) -> pd.DataFrame:
    """固定种子的随机游走 + 交替漂移，与 V1 测试同源，便于两版直接对照。"""
    rng = np.random.default_rng(3)
    index = np.arange(length, dtype=np.float64)
    drift = 0.0010 * np.sign(np.sin(index / 70.0))
    close = 100.0 * np.exp(np.cumsum(drift + 0.004 * rng.standard_normal(length)))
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


@dataclass(frozen=True, slots=True)
class _Arrays:
    alpha: NDArray[np.float64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    trend: NDArray[np.int64]
    breakout: NDArray[np.bool_]


def _arrays(frame: pd.DataFrame) -> _Arrays:
    indicator = alpha_trend_indicator(frame)
    return _Arrays(
        alpha=indicator["alpha_value"].to_numpy(dtype=np.float64),
        high=frame["high"].to_numpy(dtype=np.float64),
        low=frame["low"].to_numpy(dtype=np.float64),
        close=frame["close"].to_numpy(dtype=np.float64),
        trend=indicator["trend"].to_numpy(dtype=np.int64),
        breakout=indicator["is_breakout"].to_numpy(dtype=np.bool_),
    )


# ---------------------------------------------------------------------------
# 段起点有利方向过滤
# ---------------------------------------------------------------------------


def test_break_below_segment_origin_is_discarded_and_not_counted() -> None:
    """段起点 100：第一次跌破收在 98（起点下方）被丢弃，之后两次合格跌破才算第 1、2 次。"""
    alpha = [100.0, 100.0, 120.0, 118.0, 130.0, 129.0, 131.0]
    close = [100.0, 105.0, 98.0, 121.0, 102.0, 135.0, 104.0]
    high = [float(value + 5.0) for value in close]
    low = [float(value - 5.0) for value in close]
    trend = [1, 2, 3, 4, 5, 6, 7]
    breakout = [True, False, False, False, False, False, False]

    _, entry_short, stop = _select(
        alpha=alpha,
        high=high,
        low=low,
        close=close,
        trend=trend,
        breakout=breakout,
        require_favorable=True,
    )

    assert entry_short.tolist() == [False, False, False, False, False, False, True], (
        "被丢弃的 98 不算第一次；102 是第 1 次，104 才是第 2 次"
    )
    assert stop[6] == 140.0, "止损仍取段内最高 high（135+5）"


def test_same_frame_without_gate_enters_earlier() -> None:
    """同一组数据：V1 在 102 那次就凑满两次，V2 因为 98 被丢弃而后移。"""
    alpha = [100.0, 100.0, 120.0, 118.0, 130.0, 129.0, 131.0]
    close = [100.0, 105.0, 98.0, 121.0, 102.0, 135.0, 104.0]
    high = [float(value + 5.0) for value in close]
    low = [float(value - 5.0) for value in close]
    trend = [1, 2, 3, 4, 5, 6, 7]
    breakout = [True, False, False, False, False, False, False]

    _, entry_short, _ = _select(
        alpha=alpha,
        high=high,
        low=low,
        close=close,
        trend=trend,
        breakout=breakout,
        require_favorable=False,
    )

    assert entry_short.tolist() == [False, False, False, False, True, False, False], (
        "V1 没有起点过滤：98 与 102 已构成两次跌破"
    )


@pytest.mark.parametrize("gate", [False, True])
def test_close_equal_to_segment_origin_is_not_favorable(gate: bool) -> None:
    """等于段起点不算有利方向：close == origin 的事件按 gate 决定是否计数。"""
    alpha = [100.0, 100.0, 120.0, 118.0, 130.0]
    close = [100.0, 105.0, 100.0, 121.0, 100.0]
    high = [float(value + 5.0) for value in close]
    low = [float(value - 5.0) for value in close]
    trend = [1, 2, 3, 4, 5]
    breakout = [True, False, False, False, False]

    _, entry_short, _ = _select(
        alpha=alpha,
        high=high,
        low=low,
        close=close,
        trend=trend,
        breakout=breakout,
        require_favorable=gate,
    )

    if gate:
        assert not entry_short.any(), "两次事件都收在起点 100，均不合格"
    else:
        assert entry_short.tolist() == [False, False, False, False, True]


def test_mirror_long_requires_close_below_segment_origin() -> None:
    """空头段起点 200：只有收在 200 下方的升破才计入。"""
    alpha = [200.0, 200.0, 170.0, 180.0, 165.0, 160.0, 155.0]
    close = [200.0, 195.0, 202.0, 175.0, 196.0, 158.0, 190.0]
    high = [float(value + 4.0) for value in close]
    low = [float(value - 4.0) for value in close]
    trend = [-1, -2, -3, -4, -5, -6, -7]
    breakout = [True, False, False, False, False, False, False]

    entry_long, _, stop = _select(
        alpha=alpha,
        high=high,
        low=low,
        close=close,
        trend=trend,
        breakout=breakout,
        require_favorable=True,
    )

    assert entry_long.tolist() == [False, False, False, False, False, False, True], (
        "202 在起点上方被丢弃；196 是第 1 次，204 是第 2 次"
    )
    assert stop[6] == 154.0, "止损取段内最低 low（158-4）"


def test_gate_anchors_on_breakout_bar_close_not_later_extreme() -> None:
    """锚价固定为段起点那根的 close（100），而不是段内跑出来的最高收盘（185）。"""
    alpha = [100.0, 100.0, 150.0, 145.0, 160.0, 155.0, 165.0]
    close = [100.0, 180.0, 140.0, 185.0, 141.0, 190.0, 142.0]
    high = [float(value + 3.0) for value in close]
    low = [float(value - 3.0) for value in close]
    trend = [1, 2, 3, 4, 5, 6, 7]
    breakout = [True, False, False, False, False, False, False]

    _, entry_short, stop = _select(
        alpha=alpha,
        high=high,
        low=low,
        close=close,
        trend=trend,
        breakout=breakout,
        require_favorable=True,
    )

    assert entry_short.tolist() == [False, False, False, False, True, False, False], (
        "140 与 141 都高于锚价 100，应计为第 1、2 次"
    )
    assert stop[4] == 188.0, "止损取入场前段内最高 high（185+3）"


# ---------------------------------------------------------------------------
# 集成：oracle、引擎与注册表
# ---------------------------------------------------------------------------


def _reference_entries(
    *,
    alpha: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trend: NDArray[np.int64],
    breakout: NDArray[np.bool_],
    direction: int,
) -> NDArray[np.bool_]:
    """独立实现的暴力 oracle：段起点锚价 + 合格事件计数。"""
    length = len(close)
    entries = np.zeros(length, dtype=np.bool_)
    segment_start = -1
    segment_extreme = np.nan
    for i in range(length):
        if breakout[i]:
            segment_start = i
            segment_extreme = high[i] if direction > 0 else low[i]
            continue
        if segment_start < 0 or direction * int(trend[i]) <= 0:
            continue
        segment_extreme = max(segment_extreme, high[i]) if direction > 0 else min(
            segment_extreme, low[i]
        )
        origin = float(close[segment_start])
        counted: list[tuple[int, float]] = []
        was_beyond = False
        for j in range(segment_start + 1, i + 1):
            if not np.isfinite(alpha[j]):
                continue
            beyond = direction * (close[j] - alpha[j]) < 0.0
            favorable = direction * (close[j] - origin) > 0.0
            improved = not counted or direction * (alpha[j] - counted[-1][1]) > 0.0
            if beyond and not was_beyond and favorable and improved:
                counted.append((j, float(alpha[j])))
            was_beyond = beyond
        if len(counted) != 2 or counted[1][0] != i:
            continue
        if direction * (segment_extreme - close[i]) > 0.0:
            entries[i] = True
    return entries


def test_v2_signals_match_independent_reference() -> None:
    frame = _frame()
    arrays = _arrays(frame)
    strategy = AlphaDoubleBreakV2()
    signals = strategy.signals(frame, resolve_params(strategy, {}))

    short_reference = _reference_entries(
        alpha=arrays.alpha,
        high=arrays.high,
        low=arrays.low,
        close=arrays.close,
        trend=arrays.trend,
        breakout=arrays.breakout,
        direction=1,
    )
    long_reference = _reference_entries(
        alpha=arrays.alpha,
        high=arrays.high,
        low=arrays.low,
        close=arrays.close,
        trend=arrays.trend,
        breakout=arrays.breakout,
        direction=-1,
    )

    assert np.array_equal(signals.entry_short, short_reference), "空头入场必须与 oracle 逐根一致"
    assert np.array_equal(signals.entry_long, long_reference), "多头入场必须与 oracle 逐根一致"
    assert short_reference.sum() > 0, "夹具应产出空头入场"
    assert long_reference.sum() > 0, "夹具应产出多头入场"


def test_v2_entries_are_stricter_than_v1() -> None:
    """V2 是 V1 的过滤版：同一帧上入场更少或相等，且每笔都收在段起点有利一侧。"""
    frame = _frame()
    v1 = AlphaDoubleBreak().signals(frame, resolve_params(AlphaDoubleBreak(), {}))
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))

    assert v2.entry_short.sum() <= v1.entry_short.sum()
    assert v2.entry_long.sum() <= v1.entry_long.sum()


def test_v2_exits_and_position_policy_match_v1() -> None:
    frame = _frame()
    arrays = _arrays(frame)
    strategy = AlphaDoubleBreakV2()
    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert np.array_equal(
        signals.exit_short, arrays.breakout & (arrays.trend < 0)
    ), "空头单在空头突破根平仓"
    assert np.array_equal(signals.exit_long, arrays.breakout & (arrays.trend > 0)), (
        "多头单在多头突破根平仓"
    )
    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.DROP
    assert signals.barriers is not None, "V2 必须带止损屏障"


def test_v2_backtest_trades_obey_stop_and_flip_exit_contract() -> None:
    frame = _frame()
    strategy = AlphaDoubleBreakV2()
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    barriers = signals.barriers
    assert barriers is not None

    trades = run_backtest(frame, signals, Instrument(Market.SPOT, "TESTUSDT")).trades
    assert trades, "夹具应产出成交"
    trend = _arrays(frame).trend

    for trade in trades:
        entry = trade.entry_index
        assert trade.exit_kind in (ExitKind.SIGNAL, ExitKind.STOP), (
            f"出场原因只能是反向突破或段内极值止损，实际 {trade.exit_kind}"
        )
        assert trade.risk is not None and trade.risk > 0.0, "每笔成交都应带有效止损风险"
        stop = float(barriers.stop[entry])
        if trade.direction < 0:
            assert signals.entry_short[entry], "空头成交必须来自策略的空头信号"
            assert stop > trade.entry_price, "空单止损必须在入场价上方"
        else:
            assert signals.entry_long[entry], "多头成交必须来自策略的多头信号"
            assert stop < trade.entry_price, "多单止损必须在入场价下方"
        if trade.exit_kind is ExitKind.STOP:
            assert trade.exit_price == pytest.approx(stop), "止损成交价就是段内极值"
        else:
            expected_sign = -1 if trade.direction < 0 else 1
            assert expected_sign * int(trend[trade.exit_index]) > 0, (
                "信号出场必须在反向突破根"
            )


def test_v2_is_registered_with_v1_params_and_all_timeframes() -> None:
    strategy = get_strategy("alpha_double_break_v2")
    v1 = get_strategy("alpha_double_break")

    assert strategy.family == "strategy-alpha-double-break-v2"
    assert strategy.hypothesis_id == "ALPHA_DOUBLE_BREAK_V2"
    assert [spec.name for spec in strategy.params] == ["atr_period", "atr_multiple"]
    assert resolve_params(strategy, {}) == param_defaults(strategy)
    assert strategy.intervals == ("1m", "5m", "15m", "1h", "4h", "1d")
    assert strategy.family != v1.family, "V2 必须是独立 family，台账互不污染"
