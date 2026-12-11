"""缠论背驰与三类买卖点的纯函数测试。

口径见 `.memory/55-chanlun-indicator-spec.md`：

- 趋势背驰 A/C 取中枢前后顺趋势方向的最近/第一条线段；C 创新极值且面积更小。
- 盘整背驰比较中枢内首尾同向线段；C 不破中枢极值，仅辅助标注。
- 1 买/1 卖来自趋势背驰；2 买/2 卖只认第一次笔回调；3 买/3 卖只认第一次线段回试。
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

import numpy as np
import pytest

from chart_pattern_recognition.analysis.chanlun import (
    Bi,
    BiDirection,
    ChanlunSignal,
    Divergence,
    DivergenceKind,
    Segment,
    SignalKind,
    Zhongshu,
    ZhongshuRelation,
    build_divergences,
    build_signals,
)


def _make_segments(prices: Sequence[float], *, step: int = 10) -> list[Segment]:
    """由交替价格序列构造连续线段；每段固定 3 笔。"""
    segments: list[Segment] = []
    for position, (start_price, end_price) in enumerate(pairwise(prices)):
        start_index = position * step
        end_index = start_index + step
        direction = (
            BiDirection.UP if end_price > start_price else BiDirection.DOWN
        )
        segments.append(
            Segment(
                start_index=start_index,
                end_index=end_index,
                start_price=start_price,
                end_price=end_price,
                direction=direction,
                bi_start=position * 3,
                bi_end=position * 3 + 2,
                bi_count=3,
                confirmed=True,
                known_index=end_index + 1,
            )
        )
    return segments


def _make_zhongshu(
    segments: Sequence[Segment],
    start: int,
    end: int,
    *,
    zg: float,
    zd: float,
    gg: float,
    dd: float,
    relation: ZhongshuRelation,
) -> Zhongshu:
    return Zhongshu(
        start_index=segments[start].start_index,
        end_index=segments[end].end_index,
        zg=zg,
        zd=zd,
        gg=gg,
        dd=dd,
        segment_start=start,
        segment_end=end,
        segment_count=end - start + 1,
        relation=relation,
        confirmed=True,
        known_index=segments[start + 2].known_index,
    )


def _hist(
    length: int, fills: Sequence[tuple[Segment, float]]
) -> np.ndarray:
    values = np.zeros(length, dtype=np.float64)
    for segment, value in fills:
        values[segment.start_index : segment.end_index + 1] = value
    return values


def _bi(
    start_index: int,
    end_index: int,
    start_price: float,
    end_price: float,
) -> Bi:
    direction = (
        BiDirection.UP if end_price > start_price else BiDirection.DOWN
    )
    return Bi(
        start_index=start_index,
        end_index=end_index,
        start_price=start_price,
        end_price=end_price,
        direction=direction,
        confirmed=True,
        known_index=end_index + 1,
    )


def _up_trend_case() -> tuple[list[Segment], list[Zhongshu]]:
    segments = _make_segments([10, 30, 20, 28, 24, 32, 26, 50])
    z_prev = _make_zhongshu(
        segments,
        0,
        2,
        zg=28,
        zd=20,
        gg=30,
        dd=10,
        relation=ZhongshuRelation.NONE,
    )
    z_curr = _make_zhongshu(
        segments,
        3,
        5,
        zg=28,
        zd=26,
        gg=32,
        dd=24,
        relation=ZhongshuRelation.UP_TREND,
    )
    return segments, [z_prev, z_curr]


def _down_trend_case() -> tuple[list[Segment], list[Zhongshu]]:
    segments = _make_segments([50, 30, 40, 32, 36, 28, 34, 10])
    z_prev = _make_zhongshu(
        segments,
        0,
        2,
        zg=40,
        zd=32,
        gg=50,
        dd=30,
        relation=ZhongshuRelation.NONE,
    )
    z_curr = _make_zhongshu(
        segments,
        3,
        5,
        zg=34,
        zd=32,
        gg=36,
        dd=28,
        relation=ZhongshuRelation.DOWN_TREND,
    )
    return segments, [z_prev, z_curr]


def test_trend_divergence_up_compares_a_and_c_areas() -> None:
    segments, zhongshus = _up_trend_case()
    hist = _hist(
        segments[-1].end_index + 1,
        [(segments[2], 1.0), (segments[6], 0.5)],
    )

    divergences = build_divergences(segments, zhongshus, hist)

    assert len(divergences) == 1
    divergence = divergences[0]
    assert divergence.kind is DivergenceKind.TREND
    assert divergence.direction is BiDirection.UP
    assert divergence.index == 70
    assert divergence.price == 50
    assert divergence.area_a == pytest.approx(11.0)
    assert divergence.area_c == pytest.approx(5.5)
    assert divergence.ratio == pytest.approx(0.5)
    assert divergence.known_index == 71


def test_trend_divergence_down_compares_a_and_c_areas() -> None:
    segments, zhongshus = _down_trend_case()
    hist = _hist(
        segments[-1].end_index + 1,
        [(segments[2], -1.0), (segments[6], -0.5)],
    )

    divergences = build_divergences(segments, zhongshus, hist)

    assert len(divergences) == 1
    divergence = divergences[0]
    assert divergence.kind is DivergenceKind.TREND
    assert divergence.direction is BiDirection.DOWN
    assert divergence.index == 70
    assert divergence.price == 10
    assert divergence.area_a == pytest.approx(11.0)
    assert divergence.area_c == pytest.approx(5.5)
    assert divergence.known_index == 71


def test_trend_divergence_requires_new_extreme() -> None:
    segments = _make_segments([10, 30, 20, 28, 24, 32, 26, 27])
    z_prev = _make_zhongshu(
        segments,
        0,
        2,
        zg=28,
        zd=20,
        gg=30,
        dd=10,
        relation=ZhongshuRelation.NONE,
    )
    z_curr = _make_zhongshu(
        segments,
        3,
        5,
        zg=28,
        zd=26,
        gg=32,
        dd=24,
        relation=ZhongshuRelation.UP_TREND,
    )
    hist = _hist(
        segments[-1].end_index + 1,
        [(segments[2], 1.0), (segments[6], 0.5)],
    )

    assert build_divergences(segments, [z_prev, z_curr], hist) == ()


def test_trend_divergence_requires_smaller_c_area() -> None:
    segments, zhongshus = _up_trend_case()
    hist = _hist(
        segments[-1].end_index + 1,
        [(segments[2], 0.5), (segments[6], 1.0)],
    )

    assert build_divergences(segments, zhongshus, hist) == ()


def test_trend_divergence_skips_nan_area() -> None:
    segments, zhongshus = _up_trend_case()
    hist = _hist(
        segments[-1].end_index + 1,
        [(segments[2], 1.0), (segments[6], 0.5)],
    )
    hist[25] = np.nan

    assert build_divergences(segments, zhongshus, hist) == ()


def test_consolidation_divergence_requires_c_not_breaking_extreme() -> None:
    segments = _make_segments([10, 30, 20, 28, 22, 27])
    zhongshu = _make_zhongshu(
        segments,
        0,
        4,
        zg=28,
        zd=20,
        gg=30,
        dd=10,
        relation=ZhongshuRelation.NONE,
    )
    hist = _hist(
        segments[-1].end_index + 1,
        [(segments[0], 1.0), (segments[4], 0.4)],
    )

    divergences = build_divergences(segments, [zhongshu], hist)

    assert len(divergences) == 1
    divergence = divergences[0]
    assert divergence.kind is DivergenceKind.CONSOLIDATION
    assert divergence.direction is BiDirection.UP
    assert divergence.index == 50
    assert divergence.price == 27
    assert divergence.area_a == pytest.approx(11.0)
    assert divergence.area_c == pytest.approx(4.4)
    assert divergence.ratio == pytest.approx(0.4)


def test_build_divergences_empty_inputs() -> None:
    assert build_divergences([], [], np.zeros(0, dtype=np.float64)) == ()


def test_buy1_and_buy2_from_down_trend_divergence() -> None:
    divergence = Divergence(
        index=70,
        price=20,
        kind=DivergenceKind.TREND,
        direction=BiDirection.DOWN,
        area_a=11.0,
        area_c=5.5,
        ratio=0.5,
        known_index=71,
    )
    bis = [
        _bi(70, 80, 20, 25),
        _bi(80, 90, 25, 22),
    ]

    signals = build_signals(bis, [], [], [divergence])

    assert [(signal.kind, signal.index, signal.price) for signal in signals] == [
        (SignalKind.BUY1, 70, 20),
        (SignalKind.BUY2, 90, 22),
    ]
    assert [signal.source for signal in signals] == ["divergence", "bi"]
    assert [signal.known_index for signal in signals] == [71, 91]


def test_buy2_is_invalid_when_pullback_breaks_low() -> None:
    divergence = Divergence(
        index=70,
        price=20,
        kind=DivergenceKind.TREND,
        direction=BiDirection.DOWN,
        area_a=11.0,
        area_c=5.5,
        ratio=0.5,
        known_index=71,
    )
    bis = [
        _bi(70, 80, 20, 25),
        _bi(80, 90, 25, 15),
    ]

    signals = build_signals(bis, [], [], [divergence])

    assert [signal.kind for signal in signals] == [SignalKind.BUY1]


def test_sell1_and_sell2_from_up_trend_divergence() -> None:
    divergence = Divergence(
        index=70,
        price=50,
        kind=DivergenceKind.TREND,
        direction=BiDirection.UP,
        area_a=11.0,
        area_c=5.5,
        ratio=0.5,
        known_index=71,
    )
    bis = [
        _bi(70, 80, 50, 45),
        _bi(80, 90, 45, 49),
    ]

    signals = build_signals(bis, [], [], [divergence])

    assert [(signal.kind, signal.index, signal.price) for signal in signals] == [
        (SignalKind.SELL1, 70, 50),
        (SignalKind.SELL2, 90, 49),
    ]


def test_sell2_is_invalid_when_pullback_breaks_high() -> None:
    divergence = Divergence(
        index=70,
        price=50,
        kind=DivergenceKind.TREND,
        direction=BiDirection.UP,
        area_a=11.0,
        area_c=5.5,
        ratio=0.5,
        known_index=71,
    )
    bis = [
        _bi(70, 80, 50, 45),
        _bi(80, 90, 45, 51),
    ]

    signals = build_signals(bis, [], [], [divergence])

    assert [signal.kind for signal in signals] == [SignalKind.SELL1]


def test_buy3_after_up_break_and_hold() -> None:
    segments = _make_segments([10, 30, 20, 28, 26, 35, 30])
    zhongshu = _make_zhongshu(
        segments,
        0,
        2,
        zg=28,
        zd=20,
        gg=30,
        dd=10,
        relation=ZhongshuRelation.NONE,
    )

    signals = build_signals([], segments, [zhongshu], [])

    assert len(signals) == 1
    signal = signals[0]
    assert signal.kind is SignalKind.BUY3
    assert signal.index == 60
    assert signal.price == 30
    assert signal.source == "zhongshu"
    assert signal.known_index == 61


def test_buy3_invalid_when_pullback_reenters() -> None:
    segments = _make_segments([10, 30, 20, 28, 26, 35, 27])
    zhongshu = _make_zhongshu(
        segments,
        0,
        2,
        zg=28,
        zd=20,
        gg=30,
        dd=10,
        relation=ZhongshuRelation.NONE,
    )

    assert build_signals([], segments, [zhongshu], []) == ()


def test_sell3_after_down_break_and_hold() -> None:
    segments = _make_segments([50, 30, 40, 32, 34, 20, 28])
    zhongshu = _make_zhongshu(
        segments,
        0,
        2,
        zg=40,
        zd=32,
        gg=50,
        dd=30,
        relation=ZhongshuRelation.NONE,
    )

    signals = build_signals([], segments, [zhongshu], [])

    assert len(signals) == 1
    signal = signals[0]
    assert signal.kind is SignalKind.SELL3
    assert signal.index == 60
    assert signal.price == 28
    assert signal.known_index == 61


def test_sell3_invalid_when_pullback_reenters() -> None:
    segments = _make_segments([50, 30, 40, 32, 34, 20, 33])
    zhongshu = _make_zhongshu(
        segments,
        0,
        2,
        zg=40,
        zd=32,
        gg=50,
        dd=30,
        relation=ZhongshuRelation.NONE,
    )

    assert build_signals([], segments, [zhongshu], []) == ()


def test_signals_are_sorted_and_idempotent() -> None:
    divergence = Divergence(
        index=70,
        price=20,
        kind=DivergenceKind.TREND,
        direction=BiDirection.DOWN,
        area_a=11.0,
        area_c=5.5,
        ratio=0.5,
        known_index=71,
    )
    bis = [
        _bi(70, 80, 20, 25),
        _bi(80, 90, 25, 22),
    ]
    segments = _make_segments([10, 30, 20, 28, 26, 35, 30])
    zhongshu = _make_zhongshu(
        segments,
        0,
        2,
        zg=28,
        zd=20,
        gg=30,
        dd=10,
        relation=ZhongshuRelation.NONE,
    )

    first = build_signals(bis, segments, [zhongshu], [divergence])
    second = build_signals(bis, segments, [zhongshu], [divergence])

    assert first == second
    assert isinstance(first[0], ChanlunSignal)
    assert [signal.index for signal in first] == [60, 70, 90]
