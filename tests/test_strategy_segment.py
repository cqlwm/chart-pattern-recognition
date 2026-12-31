"""AlphaTrend 段长过滤 1:3 策略的单元与集成测试。"""

from __future__ import annotations

from typing import TypedDict

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins import alpha_segment as segment_module
from chart_pattern_recognition.strategy.builtins.alpha_segment import (
    AlphaSegmentFilter,
    SegmentSelection,
    select_segment_entries,
    targets_from_selection,
)
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.errors import InvalidParamsError
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    resolve_params,
)

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


class _Case(TypedDict):
    trend: list[int]
    high: list[float]
    low: list[float]
    close: list[float]
    breakout: list[bool]
    ema: list[float]


def _selection(
    *,
    trend: list[int],
    high: list[float],
    low: list[float],
    close: list[float],
    breakout: list[bool],
    ema: list[float],
    min_prior_bars: int = 24,
    max_prior_bars: int = 52,
) -> SegmentSelection:
    return select_segment_entries(
        high=np.asarray(high, dtype=np.float64),
        low=np.asarray(low, dtype=np.float64),
        close=np.asarray(close, dtype=np.float64),
        trend=np.asarray(trend, dtype=np.int64),
        breakout=np.asarray(breakout, dtype=np.bool_),
        ema=np.asarray(ema, dtype=np.float64),
        min_prior_bars=min_prior_bars,
        max_prior_bars=max_prior_bars,
    )


def _short_case(prior_bars: int = 30) -> _Case:
    """前段多头 prior_bars 根，随后第一根空头突破根；收盘在 EMA 下方。"""
    trend = [1] * prior_bars + [-1] * 10
    high = [100.0 + index * 0.1 for index in range(prior_bars)] + [99.0] * 10
    low = [90.0] * (prior_bars + 10)
    close = [100.0] * (prior_bars + 10)
    breakout = [False] * prior_bars + [True] + [False] * 9
    ema = [101.0] * (prior_bars + 10)
    return {
        "trend": trend,
        "high": high,
        "low": low,
        "close": close,
        "breakout": breakout,
        "ema": ema,
    }


def _long_case(prior_bars: int = 30) -> _Case:
    """前段空头 prior_bars 根，随后第一根多头突破根；收盘在 EMA 上方。"""
    trend = [-1] * prior_bars + [1] * 10
    high = [110.0] * (prior_bars + 10)
    low = [90.0 - index * 0.1 for index in range(prior_bars)] + [95.0] * 10
    close = [100.0] * (prior_bars + 10)
    breakout = [False] * prior_bars + [True] + [False] * 9
    ema = [99.0] * (prior_bars + 10)
    return {
        "trend": trend,
        "high": high,
        "low": low,
        "close": close,
        "breakout": breakout,
        "ema": ema,
    }


def _oscillating_frame(length: int = 1200) -> pd.DataFrame:
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 8.0 * np.sin(index / 30.0) + index * 0.01
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registry_exposes_segment_filter() -> None:
    strategy = get_strategy("alpha_segment_filter")

    assert strategy.family == "strategy-alpha-segment-filter"
    assert strategy.intervals == ("1m", "5m", "15m", "1h", "4h", "1d")
    assert strategy.requires_htf is False
    names = {spec.name for spec in strategy.params}
    assert {
        "atr_period",
        "atr_multiple",
        "ema_period",
        "min_prior_bars",
        "max_prior_bars",
        "reward_multiple",
    } <= names
    ema = next(spec for spec in strategy.params if spec.name == "ema_period")
    assert ema.default == 200, "默认使用 EMA200 过滤"


# ---------------------------------------------------------------------------
# 段长与止损
# ---------------------------------------------------------------------------


def test_short_entry_uses_prior_bull_high() -> None:
    case = _short_case(30)
    selection = _selection(**case)

    assert bool(selection.entry_short[30]) is True
    assert not bool(selection.entry_long.any())
    assert float(selection.stop[30]) == pytest.approx(102.9)
    assert int(selection.prior_bars[30]) == 30


def test_long_entry_uses_prior_bear_low() -> None:
    case = _long_case(30)
    selection = _selection(**case)

    assert bool(selection.entry_long[30]) is True
    assert not bool(selection.entry_short.any())
    assert float(selection.stop[30]) == pytest.approx(90.0 - 29 * 0.1)


def test_short_is_skipped_when_prior_segment_too_short() -> None:
    case = _short_case(20)
    selection = _selection(**case)

    assert not bool(selection.entry_short.any()), "前段 20 根 < 24，应跳过"


def test_short_is_skipped_when_prior_segment_too_long() -> None:
    case = _short_case(60)
    selection = _selection(**case)

    assert not bool(selection.entry_short.any()), "前段 60 根 >= 52，应跳过"


def test_short_is_skipped_when_stop_is_below_entry() -> None:
    case = _short_case(30)
    case["high"] = [101.0] * 30 + [99.0] * 10
    case["close"] = [102.0] * 40
    selection = _selection(**case)

    assert not bool(selection.entry_short.any()), "空头止损在入场价下方，应跳过"


def test_non_breakout_bar_never_enters() -> None:
    case = _short_case(30)
    case["breakout"] = [False] * 40
    selection = _selection(**case)

    assert not bool(selection.entry_short.any())
    assert not bool(selection.entry_long.any())


def test_stop_uses_only_bars_before_entry() -> None:
    """截断到入场根，信号与止损不变：选择过程没有未来信息。"""
    case = _short_case(30)
    full = _selection(**case)
    truncated = _Case(
        trend=case["trend"][:31],
        high=case["high"][:31],
        low=case["low"][:31],
        close=case["close"][:31],
        breakout=case["breakout"][:31],
        ema=case["ema"][:31],
    )
    cut = _selection(**truncated)

    assert bool(cut.entry_short[30]) is True
    assert float(cut.stop[30]) == pytest.approx(float(full.stop[30]))


# ---------------------------------------------------------------------------
# EMA 过滤
# ---------------------------------------------------------------------------


def test_short_is_skipped_when_price_above_ema() -> None:
    case = _short_case(30)
    case["ema"] = [99.0] * 40
    selection = _selection(**case)

    assert not bool(selection.entry_short.any()), "收盘价在 EMA 上方，空头应被过滤"


def test_long_is_skipped_when_price_below_ema() -> None:
    case = _long_case(30)
    case["ema"] = [101.0] * 40
    selection = _selection(**case)

    assert not bool(selection.entry_long.any()), "收盘价在 EMA 下方，多头应被过滤"


def test_price_equal_to_ema_blocks_both_directions() -> None:
    for factory in (_short_case, _long_case):
        case = factory(30)
        case["ema"] = [100.0] * 40
        selection = _selection(**case)

        assert not bool(selection.entry_long.any()), "收盘价等于 EMA，多头不应入场"
        assert not bool(selection.entry_short.any()), "收盘价等于 EMA，空头不应入场"


def test_nan_ema_blocks_both_directions() -> None:
    for factory in (_short_case, _long_case):
        case = factory(30)
        case["ema"] = [float("nan")] * 40
        selection = _selection(**case)

        assert not bool(selection.entry_long.any()), "EMA 未就绪时不应入场"
        assert not bool(selection.entry_short.any()), "EMA 未就绪时不应入场"


def test_ema_length_mismatch_raises() -> None:
    case = _short_case(30)
    case["ema"] = [101.0] * 39

    with pytest.raises(ValueError, match="长度"):
        _selection(**case)


# ---------------------------------------------------------------------------
# 止盈
# ---------------------------------------------------------------------------


def test_targets_are_reward_multiple_from_entry() -> None:
    case = _short_case(30)
    selection = _selection(**case)
    target = targets_from_selection(
        close=np.asarray(case["close"], dtype=np.float64),
        selection=selection,
        reward_multiple=3.0,
    )

    risk = float(selection.stop[30]) - 100.0
    assert float(target[30]) == pytest.approx(100.0 - 3.0 * risk)
    assert np.isnan(target[29])


def test_reward_multiple_changes_target_only() -> None:
    case = _short_case(30)
    selection = _selection(**case)
    close = np.asarray(case["close"], dtype=np.float64)
    target = targets_from_selection(close=close, selection=selection, reward_multiple=2.0)

    risk = float(selection.stop[30]) - 100.0
    assert float(target[30]) == pytest.approx(100.0 - 2.0 * risk)


# ---------------------------------------------------------------------------
# SignalFrame 元数据
# ---------------------------------------------------------------------------


def test_signals_are_independent_and_mark_open() -> None:
    frame = _oscillating_frame()
    strategy = AlphaSegmentFilter()
    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.MARK_OPEN
    assert not signals.exit_long.any()
    assert not signals.exit_short.any()
    assert signals.barriers is not None


def test_signals_reject_min_not_below_max() -> None:
    frame = _oscillating_frame()
    strategy = AlphaSegmentFilter()

    with pytest.raises(InvalidParamsError, match="min_prior_bars"):
        strategy.signals(
            frame,
            resolve_params(strategy, {"min_prior_bars": 52.0, "max_prior_bars": 52.0}),
        )


# ---------------------------------------------------------------------------
# 信号层：EMA 过滤接线
# ---------------------------------------------------------------------------

_ENTRY_BAR = 200


def _flip_frame(*, direction: int, entry_close: float) -> tuple[pd.DataFrame, list[int], list[bool]]:
    """第 200 根出现方向 `direction` 的翻转入场根，EMA200 恰在该根就绪。

    前段 170 根（超出段长上限，170 根处的翻转会被跳过），随后 30 根反向段，
    第 200 根翻回 `direction`：只有这一根同时满足段长与突破条件。
    """
    length = 210
    prior = 170
    middle = 30
    trend = [direction] * prior + [-direction] * middle + [direction] * (length - prior - middle)
    breakout = [False] * length
    breakout[prior + middle] = True
    close = [100.0] * length
    close[_ENTRY_BAR] = entry_close
    high = [110.0] * _ENTRY_BAR + [111.0] * (length - _ENTRY_BAR)
    low = [95.0] * prior + [90.0] * middle + [95.0] * (length - prior - middle)
    index = np.arange(length, dtype=np.float64)
    frame = pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": 10.0,
        }
    )
    return frame, trend, breakout


def _patch_indicator(
    monkeypatch: pytest.MonkeyPatch,
    trend: list[int],
    breakout: list[bool],
) -> None:
    def fake(frame: pd.DataFrame, *, atr_multiple: float, period: int) -> pd.DataFrame:
        del frame, atr_multiple, period
        return pd.DataFrame({"trend": trend, "is_breakout": breakout})

    monkeypatch.setattr(segment_module, "alpha_trend_indicator", fake)


def test_signals_allow_long_only_above_ema(monkeypatch: pytest.MonkeyPatch) -> None:
    strategy = AlphaSegmentFilter()
    params = resolve_params(strategy, {})

    above_frame, trend, breakout = _flip_frame(direction=1, entry_close=101.0)
    _patch_indicator(monkeypatch, trend, breakout)
    above = strategy.signals(above_frame, params)
    assert bool(above.entry_long[_ENTRY_BAR]) is True, "收盘价在 EMA 上方，多头应入场"

    below_frame, trend, breakout = _flip_frame(direction=1, entry_close=99.0)
    _patch_indicator(monkeypatch, trend, breakout)
    below = strategy.signals(below_frame, params)
    assert not bool(below.entry_long.any()), "收盘价在 EMA 下方，多头应被过滤"


def test_signals_allow_short_only_below_ema(monkeypatch: pytest.MonkeyPatch) -> None:
    strategy = AlphaSegmentFilter()
    params = resolve_params(strategy, {})

    below_frame, trend, breakout = _flip_frame(direction=-1, entry_close=99.0)
    _patch_indicator(monkeypatch, trend, breakout)
    below = strategy.signals(below_frame, params)
    assert bool(below.entry_short[_ENTRY_BAR]) is True, "收盘价在 EMA 下方，空头应入场"

    above_frame, trend, breakout = _flip_frame(direction=-1, entry_close=101.0)
    _patch_indicator(monkeypatch, trend, breakout)
    above = strategy.signals(above_frame, params)
    assert not bool(above.entry_short.any()), "收盘价在 EMA 上方，空头应被过滤"


def test_signals_block_entries_when_ema_period_not_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    strategy = AlphaSegmentFilter()
    frame, trend, breakout = _flip_frame(direction=1, entry_close=101.0)
    _patch_indicator(monkeypatch, trend, breakout)

    ready = strategy.signals(frame, resolve_params(strategy, {}))
    assert bool(ready.entry_long[_ENTRY_BAR]) is True, "EMA200 在第 200 根已就绪"

    not_ready = strategy.signals(frame, resolve_params(strategy, {"ema_period": 250.0}))
    assert not bool(not_ready.entry_long.any()), "EMA 预热期不应入场"


# ---------------------------------------------------------------------------
# 引擎集成：3R 止盈与 -1R 止损
# ---------------------------------------------------------------------------


def _engine_frame(close: list[float], high: list[float], low: list[float]) -> pd.DataFrame:
    index = np.arange(len(close), dtype=np.float64)
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": 10.0,
        }
    )


def _run_single(case: _Case, exit_bar: int, exit_price: float) -> float:
    selection = _selection(**case)
    close = np.asarray(case["close"], dtype=np.float64)
    target = targets_from_selection(close=close, selection=selection, reward_multiple=3.0)
    length = len(close)
    signals = SignalFrame(
        entry_long=selection.entry_long,
        entry_short=selection.entry_short,
        exit_long=np.zeros(length, dtype=np.bool_),
        exit_short=np.zeros(length, dtype=np.bool_),
        barriers=Barriers(stop=selection.stop, target=target, deadline=np.full(length, -1, dtype=np.int64)),
        position=PositionPolicy.INDEPENDENT,
        frame_end=FrameEnd.DROP,
    )
    high = np.asarray(case["high"], dtype=np.float64).copy()
    low = np.asarray(case["low"], dtype=np.float64).copy()
    high[exit_bar] = max(high[exit_bar], exit_price)
    low[exit_bar] = min(low[exit_bar], exit_price)
    frame = _engine_frame(list(close), list(high), list(low))
    trades = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(fee=0.0, slippage=0.0),
    ).trades
    assert len(trades) == 1
    assert trades[0].r_gross is not None
    return float(trades[0].r_gross)


def test_engine_realizes_three_r_target() -> None:
    case = _short_case(30)
    value = _run_single(case, exit_bar=31, exit_price=70.0)

    assert value == pytest.approx(3.0)


def test_engine_realizes_minus_one_r_stop() -> None:
    case = _short_case(30)
    value = _run_single(case, exit_bar=31, exit_price=110.0)

    assert value == pytest.approx(-1.0)
