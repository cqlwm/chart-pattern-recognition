from __future__ import annotations

import math

import numpy as np
import pytest

from chart_pattern_recognition.evaluation.alpha_pullback_report import (
    DEFAULT_PULLBACK_SPEC,
    PullbackSpec,
    first_touch,
    flip_distance,
    forward_excursion,
    held_at_close,
    line_break_distance,
    near_miss_index,
    race_outcome,
    trend_segments,
)


def _array(values: list[float]) -> np.ndarray:
    return np.array(values, dtype=np.float64)


def test_trend_segments_split_on_sign_change() -> None:
    sign = np.array([0, 1, 1, -1, -1, -1, 0, 1], dtype=np.int64)

    segments = trend_segments(sign)

    assert [(item.start, item.end, item.direction) for item in segments] == [
        (1, 2, 1),
        (3, 5, -1),
        (7, 7, 1),
    ]


def test_first_touch_long_uses_previous_bar_level_and_requires_price_above() -> None:
    close = _array([101.0, 101.0, 101.0, 101.0])
    low = _array([101.0, 101.0, 100.0, 101.0])
    high = _array([102.0, 102.0, 102.0, 102.0])
    alpha = _array([100.0, 100.0, 100.0, 100.0])
    atr = _array([1.0, 1.0, 1.0, 1.0])
    segment = trend_segments(np.ones(4, dtype=np.int64))[0]

    assert first_touch(high, low, close, alpha, atr, segment, touch_k=0.15) == 2


def test_first_touch_ignores_bar_when_previous_close_is_below_line() -> None:
    close = _array([101.0, 99.0, 101.0, 101.0])
    low = _array([101.0, 101.0, 100.0, 100.0])
    high = _array([102.0, 102.0, 102.0, 102.0])
    alpha = _array([100.0, 100.0, 100.0, 100.0])
    atr = _array([1.0, 1.0, 1.0, 1.0])
    segment = trend_segments(np.ones(4, dtype=np.int64))[0]

    assert first_touch(high, low, close, alpha, atr, segment, touch_k=0.15) == 3


def test_first_touch_short_mirrors_long() -> None:
    close = _array([99.0, 99.0, 99.0, 99.0])
    high = _array([99.0, 99.0, 100.0, 99.0])
    low = _array([98.0, 98.0, 98.0, 98.0])
    alpha = _array([100.0, 100.0, 100.0, 100.0])
    atr = _array([1.0, 1.0, 1.0, 1.0])
    segment = trend_segments(-np.ones(4, dtype=np.int64))[0]

    assert first_touch(high, low, close, alpha, atr, segment, touch_k=0.15) == 2


def test_held_at_close_uses_atr_buffer() -> None:
    assert held_at_close(close=99.8, level=100.0, atr=1.0, direction=1, buffer=0.25)
    assert not held_at_close(close=99.7, level=100.0, atr=1.0, direction=1, buffer=0.25)
    assert held_at_close(close=100.2, level=100.0, atr=1.0, direction=-1, buffer=0.25)
    assert not held_at_close(close=100.3, level=100.0, atr=1.0, direction=-1, buffer=0.25)


def test_forward_excursion_long_and_short_are_mirrored() -> None:
    close = _array([100.0, 100.0, 100.0, 100.0])
    high = _array([100.0, 103.0, 100.0, 100.0])
    low = _array([100.0, 99.0, 100.0, 100.0])
    atr = _array([1.0, 1.0, 1.0, 1.0])

    long_mfe, long_mae = forward_excursion(
        high, low, close, atr, index=0, direction=1, horizon=3, end=3
    )
    short_mfe, short_mae = forward_excursion(
        high, low, close, atr, index=0, direction=-1, horizon=3, end=3
    )

    assert long_mfe == pytest.approx(3.0)
    assert long_mae == pytest.approx(-1.0)
    assert short_mfe == pytest.approx(1.0)
    assert short_mae == pytest.approx(-3.0)


def test_race_outcome_stop_wins_when_same_bar_hits_both() -> None:
    close = _array([100.0, 100.0])
    high = _array([100.0, 102.0])
    low = _array([100.0, 98.0])
    atr = _array([1.0, 1.0])

    assert race_outcome(
        high, low, close, atr, index=0, direction=1, target_atr=1.0, horizon=1, end=1
    ) == -1


def test_race_outcome_target_hit_first() -> None:
    close = _array([100.0, 101.5, 100.0])
    high = _array([100.0, 102.0, 100.0])
    low = _array([100.0, 100.5, 100.0])
    atr = _array([1.0, 1.0, 1.0])

    assert race_outcome(
        high, low, close, atr, index=0, direction=1, target_atr=2.0, horizon=2, end=2
    ) == 1
    assert race_outcome(
        high, low, close, atr, index=0, direction=1, target_atr=3.0, horizon=2, end=2
    ) == 0, "未触及任何屏障应为超时"


def test_flip_distance_returns_signed_atr_distance() -> None:
    sign = np.array([1, 1, -1], dtype=np.int64)
    close = _array([100.0, 101.0, 98.0])
    atr = _array([1.0, 1.0, 1.0])

    assert flip_distance(close, atr, sign, index=0, direction=1) == pytest.approx(-2.0)
    assert math.isnan(flip_distance(close, atr, sign, index=2, direction=-1))


def test_line_break_distance_measures_close_beyond_buffer() -> None:
    close = _array([100.0, 100.2, 99.4])
    atr = _array([1.0, 1.0, 1.0])

    distance = line_break_distance(
        close, atr, index=0, direction=1, level=100.0, buffer=0.5
    )

    assert distance == pytest.approx(-0.6)


def test_default_spec_is_frozen_to_documented_values() -> None:
    assert isinstance(DEFAULT_PULLBACK_SPEC, PullbackSpec)
    assert DEFAULT_PULLBACK_SPEC.touch_k == pytest.approx(0.15)
    assert DEFAULT_PULLBACK_SPEC.near_k == pytest.approx(0.6)
    assert DEFAULT_PULLBACK_SPEC.horizon == 40


def test_near_miss_index_excludes_touch_band() -> None:
    close = _array([101.0, 101.0, 101.0, 101.0])
    low = _array([101.0, 100.2, 100.5, 100.0])
    high = _array([102.0, 102.0, 102.0, 102.0])
    alpha = _array([100.0, 100.0, 100.0, 100.0])
    atr = _array([1.0, 1.0, 1.0, 1.0])
    segment = trend_segments(np.ones(4, dtype=np.int64))[0]

    assert (
        near_miss_index(high, low, close, alpha, atr, segment, touch_k=0.15, near_k=0.6)
        == 1
    )
