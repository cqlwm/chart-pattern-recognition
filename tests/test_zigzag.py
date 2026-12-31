"""zigzag 指标测试：纯函数核心 + AlphaTrend 包装器。

测试口径见 `.memory/02-domain-model.md`：
- 折点取段内极值 K 线的 low（空头段）/ high（多头段）
- 段区间含段首突破根，不含下一段突破根
- 末段折点 confirmed=False，其余 True
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.alpha_trend_indicator import alpha_trend_indicator
from chart_pattern_recognition.core.zigzag import (
    PivotKind,
    ZigzagPivot,
    build_zigzag,
    build_zigzag_segments,
    zigzag_indicator,
)


def _build(
    trend: Sequence[int | float],
    breakout: list[bool],
    high: list[float],
    low: list[float],
    datetimes: list[pd.Timestamp] | None = None,
) -> list[ZigzagPivot]:
    return build_zigzag(
        high=high,
        low=low,
        trend=trend,
        is_breakout=breakout,
        datetimes=datetimes,
    )


def _triangle_bars(n: int = 120) -> pd.DataFrame:
    """构造三角波行情，保证 MFI 反复穿越 50，产生多段 AlphaTrend 趋势。"""
    i = np.arange(n, dtype=np.float64)
    phase = np.mod(i, 12.0)
    close = 100.0 + np.where(phase <= 6.0, phase * 2.0, (12.0 - phase) * 2.0)
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=n, freq="h"),
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


# ---------------------------------------------------------------------------
# 纯函数核心
# ---------------------------------------------------------------------------


def test_empty_input_returns_no_pivots() -> None:
    assert _build([], [], [], []) == []


def test_single_segment_yields_one_unconfirmed_pivot() -> None:
    pivots = _build(
        trend=[-1, -2, -3],
        breakout=[True, False, False],
        high=[10.0, 11.0, 12.0],
        low=[9.0, 8.0, 5.0],
    )

    assert len(pivots) == 1
    pivot = pivots[0]
    assert pivot.index == 2, f"空头段最低点在 idx=2，实际 {pivot.index}"
    assert pivot.price == 5.0
    assert pivot.kind is PivotKind.LOW
    assert pivot.confirmed is False, "唯一一段没有下一段突破根，必须是临时折点"


def test_bear_pivot_is_lowest_low_and_bull_pivot_is_highest_high() -> None:
    pivots = _build(
        trend=[-1, -2, 1, 2],
        breakout=[True, False, True, False],
        high=[12.0, 13.0, 20.0, 18.0],
        low=[10.0, 4.0, 3.0, 5.0],
    )

    assert [(p.index, p.price, p.kind) for p in pivots] == [
        (1, 4.0, PivotKind.LOW),
        (2, 20.0, PivotKind.HIGH),
    ]
    assert [p.confirmed for p in pivots] == [True, False]


def test_next_breakout_bar_is_excluded_from_previous_segment() -> None:
    # idx=3 是下一段突破根且 low=1 更极端，但不能计入 idx 0..2 的空头段
    pivots = _build(
        trend=[-1, -2, -3, 1, 2, 3, 4],
        breakout=[True, False, False, True, False, False, False],
        high=[11.0, 12.0, 13.0, 15.0, 30.0, 25.0, 24.0],
        low=[10.0, 9.0, 5.0, 1.0, 20.0, 21.0, 22.0],
    )

    assert [(p.index, p.price) for p in pivots] == [(2, 5.0), (4, 30.0)]


def test_breakout_bar_itself_can_be_the_extreme() -> None:
    pivots = _build(
        trend=[-1, -2, -3],
        breakout=[True, False, False],
        high=[10.0, 11.0, 12.0],
        low=[5.0, 6.0, 7.0],
    )

    assert pivots[0].index == 0
    assert pivots[0].price == 5.0


def test_kinds_alternate_and_only_last_is_unconfirmed() -> None:
    pivots = _build(
        trend=[-1, 1, -1, 1],
        breakout=[True, True, True, True],
        high=[12.0, 20.0, 15.0, 30.0],
        low=[10.0, 5.0, 2.0, 8.0],
    )

    assert [p.kind for p in pivots] == [
        PivotKind.LOW,
        PivotKind.HIGH,
        PivotKind.LOW,
        PivotKind.HIGH,
    ]
    assert [p.confirmed for p in pivots] == [True, True, True, False]
    assert [p.price for p in pivots] == [10.0, 20.0, 2.0, 30.0]


def test_unconfirmed_pivot_has_no_confirm_index() -> None:
    pivots = _build(
        trend=[-1, -2, -3],
        breakout=[True, False, False],
        high=[10.0, 11.0, 12.0],
        low=[9.0, 8.0, 5.0],
    )

    assert pivots[0].confirmed is False
    assert pivots[0].confirm_index is None, "未闭合折点尚不可知，confirm_index 必须为 None"


def test_confirmed_pivot_records_the_next_breakout_bar() -> None:
    # 段首 = [0, 1, 2, 3]，每段一根 K 线，故段 k 的确认根就是 starts[k+1]
    pivots = _build(
        trend=[-1, 1, -1, 1],
        breakout=[True, True, True, True],
        high=[12.0, 20.0, 15.0, 30.0],
        low=[10.0, 5.0, 2.0, 8.0],
    )

    assert [p.index for p in pivots] == [0, 1, 2, 3]
    assert [p.confirm_index for p in pivots] == [1, 2, 3, None]


def test_confirm_index_is_the_breakout_bar_not_the_extreme_bar() -> None:
    # 段 0 = [0, 2]，极值落在 idx=2，但可知时刻是下一段突破根 idx=3
    pivots = _build(
        trend=[-1, -2, -3, 1, 2],
        breakout=[True, False, False, True, False],
        high=[11.0, 12.0, 13.0, 15.0, 20.0],
        low=[10.0, 9.0, 5.0, 6.0, 7.0],
    )

    assert pivots[0].index == 2
    assert pivots[0].confirm_index == 3
    assert pivots[0].index < pivots[0].confirm_index


def test_tied_extreme_picks_the_earliest_bar() -> None:
    pivots = _build(
        trend=[-1, -2, -3, -4],
        breakout=[True, False, False, False],
        high=[12.0, 13.0, 14.0, 15.0],
        low=[9.0, 5.0, 5.0, 6.0],
    )

    assert pivots[0].index == 1, "并列最低点应取最早一根"
    assert pivots[0].price == 5.0


def test_warmup_zero_trend_bars_are_ignored() -> None:
    pivots = _build(
        trend=[0, 0, -1, -2, 1, 2],
        breakout=[False, False, True, False, True, False],
        high=[10.0, 10.0, 11.0, 12.0, 20.0, 19.0],
        low=[1.0, 2.0, 3.0, 4.0, 9.0, 9.0],
    )

    assert [(p.index, p.price) for p in pivots] == [(2, 3.0), (4, 20.0)]


def test_nan_trend_with_breakout_is_ignored() -> None:
    pivots = _build(
        trend=[float("nan"), float("nan"), -1, -2],
        breakout=[True, True, True, False],
        high=[10.0, 10.0, 11.0, 12.0],
        low=[1.0, 2.0, 3.0, 2.0],
    )

    assert len(pivots) == 1
    assert pivots[0].index == 3


def test_breakout_with_zero_trend_is_ignored() -> None:
    assert _build(
        trend=[0, 0, 0],
        breakout=[True, True, False],
        high=[10.0, 11.0, 12.0],
        low=[9.0, 8.0, 7.0],
    ) == []


def test_mismatched_lengths_raise_value_error() -> None:
    with pytest.raises(ValueError, match="长度"):
        _build(
            trend=[-1, -2],
            breakout=[True, False],
            high=[10.0, 11.0],
            low=[9.0],
        )


def test_mismatched_datetime_length_raises_value_error() -> None:
    with pytest.raises(ValueError, match="长度"):
        _build(
            trend=[-1],
            breakout=[True],
            high=[10.0],
            low=[9.0],
            datetimes=[],
        )


def test_datetime_is_attached_to_the_extreme_bar() -> None:
    timestamps = [
        pd.Timestamp("2026-01-01") + pd.Timedelta(hours=i) for i in range(6)
    ]
    pivots = _build(
        trend=[-1, -2, -3, 1, 2, 3],
        breakout=[True, False, False, True, False, False],
        high=[11.0, 12.0, 13.0, 15.0, 20.0, 19.0],
        low=[10.0, 9.0, 5.0, 6.0, 7.0, 8.0],
        datetimes=timestamps,
    )

    assert pivots[0].datetime == timestamps[2]
    assert pivots[1].datetime == timestamps[4]


def test_degenerate_leg_is_preserved() -> None:
    # 多头段最高 high=8.5 低于前一个空头段最低 low=9.0，仍按原样保留
    pivots = _build(
        trend=[-1, -2, 1, 2],
        breakout=[True, False, True, False],
        high=[11.0, 10.0, 8.0, 8.5],
        low=[10.0, 9.0, 7.0, 6.0],
    )

    assert [(p.index, p.price, p.kind) for p in pivots] == [
        (1, 9.0, PivotKind.LOW),
        (3, 8.5, PivotKind.HIGH),
    ]


def test_repeated_calls_are_deterministic() -> None:
    trend = [-1, -2, 1, 2]
    breakout = [True, False, True, False]
    high = [12.0, 13.0, 20.0, 18.0]
    low = [10.0, 4.0, 3.0, 5.0]

    assert _build(trend, breakout, high, low) == _build(trend, breakout, high, low)


# ---------------------------------------------------------------------------
# AlphaTrend 包装器
# ---------------------------------------------------------------------------


def test_zigzag_indicator_writes_line_column_without_mutating_input() -> None:
    df = _triangle_bars()
    original_columns = list(df.columns)

    result = zigzag_indicator(df)

    assert "zigzag" in result.df.columns
    assert list(df.columns) == original_columns, "不得向入参 DataFrame 写入指标列"
    assert result.df is not df
    assert len(result.pivots) >= 2, "三角波行情应产生多段趋势"

    line = result.df["zigzag"].to_numpy(dtype=np.float64)
    pivot_positions = [p.index for p in result.pivots]
    assert np.flatnonzero(~np.isnan(line)).tolist() == pivot_positions
    assert [float(line[p.index]) for p in result.pivots] == [
        p.price for p in result.pivots
    ]


def test_zigzag_indicator_pivots_follow_domain_invariants() -> None:
    result = zigzag_indicator(_triangle_bars())
    pivots = result.pivots

    assert all(
        prev.kind is not cur.kind for prev, cur in itertools.pairwise(pivots)
    ), "折点方向必须交替"
    assert [p.index for p in pivots] == sorted({p.index for p in pivots}), (
        "折点位置必须严格递增"
    )
    assert [p.confirmed for p in pivots] == [True] * (len(pivots) - 1) + [False]

    for pivot in pivots:
        row = result.df.iloc[pivot.index]
        expected = row["low"] if pivot.kind is PivotKind.LOW else row["high"]
        assert pivot.price == expected, f"idx={pivot.index} 折点价格应为段内极值"
        assert pivot.datetime == row["datetime"]

        if pivot.confirmed:
            assert pivot.confirm_index is not None
            assert pivot.index < pivot.confirm_index, (
                f"idx={pivot.index} 的确认根 {pivot.confirm_index} 必须晚于极值根"
            )
        else:
            assert pivot.confirm_index is None


def test_pivot_sequence_is_pinned_on_a_fixed_fixture() -> None:
    """特征化测试：固定夹具上的折点必须逐值稳定。

    换指标实现时这条会第一时间变红——否则"结构看起来没变"的静默漂移
    只能靠肉眼发现。
    """
    result = zigzag_indicator(_triangle_bars())

    assert len(result.pivots) == 18
    assert [
        (p.index, p.price, int(p.kind), p.confirm_index)
        for p in result.pivots[:6]
    ] == [
        (18, 113.0, 1, 23),
        (24, 99.0, -1, 29),
        (30, 113.0, 1, 35),
        (36, 99.0, -1, 41),
        (42, 113.0, 1, 47),
        (48, 99.0, -1, 53),
    ]


def test_zigzag_indicator_matches_core_on_alpha_trend_columns() -> None:
    df = _triangle_bars()
    enriched = alpha_trend_indicator(df)
    expected = build_zigzag(
        high=enriched["high"],
        low=enriched["low"],
        trend=enriched["trend"],
        is_breakout=enriched["is_breakout"],
        datetimes=[pd.Timestamp(v) for v in enriched["datetime"]],
    )

    assert zigzag_indicator(df).pivots == expected


# ---------------------------------------------------------------------------
# 段视图：ZigzagSegment
# ---------------------------------------------------------------------------


def test_segments_cover_bars_with_shared_boundaries() -> None:
    segments = build_zigzag_segments(
        high=[12.0, 13.0, 20.0, 18.0, 17.0, 16.0, 15.0],
        low=[10.0, 4.0, 3.0, 5.0, 6.0, 2.0, 1.0],
        trend=[-1, -2, 1, 2, 3, -1, -2],
        is_breakout=[True, False, True, False, False, True, False],
    )

    assert [(s.start_index, s.end_index) for s in segments] == [(0, 1), (2, 4), (5, 6)]
    assert [s.pivot.index for s in segments] == [1, 2, 6]
    assert [s.pivot.kind for s in segments] == [
        PivotKind.LOW,
        PivotKind.HIGH,
        PivotKind.LOW,
    ]
    assert [s.pivot.confirmed for s in segments] == [True, True, False]


def test_segment_boundaries_are_adjacent_and_confirm_index_is_next_start() -> None:
    segments = build_zigzag_segments(
        high=[12.0, 13.0, 20.0, 18.0, 17.0, 16.0, 15.0],
        low=[10.0, 4.0, 3.0, 5.0, 6.0, 2.0, 1.0],
        trend=[-1, -2, 1, 2, 3, -1, -2],
        is_breakout=[True, False, True, False, False, True, False],
    )

    for left, right in itertools.pairwise(segments):
        assert left.end_index + 1 == right.start_index
        assert left.pivot.confirm_index == right.start_index


def test_segments_and_pivots_are_one_to_one() -> None:
    high = [12.0, 13.0, 20.0, 18.0, 17.0, 16.0, 15.0]
    low = [10.0, 4.0, 3.0, 5.0, 6.0, 2.0, 1.0]
    trend = [-1, -2, 1, 2, 3, -1, -2]
    breakout = [True, False, True, False, False, True, False]

    segments = build_zigzag_segments(high, low, trend, breakout)
    pivots = build_zigzag(high, low, trend, breakout)

    assert [s.pivot for s in segments] == pivots


def test_zigzag_indicator_exposes_segments_matching_pivots() -> None:
    result = zigzag_indicator(_triangle_bars())

    assert len(result.segments) == len(result.pivots)
    assert [s.pivot for s in result.segments] == result.pivots
    assert result.segments[-1].end_index == len(result.df) - 1
    assert result.segments[-1].pivot.confirmed is False
    assert all(
        s.end_index == s.pivot.confirm_index - 1
        for s in result.segments
        if s.pivot.confirm_index is not None
    )
