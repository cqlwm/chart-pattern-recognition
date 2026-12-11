"""缠论中枢（Zhongshu）与走势（TrendSpan）的纯函数测试。

口径见 `.memory/55-chanlun-indicator-spec.md`：

- 中枢 = 3 条连续已确认线段的重叠区间；ZG/ZD 由前三段确定，延伸只更新 GG/DD。
- 后续线段与 [ZD, ZG] 有重叠则延伸，否则成为离开段；下一中枢从离开段开始找。
- 关系：后 DD > 前 GG 为 up_trend，后 GG < 前 DD 为 down_trend，其余为 expansion。
- 走势：连续同向趋势关系合并为趋势段；未被趋势覆盖的中枢合并为盘整段。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise

import pytest

from chart_pattern_recognition.analysis.chanlun import (
    BiDirection,
    Segment,
    TrendKind,
    Zhongshu,
    ZhongshuRelation,
    build_trends,
    build_zhongshus,
    zhongshu_relation,
)


def _make_segments(prices: Sequence[float]) -> list[Segment]:
    """由交替价格序列构造连续线段；每段固定 3 笔。"""
    segments: list[Segment] = []
    for position, (start_price, end_price) in enumerate(pairwise(prices)):
        start_index = position * 100
        end_index = start_index + 100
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


def _zhongshu(
    position: int,
    relation: ZhongshuRelation,
    *,
    gg: float = 30.0,
    dd: float = 10.0,
) -> Zhongshu:
    """构造用于走势分组测试的中枢；ZG/ZD 取 GG/DD 以保持区间不变式。"""
    start_index = position * 100
    end_index = start_index + 100
    return Zhongshu(
        start_index=start_index,
        end_index=end_index,
        zg=gg,
        zd=dd,
        gg=gg,
        dd=dd,
        segment_start=position * 3,
        segment_end=position * 3 + 2,
        segment_count=3,
        relation=relation,
        confirmed=True,
        known_index=end_index + 1,
    )


def test_builds_zhongshu_from_three_overlapping_segments() -> None:
    segments = _make_segments([10, 30, 20, 28])

    zhongshus = build_zhongshus(segments)

    assert len(zhongshus) == 1
    zhongshu = zhongshus[0]
    assert zhongshu.start_index == 0
    assert zhongshu.end_index == 300
    assert zhongshu.zg == 28
    assert zhongshu.zd == 20
    assert zhongshu.gg == 30
    assert zhongshu.dd == 10
    assert zhongshu.segment_start == 0
    assert zhongshu.segment_end == 2
    assert zhongshu.segment_count == 3
    assert zhongshu.relation is ZhongshuRelation.NONE
    assert zhongshu.confirmed is True
    assert zhongshu.known_index == segments[2].known_index


def test_extends_zhongshu_and_excludes_leaving_segment() -> None:
    segments = _make_segments([10, 30, 20, 28, 22, 27, 24, 40, 35])

    zhongshus = build_zhongshus(segments)

    assert len(zhongshus) == 1
    zhongshu = zhongshus[0]
    assert zhongshu.segment_start == 0
    assert zhongshu.segment_end == 6
    assert zhongshu.segment_count == 7
    assert zhongshu.zg == 28
    assert zhongshu.zd == 20
    assert zhongshu.gg == 40
    assert zhongshu.dd == 10
    assert zhongshu.end_index == segments[6].end_index
    assert zhongshu.known_index == segments[2].known_index


def test_skips_non_overlapping_head_and_starts_later() -> None:
    segments = _make_segments([20, 30, 10, 15, 5])

    zhongshus = build_zhongshus(segments)

    assert len(zhongshus) == 1
    zhongshu = zhongshus[0]
    assert zhongshu.segment_start == 1
    assert zhongshu.segment_end == 3
    assert zhongshu.segment_count == 3
    assert zhongshu.start_index == segments[1].start_index
    assert zhongshu.end_index == segments[3].end_index
    assert zhongshu.zg == 15
    assert zhongshu.zd == 10
    assert zhongshu.gg == 30
    assert zhongshu.dd == 5


def test_second_zhongshu_gets_up_trend_relation() -> None:
    segments = _make_segments([10, 30, 20, 28, 21, 35, 30, 40, 32])

    zhongshus = build_zhongshus(segments)

    assert len(zhongshus) == 2
    first, second = zhongshus
    assert first.segment_end == 4
    assert first.gg == 35
    assert second.segment_start == 5
    assert second.segment_end == 7
    assert second.zg == 35
    assert second.zd == 32
    assert second.gg == 40
    assert second.dd == 30
    assert second.relation is ZhongshuRelation.UP_TREND
    assert second.start_index == segments[5].start_index
    assert second.end_index == segments[7].end_index


def test_empty_or_too_few_segments_return_empty() -> None:
    assert build_zhongshus([]) == ()
    assert build_zhongshus(_make_segments([10, 30, 20])) == ()
    assert build_zhongshus(_make_segments([20, 30, 10, 15])) == ()


def test_zhongshu_relation_compares_ranges() -> None:
    previous = _zhongshu(0, ZhongshuRelation.NONE, gg=30.0, dd=10.0)

    assert zhongshu_relation(None, zg=30.0, zd=10.0) is ZhongshuRelation.NONE
    assert (
        zhongshu_relation(previous, zg=50.0, zd=35.0)
        is ZhongshuRelation.UP_TREND
    )
    assert (
        zhongshu_relation(previous, zg=5.0, zd=-5.0)
        is ZhongshuRelation.DOWN_TREND
    )
    assert (
        zhongshu_relation(previous, zg=35.0, zd=25.0)
        is ZhongshuRelation.EXPANSION
    )
    assert (
        zhongshu_relation(previous, zg=40.0, zd=30.0)
        is ZhongshuRelation.EXPANSION
    )
    assert (
        zhongshu_relation(previous, zg=10.0, zd=5.0)
        is ZhongshuRelation.EXPANSION
    )


def test_build_trends_groups_up_run() -> None:
    zhongshus = [
        _zhongshu(0, ZhongshuRelation.NONE),
        _zhongshu(1, ZhongshuRelation.UP_TREND, gg=50.0, dd=35.0),
        _zhongshu(2, ZhongshuRelation.UP_TREND, gg=70.0, dd=55.0),
    ]

    spans = build_trends(zhongshus)

    assert len(spans) == 1
    span = spans[0]
    assert span.kind is TrendKind.UP
    assert span.zhongshu_start == 0
    assert span.zhongshu_end == 2
    assert span.zhongshu_count == 3
    assert span.start_index == 0
    assert span.end_index == 300
    assert span.known_index == 301


def test_build_trends_reversal_shares_boundary() -> None:
    zhongshus = [
        _zhongshu(0, ZhongshuRelation.NONE),
        _zhongshu(1, ZhongshuRelation.UP_TREND, gg=50.0, dd=35.0),
        _zhongshu(2, ZhongshuRelation.DOWN_TREND, gg=20.0, dd=5.0),
    ]

    spans = build_trends(zhongshus)

    assert [span.kind for span in spans] == [TrendKind.UP, TrendKind.DOWN]
    assert [(span.zhongshu_start, span.zhongshu_end) for span in spans] == [
        (0, 1),
        (1, 2),
    ]


def test_build_trends_groups_overlapping_zhongshus_as_consolidation() -> None:
    zhongshus = [
        _zhongshu(0, ZhongshuRelation.NONE),
        _zhongshu(1, ZhongshuRelation.EXPANSION),
        _zhongshu(2, ZhongshuRelation.EXPANSION),
    ]

    spans = build_trends(zhongshus)

    assert len(spans) == 1
    span = spans[0]
    assert span.kind is TrendKind.CONSOLIDATION
    assert span.zhongshu_start == 0
    assert span.zhongshu_end == 2
    assert span.zhongshu_count == 3


def test_build_trends_leaves_uncovered_head_as_consolidation() -> None:
    zhongshus = [
        _zhongshu(0, ZhongshuRelation.NONE),
        _zhongshu(1, ZhongshuRelation.EXPANSION),
        _zhongshu(2, ZhongshuRelation.UP_TREND, gg=50.0, dd=35.0),
        _zhongshu(3, ZhongshuRelation.UP_TREND, gg=70.0, dd=55.0),
    ]

    spans = build_trends(zhongshus)

    assert [
        (span.kind, span.zhongshu_start, span.zhongshu_end) for span in spans
    ] == [
        (TrendKind.CONSOLIDATION, 0, 0),
        (TrendKind.UP, 1, 3),
    ]


def test_build_trends_single_zhongshu_is_consolidation() -> None:
    spans = build_trends([_zhongshu(0, ZhongshuRelation.NONE)])

    assert len(spans) == 1
    assert spans[0].kind is TrendKind.CONSOLIDATION
    assert spans[0].zhongshu_count == 1


def test_build_trends_empty() -> None:
    assert build_trends([]) == ()


def test_rejects_unconfirmed_segment() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[0] = replace(segments[0], confirmed=False)

    with pytest.raises(ValueError, match="已确认线段"):
        build_zhongshus(segments)


def test_rejects_missing_known_index() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[0] = replace(segments[0], known_index=None)

    with pytest.raises(ValueError, match="known_index"):
        build_zhongshus(segments)


def test_rejects_known_index_before_end() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[0] = replace(
        segments[0], known_index=segments[0].end_index - 1
    )

    with pytest.raises(ValueError, match="known_index"):
        build_zhongshus(segments)


def test_rejects_zero_length_segment() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[0] = replace(
        segments[0], end_index=segments[0].start_index
    )

    with pytest.raises(ValueError, match="起止索引"):
        build_zhongshus(segments)


def test_rejects_even_bi_count() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[0] = replace(
        segments[0],
        bi_count=4,
        bi_end=segments[0].bi_start + 3,
    )

    with pytest.raises(ValueError, match="笔数"):
        build_zhongshus(segments)


def test_rejects_bi_interval_mismatch() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[0] = replace(segments[0], bi_end=segments[0].bi_start + 3)

    with pytest.raises(ValueError, match="笔区间"):
        build_zhongshus(segments)


def test_rejects_non_contiguous_segments() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[1] = replace(segments[1], start_index=segments[0].start_index)

    with pytest.raises(ValueError, match="首尾相接"):
        build_zhongshus(segments)


def test_rejects_price_discontinuity() -> None:
    segments = _make_segments([10, 30, 20, 28])
    segments[1] = replace(
        segments[1], start_price=segments[0].end_price + 1.0
    )

    with pytest.raises(ValueError, match="端点价格"):
        build_zhongshus(segments)


def test_rejects_same_direction_segments() -> None:
    segments = _make_segments([10, 20, 30])

    with pytest.raises(ValueError, match="交替"):
        build_zhongshus(segments)


def test_zhongshus_and_trends_are_idempotent() -> None:
    segments = _make_segments([10, 30, 20, 28, 21, 35, 30, 40, 32])
    zhongshus = build_zhongshus(segments)

    assert zhongshus == build_zhongshus(segments)
    assert build_trends(zhongshus) == build_trends(zhongshus)
