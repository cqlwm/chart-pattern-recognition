"""由线段构造缠论中枢与走势。

口径（详见 `.memory/55-chanlun-indicator-spec.md`）：

- 中枢 = 3 条连续已确认线段的重叠区间：
  `ZG = min(high_i)`、`ZD = max(low_i)`（i 为前三段），要求 `ZG > ZD`。
- 后续线段与 `[ZD, ZG]` 有重叠则纳入中枢，更新 `GG/DD`，`ZG/ZD` 不变；
  第一条无重叠线段是离开段，下一中枢从离开段开始寻找。
- 中枢关系按 `[ZD, ZG]` 区间判定：后 `ZD > 前 ZG` 为 `up_trend`；
  后 `ZG < 前 ZD` 为 `down_trend`；其余为 `expansion`。
- 走势：连续同向趋势关系合并为趋势段；未被趋势覆盖的中枢合并为盘整段。
"""

from __future__ import annotations

from collections.abc import Sequence

from .model import (
    Segment,
    TrendKind,
    TrendSpan,
    Zhongshu,
    ZhongshuRelation,
)

__all__ = ["build_trends", "build_zhongshus", "zhongshu_relation"]


def build_zhongshus(segments: Sequence[Segment]) -> tuple[Zhongshu, ...]:
    """把已确认线段序列转换为已确认中枢序列。

    Parameters
    ----------
    segments : Sequence[Segment]
        首尾相接、方向交替的已确认线段；每段至少 3 笔且笔数为奇数。

    Returns
    -------
    tuple[Zhongshu, ...]
        按时间顺序排列的中枢；没有三线段重叠时返回空元组。

    Raises
    ------
    ValueError
        输入包含未确认线段、缺少 `known_index`、线段不首尾相接、
        方向不交替、笔数非法或方向与价格关系矛盾。
    """
    _validate_segments(segments)
    if len(segments) < 3:
        return ()

    zhongshus: list[Zhongshu] = []
    index = 0
    while index + 2 < len(segments):
        window = segments[index : index + 3]
        zg = min(_high(segment) for segment in window)
        zd = max(_low(segment) for segment in window)
        if zg <= zd:
            index += 1
            continue

        end = index + 2
        while end + 1 < len(segments) and _overlaps(
            segments[end + 1], zd=zd, zg=zg
        ):
            end += 1

        members = segments[index : end + 1]
        gg = max(_high(segment) for segment in members)
        dd = min(_low(segment) for segment in members)
        previous = zhongshus[-1] if zhongshus else None
        zhongshus.append(
            Zhongshu(
                start_index=segments[index].start_index,
                end_index=segments[end].end_index,
                zg=zg,
                zd=zd,
                gg=gg,
                dd=dd,
                segment_start=index,
                segment_end=end,
                segment_count=end - index + 1,
                relation=zhongshu_relation(previous, zg=zg, zd=zd),
                confirmed=all(segment.confirmed for segment in members),
                known_index=segments[index + 2].known_index,
            )
        )
        index = end + 1
    return tuple(zhongshus)


def build_trends(zhongshus: Sequence[Zhongshu]) -> tuple[TrendSpan, ...]:
    """把中枢序列转换为走势段。

    - 连续同向的 `up_trend` / `down_trend` 关系合并为一段趋势，趋势段从关系的
      前一个中枢开始，因此反转时两段趋势会在边界中枢处重叠。
    - 未被任何趋势覆盖的中枢按连续区间合并为 `consolidation` 段；
      单个中枢也是一段盘整。
    """
    if not zhongshus:
        return ()

    spans: list[TrendSpan] = []
    covered: set[int] = set()

    transition = 1
    while transition < len(zhongshus):
        relation = zhongshus[transition].relation
        if relation not in (
            ZhongshuRelation.UP_TREND,
            ZhongshuRelation.DOWN_TREND,
        ):
            transition += 1
            continue
        run_end = transition
        while (
            run_end + 1 < len(zhongshus)
            and zhongshus[run_end + 1].relation is relation
        ):
            run_end += 1
        start = transition - 1
        spans.append(_trend_span(zhongshus, start, run_end, relation))
        covered.update(range(start, run_end + 1))
        transition = run_end + 1

    index = 0
    while index < len(zhongshus):
        if index in covered:
            index += 1
            continue
        start = index
        while index + 1 < len(zhongshus) and index + 1 not in covered:
            index += 1
        spans.append(_consolidation_span(zhongshus, start, index))
        index += 1

    spans.sort(key=lambda span: (span.zhongshu_start, span.zhongshu_end))
    return tuple(spans)


def zhongshu_relation(
    previous: Zhongshu | None, *, zg: float, zd: float
) -> ZhongshuRelation:
    """由前一个中枢与当前中枢的 `[ZD, ZG]` 区间判断中枢关系。"""
    if previous is None:
        return ZhongshuRelation.NONE
    if zd > previous.zg:
        return ZhongshuRelation.UP_TREND
    if zg < previous.zd:
        return ZhongshuRelation.DOWN_TREND
    return ZhongshuRelation.EXPANSION


def _trend_span(
    zhongshus: Sequence[Zhongshu],
    start: int,
    end: int,
    relation: ZhongshuRelation,
) -> TrendSpan:
    kind = (
        TrendKind.UP
        if relation is ZhongshuRelation.UP_TREND
        else TrendKind.DOWN
    )
    return _make_span(zhongshus, start, end, kind)


def _consolidation_span(
    zhongshus: Sequence[Zhongshu], start: int, end: int
) -> TrendSpan:
    return _make_span(zhongshus, start, end, TrendKind.CONSOLIDATION)


def _make_span(
    zhongshus: Sequence[Zhongshu],
    start: int,
    end: int,
    kind: TrendKind,
) -> TrendSpan:
    members = zhongshus[start : end + 1]
    return TrendSpan(
        kind=kind,
        start_index=zhongshus[start].start_index,
        end_index=zhongshus[end].end_index,
        zhongshu_start=start,
        zhongshu_end=end,
        zhongshu_count=end - start + 1,
        confirmed=all(zhongshu.confirmed for zhongshu in members),
        known_index=zhongshus[end].known_index,
    )


def _high(segment: Segment) -> float:
    return max(segment.start_price, segment.end_price)


def _low(segment: Segment) -> float:
    return min(segment.start_price, segment.end_price)


def _overlaps(segment: Segment, *, zd: float, zg: float) -> bool:
    return _low(segment) <= zg and _high(segment) >= zd


def _validate_segments(segments: Sequence[Segment]) -> None:
    """校验中枢输入的线段契约。"""
    for position, segment in enumerate(segments):
        if not segment.confirmed:
            raise ValueError(f"中枢只接受已确认线段：position={position}")
        if segment.known_index is None:
            raise ValueError(
                f"已确认线段必须提供 known_index：position={position}"
            )
        if segment.known_index < segment.end_index:
            raise ValueError(
                "known_index 不能早于线段终点："
                f"position={position}, known_index={segment.known_index}, "
                f"end_index={segment.end_index}"
            )
        if segment.start_index >= segment.end_index:
            raise ValueError(
                "线段起止索引必须递增："
                f"position={position}, start={segment.start_index}, "
                f"end={segment.end_index}"
            )
        if segment.bi_count < 3 or segment.bi_count % 2 != 1:
            raise ValueError(
                "线段笔数必须为奇数且 >=3："
                f"position={position}, bi_count={segment.bi_count}"
            )
        if segment.bi_end - segment.bi_start + 1 != segment.bi_count:
            raise ValueError(
                "线段笔区间与笔数不一致："
                f"position={position}, bi_start={segment.bi_start}, "
                f"bi_end={segment.bi_end}, bi_count={segment.bi_count}"
            )
        if position == 0:
            continue
        previous = segments[position - 1]
        if segment.start_index != previous.end_index:
            raise ValueError(
                "线段必须首尾相接："
                f"position={position}, previous_end={previous.end_index}, "
                f"start={segment.start_index}"
            )
        if segment.start_price != previous.end_price:
            raise ValueError(
                "相邻线段端点价格必须一致："
                f"position={position}, previous_end={previous.end_price}, "
                f"start={segment.start_price}"
            )
        if segment.direction is previous.direction:
            raise ValueError(
                "相邻线段方向必须交替："
                f"position={position}, direction={segment.direction.value}"
            )
