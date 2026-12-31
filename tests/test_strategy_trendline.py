"""趋势线突破关键位策略测试：关键位目标、止损缓冲、风险上限与信号装配。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest
from numpy.typing import ArrayLike, NDArray
from pandas import DataFrame

import chart_pattern_recognition.strategy.builtins.trendline as trendline_mod
from chart_pattern_recognition.analysis.trendline import (
    DEFAULT_TRENDLINE_SPEC,
    TrendEvent,
    TrendEventKind,
    TrendLineRole,
    TrendLineSpec,
)
from chart_pattern_recognition.core.zigzag import (
    PivotKind,
    ZigzagPivot,
    ZigzagResult,
)
from chart_pattern_recognition.strategy.builtins.trendline import (
    TrendlineBreakKeylevel,
)
from chart_pattern_recognition.strategy.levels import select_key_level_target
from chart_pattern_recognition.strategy.registry import get_strategy


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    *,
    confirm_index: int | None = None,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=index + 1 if confirm_index is None else confirm_index,
    )


def _event(
    *,
    index: int = 10,
    direction: int = -1,
    price: float = 100.0,
    line_price: float = 101.0,
    atr: float = 1.0,
) -> TrendEvent:
    return TrendEvent(
        kind=TrendEventKind.BREAK,
        role=TrendLineRole.SUPPORT if direction < 0 else TrendLineRole.RESISTANCE,
        direction=direction,
        index=index,
        price=price,
        line_price=line_price,
        slope_pct=0.01,
        atr=atr,
        first_index=0,
        second_index=5,
    )


def _frame(n: int = 50) -> pd.DataFrame:
    close = np.full(n, 100.0, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600 + 1_700_000_000,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.ones(n, dtype=np.float64),
        }
    )


def _patch_deps(
    monkeypatch: pytest.MonkeyPatch,
    *,
    pivots: Sequence[ZigzagPivot],
    events: Sequence[TrendEvent],
    n: int,
) -> None:
    def fake_zigzag(
        df: DataFrame,
        atr_multiple: float = 1.0,
        period: int = 8,
    ) -> ZigzagResult:
        del atr_multiple, period
        return ZigzagResult(df=df, pivots=list(pivots))

    def fake_events(
        _pivots: Sequence[ZigzagPivot],
        _high: ArrayLike,
        _low: ArrayLike,
        _close: ArrayLike,
        _atr: ArrayLike,
        *,
        spec: TrendLineSpec = DEFAULT_TRENDLINE_SPEC,
    ) -> tuple[TrendEvent, ...]:
        del _pivots, _high, _low, _close, _atr, spec
        return tuple(events)

    def fake_atr(
        _high: ArrayLike,
        _low: ArrayLike,
        _close: ArrayLike,
        period: int = 8,
    ) -> NDArray[np.float64]:
        del _high, _low, _close, period
        return np.ones(n, dtype=np.float64)

    monkeypatch.setattr(trendline_mod, "zigzag_indicator", fake_zigzag)
    monkeypatch.setattr(trendline_mod, "detect_trend_events", fake_events)
    monkeypatch.setattr(trendline_mod, "atr_series", fake_atr)


def test_short_target_skips_too_close_key_level() -> None:
    pivots = [
        _pivot(2, 99.0, PivotKind.LOW),
        _pivot(5, 97.0, PivotKind.LOW),
        _pivot(8, 95.0, PivotKind.LOW),
    ]

    target = select_key_level_target(
        pivots,
        direction=-1,
        entry=100.0,
        risk=1.5,
        min_rr=1.5,
        lookback=12,
        as_of_index=10,
    )

    assert target == pytest.approx(97.0), "99 距离只有 0.67R，应跳到下一个关键位 97"


def test_long_target_picks_nearest_key_level_above_min_rr() -> None:
    pivots = [
        _pivot(2, 101.0, PivotKind.HIGH),
        _pivot(5, 103.0, PivotKind.HIGH),
        _pivot(8, 106.0, PivotKind.HIGH),
    ]

    target = select_key_level_target(
        pivots,
        direction=1,
        entry=100.0,
        risk=1.5,
        min_rr=1.5,
        lookback=12,
        as_of_index=10,
    )

    assert target == pytest.approx(103.0)


def test_target_returns_none_when_no_key_level_meets_min_rr() -> None:
    pivots = [_pivot(2, 99.0, PivotKind.LOW)]

    assert (
        select_key_level_target(
            pivots,
            direction=-1,
            entry=100.0,
            risk=1.5,
            min_rr=1.5,
            lookback=12,
            as_of_index=10,
        )
        is None
    )


def test_signals_uses_line_stop_buffer_and_key_level_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _frame()
    pivots = [
        _pivot(3, 97.0, PivotKind.LOW, confirm_index=4),
        _pivot(7, 102.0, PivotKind.HIGH, confirm_index=8),
    ]
    _patch_deps(monkeypatch, pivots=pivots, events=(_event(),), n=len(frame))

    signals = TrendlineBreakKeylevel().signals(
        frame,
        {
            "stop_buffer_atr": 0.5,
            "min_risk_atr": 0.5,
            "max_risk_atr": 3.0,
            "min_rr": 1.5,
            "max_hold_bars": 200,
            "key_level_lookback": 12,
        },
    )

    assert bool(signals.entry_short[10])
    assert not bool(signals.entry_long[10])
    assert signals.barriers is not None
    assert signals.barriers.stop[10] == pytest.approx(101.5)
    assert signals.barriers.target[10] == pytest.approx(97.0)
    assert signals.barriers.deadline[10] == 210


def test_signals_skips_when_stop_risk_exceeds_max(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _frame()
    pivots = [_pivot(3, 90.0, PivotKind.LOW, confirm_index=4)]
    _patch_deps(
        monkeypatch,
        pivots=pivots,
        events=(_event(line_price=105.0),),
        n=len(frame),
    )

    signals = TrendlineBreakKeylevel().signals(
        frame,
        {
            "stop_buffer_atr": 0.5,
            "min_risk_atr": 0.5,
            "max_risk_atr": 3.0,
            "min_rr": 1.5,
            "max_hold_bars": 200,
            "key_level_lookback": 12,
        },
    )

    assert not bool(signals.entry_short.any()), "5.5 ATR 风险超过上限，应跳过"


def test_signals_skips_conflicting_directions_on_same_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _frame()
    pivots = [
        _pivot(3, 97.0, PivotKind.LOW, confirm_index=4),
        _pivot(6, 103.0, PivotKind.HIGH, confirm_index=7),
    ]
    _patch_deps(
        monkeypatch,
        pivots=pivots,
        events=(
            _event(direction=-1),
            _event(direction=1, line_price=99.0),
        ),
        n=len(frame),
    )

    signals = TrendlineBreakKeylevel().signals(
        frame,
        {
            "stop_buffer_atr": 0.5,
            "min_risk_atr": 0.5,
            "max_risk_atr": 3.0,
            "min_rr": 1.5,
            "max_hold_bars": 200,
            "key_level_lookback": 12,
        },
    )

    assert not bool(signals.entry_long.any())
    assert not bool(signals.entry_short.any())


def test_strategy_is_registered() -> None:
    strategy = get_strategy("trendline_break_keylevel")

    assert strategy.name == "趋势线突破（关键位止损）"
    assert strategy.intervals == ("1h", "4h")
    assert {spec.name for spec in strategy.params} == {
        "stop_buffer_atr",
        "min_risk_atr",
        "max_risk_atr",
        "min_rr",
        "max_hold_bars",
        "key_level_lookback",
    }
