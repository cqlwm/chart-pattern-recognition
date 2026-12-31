"""摆动点测试：分形判定、可知时刻、幅度过滤与未来污染。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.swings import (
    DEFAULT_SWING_SPEC,
    SwingSpec,
    detect_swings,
    first_pierce_map,
    swings_visible_at,
)
from chart_pattern_recognition.core.zigzag import PivotKind


def _frame(highs: Sequence[float], lows: Sequence[float]) -> pd.DataFrame:
    close = [(h + low) / 2.0 for h, low in zip(highs, lows, strict=True)]
    return pd.DataFrame(
        {
            "time": np.arange(len(highs), dtype=np.int64) * 3600,
            "open": close,
            "high": highs,
            "low": lows,
            "close": close,
            "volume": np.ones(len(highs), dtype=np.float64),
        }
    )


def _atr(n: int, value: float = 1.0) -> np.ndarray:
    return np.full(n, value, dtype=np.float64)


_SPEC = SwingSpec(min_amplitude_atr=0.0)


def test_detects_swing_high_and_low() -> None:
    highs = [10, 9, 8, 9, 10, 11, 13, 11, 10, 9, 8, 9, 10, 11]
    lows = [9, 8, 7, 8, 9, 10, 12, 10, 9, 8, 7, 8, 9, 10]
    swings = detect_swings(_frame(highs, lows), _atr(14), spec=_SPEC)

    assert [(s.index, s.kind, s.price) for s in swings] == [
        (6, PivotKind.HIGH, 13.0),
        (10, PivotKind.LOW, 7.0),
    ], "首个反向前无参照的低点被丢弃，其余为 index=6 的高点与 index=10 的低点"


def test_confirm_index_is_index_plus_right_bars() -> None:
    highs = [10, 9, 8, 9, 10, 11, 13, 11, 10, 9, 8, 9, 10, 11]
    lows = [9, 8, 7, 8, 9, 10, 12, 10, 9, 8, 7, 8, 9, 10]
    swings = detect_swings(_frame(highs, lows), _atr(14), spec=_SPEC)

    assert all(s.confirm_index == s.index + 2 for s in swings), "确认时刻必须是极值根之后两根"


def test_right_edge_is_not_confirmed() -> None:
    frame = _frame([1, 2, 3, 2], [0, 1, 2, 1])

    assert detect_swings(frame, _atr(4), spec=_SPEC) == (), "右侧不足 right_bars 的极值不得产出"


def test_plateau_is_not_a_swing() -> None:
    frame = _frame([1, 2, 3, 3, 2, 1], [0, 1, 2, 2, 1, 0])

    assert detect_swings(frame, _atr(6), spec=_SPEC) == (), "两侧严格比较，等高点在 smc-v1 不成点"


def test_swings_visible_at_respects_confirm_index() -> None:
    highs = [10, 9, 8, 9, 10, 11, 13, 11, 10, 9, 8, 9, 10, 11]
    lows = [9, 8, 7, 8, 9, 10, 12, 10, 9, 8, 7, 8, 9, 10]
    swings = detect_swings(_frame(highs, lows), _atr(14), spec=_SPEC)

    assert [s.index for s in swings_visible_at(swings, 9)] == [6], "低点确认于 12，9 时不可见"
    assert [s.index for s in swings_visible_at(swings, 12)] == [6, 10]


def test_amplitude_filter_uses_previous_opposite_swing() -> None:
    # 低点 9.8 在 index=2，随后高点 10.2 在 index=5，距离 0.4 ATR。
    frame = _frame(
        [10.1, 10.0, 9.9, 10.0, 10.1, 10.2, 10.1, 10.0, 9.9],
        [10.0, 9.9, 9.8, 9.9, 10.0, 10.1, 10.0, 9.9, 9.8],
    )
    atr = _atr(9, 1.0)

    assert detect_swings(frame, atr, spec=SwingSpec(min_amplitude_atr=0.5)) == (), (
        "0.4 ATR 的振幅应被 0.5 ATR 阈值过滤"
    )
    assert [s.index for s in detect_swings(
        frame, atr, spec=SwingSpec(min_amplitude_atr=0.1)
    )] == [5], "放宽阈值后同一高点应保留"


def test_amplitude_is_measured_at_confirm_bar() -> None:
    frame = _frame(
        [10.1, 10.0, 9.9, 10.0, 10.1, 10.2, 10.1, 10.0, 9.9],
        [10.0, 9.9, 9.8, 9.9, 10.0, 10.1, 10.0, 9.9, 9.8],
    )
    atr = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.0, 2.0], dtype=np.float64)

    assert detect_swings(frame, atr, spec=SwingSpec(min_amplitude_atr=0.25)) == (), (
        "振幅 = 0.4 / ATR[confirm=7] = 0.2，被 0.25 阈值挡住"
    )
    kept = detect_swings(frame, atr, spec=SwingSpec(min_amplitude_atr=0.15))
    assert [s.index for s in kept] == [5], "略低于 0.2 的阈值应保留该点"
    assert kept[0].amplitude_atr == pytest.approx(0.2)


def test_future_bars_do_not_change_confirmed_swings() -> None:
    highs = [10, 9, 8, 9, 10, 11, 13, 11, 10, 9, 8, 9, 10, 11]
    lows = [9, 8, 7, 8, 9, 10, 12, 10, 9, 8, 7, 8, 9, 10]
    base = detect_swings(_frame(highs, lows), _atr(14), spec=_SPEC)

    poisoned_highs = highs + [100, 101, 102]
    poisoned_lows = lows + [90, 91, 92]
    extended = detect_swings(_frame(poisoned_highs, poisoned_lows), _atr(17), spec=_SPEC)

    settled = tuple(s for s in extended if s.confirm_index <= 13)
    assert settled == base, "追加未来 K 线不得改变已确认的摆动点"


def test_empty_or_short_input_returns_empty() -> None:
    assert detect_swings(_frame([], []), np.array([], dtype=np.float64), spec=_SPEC) == ()
    assert detect_swings(_frame([1, 2], [0, 1]), _atr(2), spec=_SPEC) == ()


def test_atr_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="atr"):
        detect_swings(_frame([1, 2, 3], [0, 1, 2]), _atr(4), spec=_SPEC)


def test_spec_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="version"):
        SwingSpec(version="")
    with pytest.raises(ValueError, match="left_bars"):
        SwingSpec(left_bars=0)
    with pytest.raises(ValueError, match="right_bars"):
        SwingSpec(right_bars=0)
    with pytest.raises(ValueError, match="min_amplitude_atr"):
        SwingSpec(min_amplitude_atr=-0.1)


def test_detection_is_idempotent() -> None:
    highs = [10, 9, 8, 9, 10, 11, 13, 11, 10, 9, 8, 9, 10, 11]
    lows = [9, 8, 7, 8, 9, 10, 12, 10, 9, 8, 7, 8, 9, 10]
    frame = _frame(highs, lows)

    first = detect_swings(frame, _atr(14), spec=_SPEC)
    second = detect_swings(frame, _atr(14), spec=_SPEC)

    assert first == second, "同一输入必须给出同一摆动点序列"


def test_default_spec_is_smc_v1() -> None:
    assert DEFAULT_SWING_SPEC.version == "smc-v1"
    assert DEFAULT_SWING_SPEC.left_bars == 2
    assert DEFAULT_SWING_SPEC.right_bars == 2
    assert DEFAULT_SWING_SPEC.min_amplitude_atr == 0.5


def test_first_pierce_map_records_first_break_after_confirm() -> None:
    frame = _frame(
        [10, 11, 12, 11, 10, 9, 8, 9, 10, 11, 12, 11],
        [9, 10, 11, 10, 9, 8, 7, 8, 9, 6, 10, 9],
    )
    atr = _atr(12)
    swings = detect_swings(frame, atr, spec=SwingSpec(min_amplitude_atr=0.0))

    pierce = first_pierce_map(
        swings,
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
    )

    assert pierce == {(6, PivotKind.LOW): 9}, "低点 7 在 index=6，confirm=8，首次跌破在 index=9"


def test_first_pierce_map_ignores_bars_before_confirm() -> None:
    frame = _frame([10, 11, 12, 11, 10, 9, 8, 7, 6], [9, 10, 11, 10, 9, 8, 7, 6, 5])
    atr = _atr(9)
    swings = detect_swings(frame, atr, spec=SwingSpec(min_amplitude_atr=0.0))

    pierce = first_pierce_map(
        swings,
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
    )

    assert pierce == {}, "确认根之后已无 K 线，不能记到确认之前的走势上"


def test_first_pierce_map_requires_strict_break() -> None:
    frame = _frame(
        [10, 11, 12, 11, 10, 9, 8, 9, 10],
        [9, 10, 11, 10, 9, 7, 8, 7, 7],
    )
    atr = _atr(9)
    swings = detect_swings(frame, atr, spec=SwingSpec(min_amplitude_atr=0.0))

    pierce = first_pierce_map(
        swings,
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
    )

    assert (5, PivotKind.LOW) not in pierce, "等于区间价不算刺破，必须严格小于"


def test_first_pierce_map_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="high / low"):
        first_pierce_map((), [1.0, 2.0], [1.0])


def test_one_pierce_per_swing_even_on_outside_bar() -> None:
    # index=8 同时是摆动高点（20）与低点（3），两者在不同 K 线被刺破。
    frame = _frame(
        [10, 11, 12, 11, 10, 15, 12, 11, 20, 12, 18, 17, 25, 26, 27],
        [6, 7, 6, 5, 6, 9, 8, 7, 3, 7, 8, 7, 6, 2, 5],
    )
    swings = detect_swings(frame, _atr(15), spec=SwingSpec(min_amplitude_atr=0.0))

    pierce = first_pierce_map(
        swings,
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
    )

    assert pierce[(8, PivotKind.HIGH)] == 12, "高点在 index=12 被 25 刺破"
    assert pierce[(8, PivotKind.LOW)] == 13, "低点在 index=13 被 2 刺破"
