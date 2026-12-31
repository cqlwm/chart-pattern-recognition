"""由笔构造缠论线段。

口径（详见 `.memory/55-chanlun-indicator-spec.md`）：

- 线段至少 3 笔，前三笔必须有重叠；线段包含笔数为奇数。
- 特征序列：向上线段取向下笔序列，向下线段取向上笔序列；把每个元素当 K 线做
  065 的顺序非包含处理，得到标准特征序列。
- 向上线段只找顶分型，向下线段只找底分型。
- 第一种情况：分型第一、二元素无缺口，线段在该分型极值结束。
- 第二种情况：有缺口，需要从该极值开始的下一特征序列出现反向分型（077：第二特征
  序列不再分情况）。
- 候选终点之后的下三笔必须构成有重叠的线段，否则候选终点无效（077 的线段破坏校验）。
- 极值守卫：下降段候选低点在确认前被反向段跌破、上升段候选高点在确认前被反向段突破时，
  候选无效，线段延伸到新低/新高；已确认线段不重绘。
- 合并特征元素的终点取元素内实际极值笔（向上段最高 high、向下段最低 low）的前一笔，
  不能固定取 `first_bi - 1`。
- 只输出已确认线段；`known_index` 取确认分型第三元素所在笔的 `known_index`。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .model import Bi, BiDirection, Segment

__all__ = ["build_segments"]


@dataclass(frozen=True, slots=True)
class FeatureElement:
    """标准特征序列的一个元素；`first_bi` / `last_bi` 指向原始笔下标。"""

    high: float
    low: float
    first_bi: int
    last_bi: int


def build_segments(bis: Sequence[Bi]) -> tuple[Segment, ...]:
    """把已确认笔序列转换为已确认线段序列。

    Parameters
    ----------
    bis : Sequence[Bi]
        首尾相接、方向交替的已确认笔；最后一笔必须是 confirmed。

    Returns
    -------
    tuple[Segment, ...]
        按时间顺序排列的已确认线段；没有满足条件的线段时返回空元组。

    Raises
    ------
    ValueError
        输入包含未确认笔、缺少 `known_index`、笔不首尾相接或方向不交替。
    """
    _validate_bis(bis)
    if len(bis) < 3:
        return ()

    segments: list[Segment] = []
    memo: dict[int, tuple[int, int] | None] = {}
    start = _next_valid_start(bis, 0)
    while start is not None:
        found = _find_segment_end(bis, start, memo)
        if found is None:
            break
        end_bi, known_index = found
        segments.append(_make_segment(bis, start, end_bi, known_index))
        start = _next_valid_start(bis, end_bi + 1)
    return tuple(segments)


def _validate_bis(bis: Sequence[Bi]) -> None:
    """校验线段输入的笔契约。"""
    for position, bi in enumerate(bis):
        if not bi.confirmed:
            raise ValueError(f"线段只接受已确认笔：position={position}")
        if bi.known_index is None:
            raise ValueError(
                f"已确认笔必须提供 known_index：position={position}"
            )
        if bi.known_index < bi.end_index:
            raise ValueError(
                "known_index 不能早于笔终点："
                f"position={position}, known_index={bi.known_index}, "
                f"end_index={bi.end_index}"
            )
        if bi.start_index >= bi.end_index:
            raise ValueError(
                "笔的起止索引必须递增："
                f"position={position}, start={bi.start_index}, "
                f"end={bi.end_index}"
            )
        if position == 0:
            continue
        previous = bis[position - 1]
        if bi.start_index != previous.end_index:
            raise ValueError(
                "笔必须首尾相接："
                f"position={position}, previous_end={previous.end_index}, "
                f"start={bi.start_index}"
            )
        if bi.direction is previous.direction:
            raise ValueError(
                f"相邻笔方向必须交替：position={position}, direction={bi.direction.value}"
            )


def _next_valid_start(bis: Sequence[Bi], candidate: int) -> int | None:
    """找到第一个前三笔有重叠的起始下标。"""
    while candidate + 2 < len(bis):
        if _triple_overlaps(bis[candidate : candidate + 3]):
            return candidate
        candidate += 1
    return None


def _find_segment_end(
    bis: Sequence[Bi],
    start: int,
    memo: dict[int, tuple[int, int] | None] | None = None,
) -> tuple[int, int] | None:
    """从 `start` 开始寻找第一个已确认的线段终点。

    候选终点必须同时满足：特征序列分型、笔数奇偶、三笔破坏校验，以及
    **极值守卫**：反向段在确认时点之前不得跌破/突破当前段终点。若发生
    新低/新高，候选终点失效，线段继续延伸到更极端的笔。

    Returns
    -------
    tuple[int, int] | None
        `(end_bi, known_index)`；没有已确认终点时为 None。
    """
    if memo is None:
        memo = {}
    if start in memo:
        return memo[start]

    direction = bis[start].direction
    min_end_bi = 0
    result: tuple[int, int] | None = None
    while True:
        found = _find_raw_end(bis, start, min_end_bi)
        if found is None:
            break
        end_bi, known_index = found

        next_found = _find_segment_end(bis, end_bi + 1, memo)
        if next_found is None:
            next_raw = _find_raw_end(bis, end_bi + 1, 0)
            if next_raw is None:
                result = (end_bi, known_index)
                break
            scan_end = next_raw[0]
            next_known = next_raw[1]
        else:
            scan_end = next_found[0]
            next_known = next_found[1]
        break_bi = _extreme_break_bi(
            bis,
            end_bi + 1,
            scan_end,
            direction,
            bis[end_bi].end_price,
        )
        if break_bi is None:
            result = (end_bi, max(known_index, next_known))
            break
        min_end_bi = break_bi

    memo[start] = result
    return result


def _find_raw_end(
    bis: Sequence[Bi], start: int, min_end_bi: int
) -> tuple[int, int] | None:
    """寻找第一个不早于 `min_end_bi` 的分型候选终点。"""
    direction = bis[start].direction
    feature_direction = _opposite(direction)
    elements = _feature_elements(bis, start + 1, feature_direction)
    merged = merge_feature_elements(elements, direction)

    for index in range(1, len(merged) - 1):
        if not is_feature_fractal(merged, index, direction):
            continue
        middle = merged[index]
        end_bi = fractal_end_bi(bis, middle, direction)
        if end_bi < min_end_bi:
            continue
        if end_bi < start + 2:
            continue
        if (end_bi - start + 1) % 2 != 1:
            continue
        if end_bi + 3 >= len(bis):
            continue
        if not _triple_overlaps(bis[end_bi + 1 : end_bi + 4]):
            continue
        confirmation_bi = _confirmation_bi(
            bis, merged, index, direction, end_bi
        )
        if confirmation_bi is None:
            continue
        known_index = bis[confirmation_bi].known_index
        if known_index is None:
            continue
        return end_bi, known_index
    return None


def fractal_end_bi(
    bis: Sequence[Bi], middle: FeatureElement, direction: BiDirection
) -> int:
    """分型元素对应的线段终点笔。

    合并后的特征元素可能包含多根同向笔；线段终点应取元素内实际极值所在笔的
    前一笔，而不是固定取 `first_bi - 1`。向上段取特征元素最高 high，向下段
    取最低 low；特征元素的极值都出现在该笔的 `start_price`。
    """
    feature_direction = _opposite(direction)
    indices = [
        index
        for index in range(middle.first_bi, middle.last_bi + 1)
        if bis[index].direction is feature_direction
    ]
    if direction is BiDirection.UP:
        target = max(indices, key=lambda index: bis[index].start_price)
    else:
        target = min(indices, key=lambda index: bis[index].start_price)
    return target - 1


def _extreme_break_bi(
    bis: Sequence[Bi],
    start: int,
    end: int,
    direction: BiDirection,
    extreme: float,
) -> int | None:
    """在反向段内寻找新低/新高。

    下降段看低点，向上段看高点；返回最极端且最先可知的笔下标。
    反向段内出现更极端的价格时，当前候选终点不成立，线段应延伸到该笔。
    """
    found: int | None = None
    found_value: float | None = None
    for index in range(start, end + 1):
        bi = bis[index]
        if direction is BiDirection.DOWN:
            value = min(bi.start_price, bi.end_price)
            if value >= extreme:
                continue
            if found_value is None or value < found_value:
                found = index
                found_value = value
        else:
            value = max(bi.start_price, bi.end_price)
            if value <= extreme:
                continue
            if found_value is None or value > found_value:
                found = index
                found_value = value
    return found


def _confirmation_bi(
    bis: Sequence[Bi],
    merged: Sequence[FeatureElement],
    index: int,
    direction: BiDirection,
    end_bi: int,
) -> int | None:
    """返回确认该线段终点的笔下标；第二种情况需要等待反向分型。"""
    if not _has_gap(merged, index, direction):
        return merged[index + 1].last_bi

    next_direction = _opposite(direction)
    next_elements = _feature_elements(bis, end_bi + 2, direction)
    next_merged = merge_feature_elements(next_elements, next_direction)
    for next_index in range(1, len(next_merged) - 1):
        if is_feature_fractal(next_merged, next_index, next_direction):
            return next_merged[next_index + 1].last_bi
    return None


def _feature_elements(
    bis: Sequence[Bi], start: int, direction: BiDirection
) -> list[FeatureElement]:
    """构造原始特征序列；`direction` 是特征元素的笔方向。"""
    elements: list[FeatureElement] = []
    for bi_index in range(start, len(bis), 2):
        bi = bis[bi_index]
        if bi.direction is not direction:
            raise ValueError(
                "特征序列方向不匹配："
                f"bi_index={bi_index}, expected={direction.value}, "
                f"got={bi.direction.value}"
            )
        elements.append(
            FeatureElement(
                high=max(bi.start_price, bi.end_price),
                low=min(bi.start_price, bi.end_price),
                first_bi=bi_index,
                last_bi=bi_index,
            )
        )
    return elements


def merge_feature_elements(
    elements: Sequence[FeatureElement], initial_direction: BiDirection
) -> list[FeatureElement]:
    """按 065 的顺序非包含处理标准特征序列。"""
    if not elements:
        return []

    merged = [elements[0]]
    direction = initial_direction
    for element in elements[1:]:
        last = merged[-1]
        last_contains = last.high >= element.high and last.low <= element.low
        element_contains = (
            element.high >= last.high and element.low <= last.low
        )
        if last_contains or element_contains:
            if direction is BiDirection.UP:
                high = max(last.high, element.high)
                low = max(last.low, element.low)
            else:
                high = min(last.high, element.high)
                low = min(last.low, element.low)
            merged[-1] = FeatureElement(
                high=high,
                low=low,
                first_bi=last.first_bi,
                last_bi=element.last_bi,
            )
            continue
        merged.append(element)
        direction = (
            BiDirection.UP if element.high > last.high else BiDirection.DOWN
        )
    return merged


def is_feature_fractal(
    elements: Sequence[FeatureElement],
    index: int,
    direction: BiDirection,
) -> bool:
    """向上线段找顶分型，向下线段找底分型。"""
    left = elements[index - 1]
    middle = elements[index]
    right = elements[index + 1]
    if direction is BiDirection.UP:
        return middle.high > left.high and middle.high > right.high
    return middle.low < left.low and middle.low < right.low


def _has_gap(
    elements: Sequence[FeatureElement],
    index: int,
    direction: BiDirection,
) -> bool:
    """判断分型第一、二元素之间是否存在特征序列缺口。"""
    first = elements[index - 1]
    second = elements[index]
    if direction is BiDirection.UP:
        return second.low > first.high
    return second.high < first.low


def _triple_overlaps(triple: Sequence[Bi]) -> bool:
    """三笔价格区间是否有严格重叠。"""
    if len(triple) < 3:
        return False
    highs = [max(bi.start_price, bi.end_price) for bi in triple]
    lows = [min(bi.start_price, bi.end_price) for bi in triple]
    return min(highs) > max(lows)


def _make_segment(
    bis: Sequence[Bi], start: int, end_bi: int, known_index: int
) -> Segment:
    return Segment(
        start_index=bis[start].start_index,
        end_index=bis[end_bi].end_index,
        start_price=bis[start].start_price,
        end_price=bis[end_bi].end_price,
        direction=bis[start].direction,
        bi_start=start,
        bi_end=end_bi,
        bi_count=end_bi - start + 1,
        confirmed=True,
        known_index=known_index,
    )


def _opposite(direction: BiDirection) -> BiDirection:
    return (
        BiDirection.DOWN if direction is BiDirection.UP else BiDirection.UP
    )
