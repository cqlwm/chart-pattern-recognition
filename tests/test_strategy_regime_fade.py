"""AlphaTrend 趋势回抽逆势策略的单元测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_regime_fade import (
    AlphaRegimeFade,
    RegimeFadeSelection,
    select_regime_fades,
)
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    CostModel,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params


def _case(segments: list[list[float]]) -> dict[str, np.ndarray]:
    """把若干段收盘价展开成 trend/high/low/close/breakout 数组。"""
    trend: list[int] = []
    close: list[float] = []
    breakout: list[bool] = []
    for segment in segments:
        direction = 1 if segment[-1] >= segment[0] else -1
        trend.extend([direction] * len(segment))
        close.extend(segment)
        breakout.extend([True] + [False] * (len(segment) - 1))
    close_arr = np.asarray(close, dtype=np.float64)
    return {
        "trend": np.asarray(trend, dtype=np.int64),
        "close": close_arr,
        "high": close_arr + 1.0,
        "low": close_arr - 1.0,
        "breakout": np.asarray(breakout, dtype=np.bool_),
    }


def _select(case: dict[str, np.ndarray], round_trip: float = 0.0) -> RegimeFadeSelection:
    return select_regime_fades(
        high=case["high"],
        low=case["low"],
        close=case["close"],
        trend=case["trend"],
        breakout=case["breakout"],
        round_trip=round_trip,
    )


# 0-4 上涨、5-9 下跌、10-14 上涨、15-19 下跌、20-24 上涨
_DOWN_CASE = _case(
    [
        [100, 101, 102, 103, 104],
        [103, 102, 101, 100, 99],
        [100, 101, 102, 103, 104],
        [99, 98, 97, 96, 95],
        [102, 103, 104, 105, 106],
    ]
)

# 引擎用例：价格路径避开止损，确保第一笔在信号处平仓、第二笔也在信号处平仓
_ENGINE_CASE = _case(
    [
        [100, 101, 102, 103, 104],
        [103, 102, 101, 100.5, 100.5],
        [100.5, 100.5, 101, 101.5, 102],
        [99, 98, 97, 96, 95],
        [102, 103, 104, 105, 106],
    ]
)

# 镜像：0-4 下跌、5-9 上涨、10-14 下跌
_UP_CASE = _case(
    [
        [104, 103, 102, 101, 100],
        [101, 102, 103, 104, 105],
        [104, 103, 102, 101, 100],
        [104, 105, 106, 107, 108],
    ]
)


def test_registry_exposes_regime_fade() -> None:
    strategy = get_strategy("alpha_regime_fade")

    assert strategy.family == "strategy-alpha-regime-fade"
    assert strategy.intervals == ("1h",)


def test_initial_range_fades_the_first_signal() -> None:
    selection = _select(_DOWN_CASE)

    # 第一个信号在 5，空头信号 → RANGE 里做多
    assert selection.regime[5] == 0
    assert bool(selection.entry_long[5]) is True
    assert bool(selection.entry_short[5]) is False
    assert float(selection.stop[5]) == pytest.approx(99.0)  # 前段最低 low
    assert bool(selection.exit_long[10]) is True  # 下一个信号平仓


def test_down_regime_shorts_the_bounce() -> None:
    selection = _select(_DOWN_CASE)

    # 5→10 原始空头盈利 → DOWN；10 是多头信号 → 做空
    assert selection.regime[10] == -1
    assert bool(selection.entry_short[10]) is True
    assert bool(selection.entry_long[10]) is False
    assert float(selection.stop[10]) == pytest.approx(104.0)  # 前段最高 high


def test_down_regime_does_not_buy_the_pullback() -> None:
    selection = _select(_DOWN_CASE)

    # 15 是空头信号；DOWN 只做空反弹，不做多回调
    assert selection.regime[15] == -1
    assert bool(selection.entry_long[15]) is False
    assert bool(selection.entry_short[15]) is False
    assert bool(selection.exit_short[15]) is True  # 10 的空单在 15 平仓


def test_down_switches_to_range_after_failed_fade() -> None:
    selection = _select(_DOWN_CASE)

    # 10 的空单 100→102 亏损，且 15→20 原始空头也亏损 → 20 切 RANGE
    assert selection.regime[20] == 0
    # 20 的多头信号已经高于前段最高 high 100，做空止损在入场价下方，按规则跳过
    assert bool(selection.entry_short[20]) is False


def test_up_regime_buys_the_pullback() -> None:
    selection = _select(_UP_CASE)

    # 5→10 原始多头盈利 → UP；10 是空头信号 → 做多
    assert selection.regime[10] == 1
    assert bool(selection.entry_long[10]) is True
    assert bool(selection.entry_short[10]) is False
    assert float(selection.stop[10]) == pytest.approx(100.0)  # 前段最低 low
    assert bool(selection.exit_long[15]) is True


def test_invalid_stop_is_skipped() -> None:
    # 10 的多头信号在 105，高于前段最高 high 104 → 做空止损在入场价下方，跳过
    case = _case(
        [
            [100, 101, 102, 103, 104],
            [103, 102, 101, 100, 99],
            [105, 106, 107, 108, 109],
        ]
    )
    selection = _select(case)

    assert bool(selection.entry_short[10]) is False


def test_selection_has_no_lookahead() -> None:
    full = _select(_DOWN_CASE)
    cut_case = {key: value[:11] for key, value in _DOWN_CASE.items()}
    cut = _select(cut_case)

    assert bool(cut.entry_short[10]) is True
    assert float(cut.stop[10]) == pytest.approx(float(full.stop[10]))
    assert int(cut.regime[10]) == int(full.regime[10])


def test_signals_are_single_position_and_have_no_target() -> None:
    frame = pd.DataFrame(
        {
            "time": 1_700_000_000 + np.arange(len(_DOWN_CASE["close"]), dtype=np.int64) * 3600,
            "open": _DOWN_CASE["close"],
            "high": _DOWN_CASE["high"],
            "low": _DOWN_CASE["low"],
            "close": _DOWN_CASE["close"],
            "volume": 10.0,
        }
    )
    strategy = AlphaRegimeFade()
    signals = strategy.signals(frame, resolve_params(strategy, {}))

    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.MARK_OPEN
    assert signals.barriers is not None
    assert np.all(np.isnan(signals.barriers.target))


def test_engine_realizes_signal_exit_r() -> None:
    frame = pd.DataFrame(
        {
            "time": 1_700_000_000 + np.arange(len(_ENGINE_CASE["close"]), dtype=np.int64) * 3600,
            "open": _ENGINE_CASE["close"],
            "high": _ENGINE_CASE["high"],
            "low": _ENGINE_CASE["low"],
            "close": _ENGINE_CASE["close"],
            "volume": 10.0,
        }
    )
    selection = _select(_ENGINE_CASE)
    signals = SignalFrame(
        entry_long=selection.entry_long,
        entry_short=selection.entry_short,
        exit_long=selection.exit_long,
        exit_short=selection.exit_short,
        barriers=Barriers(
            stop=selection.stop,
            target=np.full(len(_ENGINE_CASE["close"]), np.nan),
            deadline=np.full(len(_ENGINE_CASE["close"]), -1, dtype=np.int64),
        ),
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.MARK_OPEN,
    )
    trades = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(fee=0.0, slippage=0.0),
    ).trades

    assert len(trades) >= 2
    first, second = trades[0], trades[1]
    assert first.direction == 1
    assert first.entry_price == pytest.approx(103.0)
    assert first.exit_price == pytest.approx(100.5)
    assert first.r_gross == pytest.approx((100.5 - 103.0) / 4.0)
    assert second.direction == -1
    assert second.entry_price == pytest.approx(100.5)
    assert second.exit_price == pytest.approx(99.0)
    assert second.r_gross == pytest.approx((100.5 - 99.0) / 3.5)
