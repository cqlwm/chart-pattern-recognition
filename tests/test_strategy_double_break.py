"""AlphaTrend 二次跌破策略（`alpha_double_break`）的单元与集成测试。

口径：上涨段（`is_breakout & trend > 0` 起段）内，收盘价自 alpha 上方**第二次**
跌破 `alpha_value`，且第二次跌破时的 alpha 严格高于上一次已计数的 alpha，则该根收盘
做空，止损取段内最高 `high`；下跌段镜像（第二次升破、alpha 严格走低、止损取段内最低
`low`）；下一次反向 `is_breakout` 收盘平仓。止损不在入场价正确一侧时该笔入场作废。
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
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.float64]]:
    selection = select_double_break_entries(
        alpha=_f(alpha),
        high=_f(high),
        low=_f(low),
        close=_f(close),
        trend=_i(trend),
        breakout=_b(breakout),
    )
    return selection.entry_long, selection.entry_short, selection.stop


def _dual_swing_frame(length: int = 1200) -> pd.DataFrame:
    """固定种子的随机游走 + 交替漂移：让上涨段与下跌段都出现 alpha 的二次跌破/升破。"""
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


# ---------------------------------------------------------------------------
# select_double_break_entries：计数口径与止损
# ---------------------------------------------------------------------------


def test_first_break_only_counts_and_never_enters() -> None:
    entry_long, entry_short, stop = _select(
        alpha=[100.0, 100.0, 100.0, 100.0],
        high=[101.0, 101.0, 102.0, 102.0],
        low=[99.0, 99.0, 98.0, 98.0],
        close=[100.0, 100.0, 99.0, 99.0],
        trend=[1, 2, 3, 4],
        breakout=[True, False, False, False],
    )

    assert not entry_short.any(), "第一次跌破只计数，不应入场"
    assert not entry_long.any()
    assert np.all(np.isnan(stop))


def test_second_break_with_higher_alpha_enters_short_at_segment_high() -> None:
    entry_long, entry_short, stop = _select(
        alpha=[100.0, 100.0, 100.0, 101.0],
        high=[105.0, 106.0, 104.0, 103.0],
        low=[99.0, 98.0, 99.0, 99.0],
        close=[104.0, 99.0, 102.0, 100.0],
        trend=[1, 2, 3, 4],
        breakout=[True, False, False, False],
    )

    assert entry_short.tolist() == [False, False, False, True], "第二次跌破应做空"
    assert not entry_long.any()
    assert stop[3] == 106.0, "止损取段内最高 high（含入场根之前）"
    assert np.all(np.isnan(stop[:3]))


@pytest.mark.parametrize("second_alpha", [100.0, 99.0])
def test_second_break_without_higher_alpha_is_discarded(second_alpha: float) -> None:
    _entry_long, entry_short, stop = _select(
        alpha=[100.0, 100.0, 100.0, second_alpha],
        high=[105.0, 106.0, 104.0, 103.0],
        low=[99.0, 98.0, 99.0, 99.0],
        close=[104.0, 99.0, 102.0, 100.0],
        trend=[1, 2, 3, 4],
        breakout=[True, False, False, False],
    )

    assert not entry_short.any(), f"alpha {second_alpha} 不高于上一次计数 100.0，应丢弃"
    assert np.all(np.isnan(stop))


def test_third_break_is_ignored_within_same_segment() -> None:
    _entry_long, entry_short, stop = _select(
        alpha=[100.0, 100.0, 100.0, 101.0, 101.0, 102.0],
        high=[105.0, 106.0, 104.0, 103.0, 104.0, 105.0],
        low=[99.0, 98.0, 99.0, 99.0, 99.0, 99.0],
        close=[104.0, 99.0, 102.0, 100.0, 102.0, 101.0],
        trend=[1, 2, 3, 4, 5, 6],
        breakout=[True, False, False, False, False, False],
    )

    assert entry_short.tolist() == [False, False, False, True, False, False], (
        "第二次跌破之后同一段内不再开仓"
    )
    assert np.isnan(stop[5])


def test_breakout_resets_counter_and_segment_extreme() -> None:
    """反向突破后重新起段：新段里的第一次跌破仍然只是计数，不会立即入场。"""
    entry_long, entry_short, stop = _select(
        alpha=[100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 101.0],
        high=[110.0, 110.0, 110.0, 110.0, 110.0, 110.0, 110.0, 110.0],
        low=[95.0, 95.0, 95.0, 95.0, 95.0, 95.0, 95.0, 95.0],
        close=[101.0, 99.0, 101.0, 99.0, 99.0, 99.0, 101.0, 99.0],
        trend=[1, 2, 3, -1, -2, -3, 1, 2],
        breakout=[True, False, False, True, False, False, True, False],
    )

    assert not entry_short.any(), "新上涨段的第一次跌破不能沿用它之前段内的计数"
    assert not entry_long.any()
    assert np.all(np.isnan(stop))


def test_entry_skipped_when_segment_extreme_is_not_above_close() -> None:
    """段内最高 high 恰好等于入场收盘（无更高点）时，空单止损无效，跳过该笔。"""
    _entry_long, entry_short, stop = _select(
        alpha=[99.0, 99.0, 102.0, 100.0, 103.0],
        high=[100.0, 101.0, 101.0, 101.0, 101.0],
        low=[99.0, 99.0, 100.0, 100.0, 100.0],
        close=[100.0, 101.0, 101.0, 101.0, 101.0],
        trend=[1, 2, 3, 4, 5],
        breakout=[True, False, False, False, False],
    )

    assert not entry_short.any(), "最高点不高于入场收盘，无法放置空单止损"
    assert np.all(np.isnan(stop))


def test_mirror_long_entry_uses_lowest_low_as_stop() -> None:
    entry_long, entry_short, stop = _select(
        alpha=[90.0, 90.0, 96.0, 89.0],
        high=[96.0, 96.0, 96.0, 97.0],
        low=[94.0, 94.0, 93.0, 93.0],
        close=[95.0, 95.0, 95.0, 95.0],
        trend=[-1, -2, -3, -4],
        breakout=[True, False, False, False],
    )

    assert entry_long.tolist() == [False, False, False, True], "第二次升破且 alpha 走低应做多"
    assert not entry_short.any()
    assert stop[3] == 93.0, "止损取段内最低 low"
    assert np.all(np.isnan(stop[:3]))


def test_nan_alpha_never_produces_signals() -> None:
    entry_long, entry_short, stop = _select(
        alpha=[np.nan, np.nan, np.nan, np.nan],
        high=[101.0, 101.0, 102.0, 102.0],
        low=[99.0, 99.0, 98.0, 98.0],
        close=[100.0, 99.0, 99.0, 99.0],
        trend=[1, 2, 3, 4],
        breakout=[True, False, False, False],
    )

    assert not entry_short.any()
    assert not entry_long.any()
    assert np.all(np.isnan(stop))


# ---------------------------------------------------------------------------
# 集成：signals() 与引擎
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Arrays:
    """一次指标计算拆出的 numpy 视图，供 oracle 与断言复用。"""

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
    """独立实现的暴力 oracle：逐根回放段内计数，不共享被测实现的状态机。"""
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
        counted: list[tuple[int, float]] = []
        was_beyond = False
        for j in range(segment_start + 1, i + 1):
            if not np.isfinite(alpha[j]):
                continue
            beyond = direction * (close[j] - alpha[j]) < 0.0
            improved = not counted or direction * (alpha[j] - counted[-1][1]) > 0.0
            if beyond and not was_beyond and improved:
                counted.append((j, float(alpha[j])))
            was_beyond = beyond
        if len(counted) != 2 or counted[1][0] != i:
            continue
        if direction * (segment_extreme - close[i]) > 0.0:
            entries[i] = True
    return entries


def test_signals_match_independent_reference_on_real_indicator() -> None:
    frame = _dual_swing_frame()
    arrays = _arrays(frame)
    strategy = AlphaDoubleBreak()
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


def test_signals_exits_are_exactly_the_reverse_breakouts() -> None:
    frame = _dual_swing_frame()
    arrays = _arrays(frame)
    strategy = AlphaDoubleBreak()
    signals = strategy.signals(frame, resolve_params(strategy, {}))

    bearish = arrays.breakout & (arrays.trend < 0)
    bullish = arrays.breakout & (arrays.trend > 0)
    assert np.array_equal(signals.exit_short, bearish), "空头单在空头突破根平仓"
    assert np.array_equal(signals.exit_long, bullish), "多头单在多头突破根平仓"
    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.DROP


def test_backtest_trades_obey_stop_and_flip_exit_contract() -> None:
    frame = _dual_swing_frame()
    strategy = AlphaDoubleBreak()
    signals = strategy.signals(frame, resolve_params(strategy, {}))
    barriers = signals.barriers
    assert barriers is not None, "二次跌破策略必须带止损屏障"

    trades = run_backtest(frame, signals, Instrument(Market.SPOT, "TESTUSDT")).trades
    assert trades, "夹具应产出成交"
    trend = _arrays(frame).trend

    for trade in trades:
        entry = trade.entry_index
        assert trade.exit_kind in (ExitKind.SIGNAL, ExitKind.STOP), (
            f"出场原因只能是反向突破或段内极值止损，实际 {trade.exit_kind}"
        )
        assert trade.risk is not None and trade.risk > 0.0, "每笔成交都应带有效止损风险"
        mask = signals.entry_short if trade.direction < 0 else signals.entry_long
        assert mask[entry], f"第 {entry} 根必须是策略发出的入场根"
        stop = float(barriers.stop[entry])
        if trade.direction < 0:
            assert stop > trade.entry_price, "空单止损必须在入场价上方"
        else:
            assert stop < trade.entry_price, "多单止损必须在入场价下方"
        if trade.exit_kind is ExitKind.STOP:
            assert trade.exit_price == pytest.approx(stop), "止损成交价就是段内极值"
        else:
            expected_sign = -1 if trade.direction < 0 else 1
            assert expected_sign * int(trend[trade.exit_index]) > 0, (
                "信号出场必须在反向突破根"
            )


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_double_break_is_registered_with_default_params() -> None:
    strategy = get_strategy("alpha_double_break")

    assert strategy.family == "strategy-alpha-double-break"
    assert strategy.hypothesis_id == "ALPHA_DOUBLE_BREAK"
    assert [spec.name for spec in strategy.params] == ["atr_period", "atr_multiple"]
    assert resolve_params(strategy, {}) == param_defaults(strategy)


def test_double_break_supports_all_six_timeframes() -> None:
    strategy = get_strategy("alpha_double_break")

    assert strategy.intervals == ("1m", "5m", "15m", "1h", "4h", "1d"), (
        f"{strategy.name} 应支持全部六个周期，实际 {strategy.intervals}"
    )
