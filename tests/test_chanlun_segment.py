"""缠论线段（Segment）的纯函数测试。

口径见 `.memory/55-chanlun-indicator-spec.md`：

- 线段至少 3 笔，前三笔必须重叠；线段包含笔数为奇数。
- 特征序列按 067/077 做非包含处理；向上线段只找顶分型，向下只找底分型。
- 第一/第二种情况区分缺口；候选终点必须通过“下三笔构成有重叠线段”的破坏校验。
- 只输出已确认线段；`known_index` 取确认分型第三元素所在笔的 known_index。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise

import pytest

from chart_pattern_recognition.analysis.chanlun import (
    Bi,
    BiDirection,
    build_segments,
)


def _make_bis(prices: Sequence[float]) -> list[Bi]:
    """由交替价格序列构造连续笔；每笔 known_index = end_index + 1。"""
    bis: list[Bi] = []
    for position, (start_price, end_price) in enumerate(pairwise(prices)):
        start_index = position * 10
        end_index = start_index + 10
        direction = (
            BiDirection.UP if end_price > start_price else BiDirection.DOWN
        )
        bis.append(
            Bi(
                start_index=start_index,
                end_index=end_index,
                start_price=start_price,
                end_price=end_price,
                direction=direction,
                confirmed=True,
                known_index=end_index + 1,
            )
        )
    return bis


def test_three_bi_up_segment_without_gap() -> None:
    # D1 [15,20] / D2 [18,25] / D3 [16,22]：D2 是顶分型，D2.low 18 <= D1.high 20。
    bis = _make_bis([10, 20, 15, 25, 18, 22, 16])

    segments = build_segments(bis)

    assert len(segments) == 1
    segment = segments[0]
    assert segment.direction is BiDirection.UP
    assert segment.bi_start == 0
    assert segment.bi_end == 2
    assert segment.bi_count == 3
    assert segment.start_index == 0
    assert segment.end_index == 30
    assert segment.start_price == 10
    assert segment.end_price == 25
    assert segment.confirmed is True
    assert segment.known_index == bis[5].known_index


def test_five_bi_segment_has_odd_bi_count() -> None:
    # 特征序列 D1 [15,20] / D2 [18,22] / D3 [21,28] / D4 [19,26] / D5 [17,24]，
    # D3 是顶分型，线段应包含 5 笔（bi0..bi4）。
    bis = _make_bis([10, 20, 15, 22, 18, 28, 21, 26, 19, 24, 17])

    segments = build_segments(bis)

    assert len(segments) == 1
    segment = segments[0]
    assert segment.bi_start == 0
    assert segment.bi_end == 4
    assert segment.bi_count == 5
    assert segment.end_price == 28
    assert segment.known_index == bis[7].known_index


def test_gap_uses_second_feature_sequence_and_confirms_next_segment() -> None:
    # D1 [15,20] / D2 [23,28] / D3 [21,26]：D2 顶分型且 D2.low 23 > D1.high 20（缺口）。
    # 下一特征序列 U1 [23,26] / U2 [21,25] / U3 [22,27] 出现底分型。
    bis = _make_bis([10, 20, 15, 28, 23, 26, 21, 25, 22, 27])

    segments = build_segments(bis)

    assert len(segments) == 2
    first, second = segments
    assert first.direction is BiDirection.UP
    assert first.bi_start == 0
    assert first.bi_end == 2
    assert first.known_index == bis[8].known_index
    assert second.direction is BiDirection.DOWN
    assert second.bi_start == 3
    assert second.bi_end == 5
    assert second.bi_count == 3
    assert second.known_index == bis[8].known_index
    assert first.bi_end + 1 == second.bi_start


def test_gap_without_opposite_fractal_does_not_confirm_segment() -> None:
    # D2 顶分型且存在缺口，但下一特征序列 U1 [23,26] / U2 [21,27] / U3 [25,28]
    # 经包含合并后只剩两个元素，没有底分型，因此线段不能确认。
    bis = _make_bis([10, 20, 15, 28, 23, 26, 21, 27, 25, 28])

    assert build_segments(bis) == ()


def test_skips_leading_bis_without_triple_overlap() -> None:
    # bi0..bi2 无重叠；bi1..bi3 重叠，线段应从 bi1 开始。
    bis = _make_bis([20, 25, 15, 18, 10, 16, 12, 17])

    segments = build_segments(bis)

    assert len(segments) == 1
    segment = segments[0]
    assert segment.bi_start == 1
    assert segment.bi_end == 3
    assert segment.direction is BiDirection.DOWN
    assert segment.start_index == 10
    assert segment.end_index == 40
    assert segment.start_price == 25
    assert segment.end_price == 10
    assert segment.known_index == bis[6].known_index


def test_feature_sequence_inclusion_merges_middle_and_third_elements() -> None:
    # D2 包含 D3，合并为 [18,25]；D4 包含 D5，合并为 [16,22]。
    # 合并后的标准特征序列 E1 [15,20] / E2 [18,25] / E3 [16,22] 在 E2 形成顶分型。
    bis = _make_bis([10, 20, 15, 25, 18, 24, 18, 23, 16, 22, 17])

    segments = build_segments(bis)

    assert len(segments) == 1
    segment = segments[0]
    assert segment.bi_start == 0
    assert segment.bi_end == 2
    assert segment.bi_count == 3
    assert segment.end_price == 25
    assert segment.known_index == bis[9].known_index


def test_no_fractal_returns_empty_segment_tuple() -> None:
    assert build_segments([]) == ()
    assert build_segments(_make_bis([10, 20])) == ()
    assert build_segments(_make_bis([10, 20, 15])) == ()
    assert build_segments(_make_bis([10, 20, 15, 25])) == ()


def test_rejects_unconfirmed_bi() -> None:
    bis = _make_bis([10, 20, 15, 25])
    bis[0] = replace(bis[0], confirmed=False, known_index=None)

    with pytest.raises(ValueError, match="已确认笔"):
        build_segments(bis)


def test_rejects_confirmed_bi_without_known_index() -> None:
    bis = _make_bis([10, 20, 15, 25])
    bis[0] = replace(bis[0], known_index=None)

    with pytest.raises(ValueError, match="known_index"):
        build_segments(bis)


def test_rejects_known_index_before_bi_end() -> None:
    bis = _make_bis([10, 20, 15, 25])
    bis[0] = replace(bis[0], known_index=bis[0].end_index - 1)

    with pytest.raises(ValueError, match="known_index"):
        build_segments(bis)


def test_rejects_zero_length_bi() -> None:
    bis = _make_bis([10, 20, 15, 25])
    bis[0] = replace(bis[0], end_index=bis[0].start_index)

    with pytest.raises(ValueError, match="起止索引"):
        build_segments(bis)


def test_rejects_non_contiguous_bis() -> None:
    bis = _make_bis([10, 20, 15, 25])
    bis[1] = replace(bis[1], start_index=bis[0].start_index)

    with pytest.raises(ValueError, match="首尾相接"):
        build_segments(bis)


def test_rejects_same_direction_neighbors() -> None:
    bis = _make_bis([10, 20, 25])

    with pytest.raises(ValueError, match="交替"):
        build_segments(bis)


def test_down_segment_low_refreshes_until_valid_up_segment() -> None:
    """第一次底分型后继续新低时，下降段终点应刷新到确认前的最低点。

    数据取自 ETHUSDT 5m 2026-12-02 08:00 → 12-07 18:25 的已确认笔：
    12-03 12:10 的 1480 只是第一次底分型候选，12-05 13:05 的 1243.2
    是确认前的最低点；旧实现会把下降段提前结束在 1480。
    """
    prices = [
        1698.48, 1663.46, 1687.31, 1656.22, 1684.40, 1637.38, 1670.97,
        1480.00, 1625.28, 1564.19, 1665.00, 1534.68, 1597.87, 1300.00,
        1419.60, 1378.24, 1424.10, 1243.20, 1341.40, 1273.13, 1379.36,
        1300.16, 1350.53, 1312.65, 1454.21, 1407.91, 1464.74, 1435.11,
        1462.50, 1416.83, 1518.35, 1437.70, 1485.15, 1441.57, 1476.39,
    ]

    segments = build_segments(_make_bis(prices))

    assert len(segments) == 2
    down, up = segments
    assert down.direction is BiDirection.DOWN
    assert down.bi_start == 0
    assert down.bi_end == 16
    assert down.bi_count == 17
    assert down.end_price == pytest.approx(1243.20)
    assert up.direction is BiDirection.UP
    assert up.bi_start == 17
    assert up.start_price == pytest.approx(1243.20)


def test_up_segment_high_refreshes_until_valid_down_segment() -> None:
    """顶分型后继续创新高时，向上段终点应刷新到最后一个更高顶。

    数据取自 ETHUSDT 5m 2026-12-05 01:55 → 12-09 19:35 的已确认笔：
    12-06 16:20 的 1464.74 只是第一个顶分型候选；12-06 20:35→01:05 与
    09:30→14:30、15:40→17:00 合并后的特征元素在 09:30 形成更高顶，
    上升段应结束于 1518.35。
    """
    prices = [
        1357.64, 1419.60, 1378.24, 1424.10, 1243.20, 1341.40, 1273.13,
        1379.36, 1300.16, 1350.53, 1312.65, 1454.21, 1407.91, 1464.74,
        1435.11, 1462.50, 1416.83, 1518.35, 1437.70, 1485.15, 1441.57,
        1476.39, 1423.80, 1457.38, 1433.00, 1455.21, 1438.66, 1467.20,
        1407.00, 1448.23, 1402.65, 1541.74, 1493.01, 1517.78, 1464.02,
    ]

    segments = build_segments(_make_bis(prices))

    assert len(segments) >= 2
    up, down = segments[0], segments[1]
    assert up.direction is BiDirection.UP
    assert up.bi_start == 0
    assert up.bi_end == 16
    assert up.bi_count == 17
    assert up.end_price == pytest.approx(1518.35)
    assert down.direction is BiDirection.DOWN
    assert down.bi_start == 17
    assert down.start_price == pytest.approx(1518.35)


def test_segments_are_idempotent() -> None:
    bis = _make_bis([10, 20, 15, 28, 23, 26, 21, 25, 22, 27])

    assert build_segments(bis) == build_segments(bis)
