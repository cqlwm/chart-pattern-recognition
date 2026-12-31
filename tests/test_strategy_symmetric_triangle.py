"""对称三角形突破策略：信号装配、屏障、冲突处理与注册。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
)
from chart_pattern_recognition.strategy.builtins.symmetric_triangle import (
    SymmetricTriangleBreakout,
    build_signals,
)
from chart_pattern_recognition.strategy.contracts import PositionPolicy
from chart_pattern_recognition.strategy.registry import get_strategy


def _match(
    kind: PatternKind = PatternKind.SYMMETRIC_TRIANGLE,
    direction: PatternDirection = PatternDirection.BULLISH,
    *,
    status: PatternStatus = PatternStatus.CONFIRMED,
    confirmed_at_index: int | None = 10,
) -> PatternMatch:
    return PatternMatch(
        id=f"{kind.value}-0-8",
        kind=kind,
        direction=direction,
        status=status,
        forming_reason=None,
        score=0.8,
        start_index=0,
        end_index=8,
        confirmed_at_index=confirmed_at_index,
        points=(),
        guides=(),
    )


def _arrays(count: int = 30) -> tuple[np.ndarray, np.ndarray]:
    return np.full(count, 100.0), np.full(count, 2.0)


def test_confirmed_bullish_triangle_emits_long_and_barriers() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [_match()],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert signals.entry_long[10]
    assert not signals.entry_short.any()
    assert signals.barriers is not None
    assert signals.barriers.stop[10] == 98.0
    assert signals.barriers.target[10] == 106.0
    assert signals.barriers.deadline[10] == 82
    assert signals.position is PositionPolicy.INDEPENDENT


def test_bearish_triangle_emits_short() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [_match(direction=PatternDirection.BEARISH)],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert signals.entry_short[10]
    assert not signals.entry_long.any()
    assert signals.barriers is not None
    assert signals.barriers.stop[10] == 102.0
    assert signals.barriers.target[10] == 94.0


def test_forming_triangle_is_ignored() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [_match(status=PatternStatus.FORMING, confirmed_at_index=None)],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert not signals.entry_long.any()
    assert not signals.entry_short.any()


def test_other_patterns_are_ignored() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [_match(kind=PatternKind.DOUBLE_TOP)],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert not signals.entry_long.any()
    assert not signals.entry_short.any()


def test_neutral_direction_is_ignored() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [_match(direction=PatternDirection.NEUTRAL)],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert not signals.entry_long.any()
    assert not signals.entry_short.any()


def test_same_bar_conflicting_directions_are_blocked() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [
            _match(direction=PatternDirection.BULLISH),
            _match(direction=PatternDirection.BEARISH),
        ],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert not signals.entry_long.any(), "同根多空冲突不得任选一边"
    assert not signals.entry_short.any()


def test_same_bar_same_direction_emits_once() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [
            _match(direction=PatternDirection.BULLISH),
            _match(direction=PatternDirection.BULLISH),
        ],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert int(signals.entry_long.sum()) == 1


def test_invalid_atr_is_skipped() -> None:
    close, atr = _arrays()
    atr[10] = np.nan

    signals = build_signals(
        [_match()],
        close,
        atr,
        stop_atr=1.0,
        target_r=3.0,
        max_hold_bars=72,
    )

    assert not signals.entry_long.any()


def test_stop_and_target_follow_params() -> None:
    close, atr = _arrays()

    signals = build_signals(
        [_match()],
        close,
        atr,
        stop_atr=0.5,
        target_r=2.0,
        max_hold_bars=24,
    )

    assert signals.barriers is not None
    assert signals.barriers.stop[10] == 99.0
    assert signals.barriers.target[10] == 102.0
    assert signals.barriers.deadline[10] == 34


def test_strategy_registered_with_preregistered_defaults() -> None:
    strategy = get_strategy("symmetric_triangle_breakout")

    assert isinstance(strategy, SymmetricTriangleBreakout)
    assert strategy.intervals == ("4h",)
    assert strategy.hypothesis_id == "H-CONVERGE-001"
    defaults = {spec.name: spec.default for spec in strategy.params}
    assert defaults["stop_atr"] == 1.0
    assert defaults["target_r"] == 3.0
    assert defaults["max_hold_bars"] == 72
    assert defaults["min_score"] == 0.45
