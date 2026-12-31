"""SMC 结构突破 × FVG：纯信号装配规则。

冻结口径：
- BOS / CHoCH 收盘突破后，突破根或下一根形成**同向** FVG 才入场；
- 入场价 = 该根收盘；止损 = 入场价 ∓ 1%；
- +1R 后止损移到保本，并按 1R 追踪；无固定止盈；
- 每笔独立，最多同时 3 笔。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.fvg import Fvg, FvgSide
from chart_pattern_recognition.analysis.structure_events import (
    StructureEvent,
    StructureEventKind,
    TrendBias,
)
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.strategy.builtins.smc_structure_fvg import plan_signals
from chart_pattern_recognition.strategy.contracts import (
    FrameEnd,
    PositionPolicy,
    TrailingStop,
)
from chart_pattern_recognition.strategy.registry import get_strategy, param_defaults


def _event(index: int, direction: int, close: float = 100.0) -> StructureEvent:
    trend = TrendBias.BULLISH if direction > 0 else TrendBias.BEARISH
    return StructureEvent(
        kind=StructureEventKind.BOS,
        index=index,
        close=close,
        level_price=close,
        level_kind=PivotKind.HIGH if direction > 0 else PivotKind.LOW,
        level_index=index - 3,
        level_confirm_index=index - 1,
        trend_before=TrendBias.NEUTRAL,
        trend_after=trend,
    )


def _fvg(side: FvgSide, formed_index: int) -> Fvg:
    return Fvg(
        side=side,
        formed_index=formed_index,
        expires_index=formed_index + 2,
        gap_low=99.0,
        gap_high=101.0,
        height_atr=1.0,
    )


def _close(n: int = 12, overrides: dict[int, float] | None = None) -> np.ndarray:
    values = np.full(n, 100.0, dtype=np.float64)
    for index, value in (overrides or {}).items():
        values[index] = value
    return values


def test_long_enters_on_break_bar_when_bullish_fvg_forms() -> None:
    signals = plan_signals(
        (_event(5, 1),),
        (_fvg(FvgSide.BULLISH, 5),),
        _close(),
    )

    assert signals.entry_long[5]
    assert not signals.entry_short.any()
    assert signals.barriers is not None
    assert signals.barriers.stop[5] == pytest.approx(99.0)
    assert np.isnan(signals.barriers.target[5])
    assert signals.barriers.deadline[5] == -1


def test_long_waits_one_bar_for_fvg() -> None:
    signals = plan_signals(
        (_event(5, 1),),
        (_fvg(FvgSide.BULLISH, 6),),
        _close(overrides={6: 102.0}),
    )

    assert not signals.entry_long[5]
    assert signals.entry_long[6], "突破当根无 FVG，下一根形成同向 FVG 应入场"
    assert signals.barriers is not None
    assert signals.barriers.stop[6] == pytest.approx(102.0 * 0.99), (
        "延迟入场时止损必须以入场根收盘为基准"
    )


def test_no_entry_when_fvg_exceeds_next_bar_window() -> None:
    signals = plan_signals(
        (_event(5, 1),),
        (_fvg(FvgSide.BULLISH, 7),),
        _close(),
    )

    assert not signals.entry_long.any()
    assert not signals.entry_short.any()


def test_opposite_fvg_is_not_used() -> None:
    signals = plan_signals(
        (_event(5, 1),),
        (_fvg(FvgSide.BEARISH, 5),),
        _close(),
    )

    assert not signals.entry_long.any(), "多头结构突破不能引用看跌 FVG"


def test_short_mirror() -> None:
    signals = plan_signals(
        (_event(5, -1),),
        (_fvg(FvgSide.BEARISH, 5),),
        _close(),
    )

    assert signals.entry_short[5]
    assert not signals.entry_long.any()
    assert signals.barriers is not None
    assert signals.barriers.stop[5] == pytest.approx(101.0)


def test_same_direction_events_on_one_bar_dedupe() -> None:
    signals = plan_signals(
        (_event(5, 1), _event(5, 1)),
        (_fvg(FvgSide.BULLISH, 5),),
        _close(),
    )

    assert signals.entry_long[5]
    assert int(signals.entry_long.sum()) == 1


def test_conflicting_directions_on_one_bar_are_dropped() -> None:
    signals = plan_signals(
        (_event(4, 1), _event(5, -1)),
        (_fvg(FvgSide.BULLISH, 5), _fvg(FvgSide.BEARISH, 5)),
        _close(),
    )

    assert not signals.entry_long.any()
    assert not signals.entry_short.any(), "同根多空冲突整根放弃，不交给引擎抛错"


def test_contract_metadata_and_defaults() -> None:
    signals = plan_signals((), (), _close())

    assert signals.position is PositionPolicy.INDEPENDENT
    assert signals.frame_end is FrameEnd.DROP
    assert signals.max_concurrent == 3
    assert signals.barriers is not None
    assert signals.barriers.trail == TrailingStop(breakeven_r=1.0, trail_r=1.0)


def test_custom_stop_and_trail_are_applied() -> None:
    signals = plan_signals(
        (_event(5, 1),),
        (_fvg(FvgSide.BULLISH, 5),),
        _close(),
        stop_pct=0.02,
        trail_r=2.0,
        max_concurrent=1,
    )

    assert signals.barriers is not None
    assert signals.barriers.stop[5] == pytest.approx(98.0)
    assert signals.barriers.trail == TrailingStop(breakeven_r=1.0, trail_r=2.0)
    assert signals.max_concurrent == 1


def _trend_frame() -> pd.DataFrame:
    """先形成 105 的已确认摆动高点，再在下一根以缺口突破。"""
    rows = [
        (100.0, 100.6, 99.4, 100.0),
        (100.0, 100.6, 99.4, 100.0),
        (100.0, 102.0, 99.2, 101.5),
        (101.5, 101.5, 99.5, 100.0),
        (100.0, 100.8, 99.6, 100.0),
        (100.0, 100.2, 98.0, 99.5),
        (99.5, 100.5, 99.4, 100.0),
        (100.0, 100.6, 99.4, 100.0),
        (100.0, 101.2, 99.9, 101.0),
        (101.0, 105.0, 100.0, 104.5),
        (104.5, 104.8, 100.8, 103.0),
        (103.0, 103.5, 102.0, 102.5),
        (102.5, 102.8, 101.5, 102.0),
        (102.0, 102.2, 101.0, 101.8),
        (102.4, 102.5, 102.2, 102.4),
        (103.0, 103.2, 102.6, 103.0),
        (105.0, 106.8, 105.5, 106.4),
        (106.4, 107.0, 105.8, 106.5),
        (106.5, 107.2, 106.0, 106.8),
        (106.8, 107.5, 106.2, 107.0),
        (107.0, 107.8, 106.5, 107.2),
    ]
    return pd.DataFrame(
        {
            "time": np.arange(len(rows), dtype=np.int64) * 3600,
            "open": [row[0] for row in rows],
            "high": [row[1] for row in rows],
            "low": [row[2] for row in rows],
            "close": [row[3] for row in rows],
            "volume": np.full(len(rows), 10.0),
        }
    )


def test_signals_detects_breakout_and_fvg_end_to_end() -> None:
    strategy = get_strategy("smc_structure_fvg")
    frame = _trend_frame()

    signals = strategy.signals(frame, param_defaults(strategy))

    assert signals.entry_long[16], "105 摆动高点被收盘突破且当根形成看涨 FVG"
    assert int(signals.entry_long.sum()) == 1, "突破前的 BOS 没有同向 FVG，不应入场"
    assert signals.barriers is not None
    assert signals.barriers.stop[16] == pytest.approx(106.4 * 0.99)
    assert signals.max_concurrent == 3
