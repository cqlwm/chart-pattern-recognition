"""缠论背驰与三类买卖点。

口径（详见 `.memory/55-chanlun-indicator-spec.md`）：

- 趋势背驰：相邻同向中枢 Z_prev/Z_curr；A 取 Z_curr 之前最近一条顺趋势方向的线段，
  C 取 Z_curr 之后第一条顺趋势方向的线段；C 创新极值且 MACD 柱面积更小。
- 盘整背驰：中枢内首尾同向成员线段比较；C 不破中枢极值，仅辅助标注。
- 1 买/1 卖来自趋势背驰；2 买/2 卖只认第一次笔回调；3 买/3 卖以中枢之后第一段
  顺突破方向的线段为离开段，只认第一次线段回试。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np
from numpy.typing import NDArray

from .model import (
    Bi,
    BiDirection,
    ChanlunSignal,
    Divergence,
    DivergenceKind,
    Segment,
    SignalKind,
    Zhongshu,
    ZhongshuRelation,
)

__all__ = ["build_divergences", "build_signals"]

_Emit = Callable[[int, float, SignalKind, str, int | None], None]


def build_divergences(
    segments: Sequence[Segment],
    zhongshus: Sequence[Zhongshu],
    macd_hist: NDArray[np.float64],
) -> tuple[Divergence, ...]:
    """计算趋势背驰与盘整背驰。

    Parameters
    ----------
    segments : Sequence[Segment]
        已确认线段；A/C 的 bar 区间直接索引 `macd_hist`。
    zhongshus : Sequence[Zhongshu]
        已确认中枢；趋势背驰只处理 `up_trend`/`down_trend` 关系。
    macd_hist : NDArray[np.float64]
        与行情等长的 MACD 柱状图；warmup 为 NaN 的区间会被跳过。

    Returns
    -------
    tuple[Divergence, ...]
        按 `(index, kind, direction)` 排序的背驰；同一 `(index, direction)` 上
        趋势背驰优先于盘整背驰。
    """
    if not segments or not zhongshus or macd_hist.size == 0:
        return ()

    divergences: list[Divergence] = []
    trend_keys: set[tuple[int, BiDirection]] = set()

    for zhongshu in zhongshus:
        direction = _trend_direction(zhongshu.relation)
        if direction is None:
            continue
        a_index = _last_segment_in_direction(
            segments, zhongshu.segment_start, direction
        )
        c_index = _first_segment_in_direction(
            segments, zhongshu.segment_end + 1, direction
        )
        if a_index is None or c_index is None:
            continue
        a = segments[a_index]
        c = segments[c_index]
        if direction is BiDirection.UP:
            if c.end_price <= a.end_price:
                continue
        elif c.end_price >= a.end_price:
            continue
        divergence = _make_divergence(
            a, c, direction, macd_hist, DivergenceKind.TREND
        )
        if divergence is None:
            continue
        key = (divergence.index, direction)
        if key in trend_keys:
            continue
        trend_keys.add(key)
        divergences.append(divergence)

    for zhongshu in zhongshus:
        members = segments[
            zhongshu.segment_start : zhongshu.segment_end + 1
        ]
        z_members = list(members[::2])
        if len(z_members) < 2:
            continue
        a = z_members[0]
        c = z_members[-1]
        direction = a.direction
        if c.direction is not direction:
            continue
        if direction is BiDirection.UP:
            if c.end_price >= zhongshu.zg:
                continue
        elif c.end_price <= zhongshu.zd:
            continue
        divergence = _make_divergence(
            a, c, direction, macd_hist, DivergenceKind.CONSOLIDATION
        )
        if divergence is None:
            continue
        if (divergence.index, direction) in trend_keys:
            continue
        divergences.append(divergence)

    divergences.sort(
        key=lambda item: (item.index, item.kind.value, item.direction.value)
    )
    return tuple(divergences)


def build_signals(
    bis: Sequence[Bi],
    segments: Sequence[Segment],
    zhongshus: Sequence[Zhongshu],
    divergences: Sequence[Divergence],
) -> tuple[ChanlunSignal, ...]:
    """由趋势背驰、笔回调与中枢离开生成三类买卖点。"""
    signals: list[ChanlunSignal] = []
    seen: set[tuple[int, SignalKind, float]] = set()

    def _emit(
        index: int,
        price: float,
        kind: SignalKind,
        source: str,
        known_index: int | None,
    ) -> None:
        if known_index is None:
            return
        key = (index, kind, price)
        if key in seen:
            return
        seen.add(key)
        signals.append(
            ChanlunSignal(
                index=index,
                price=price,
                kind=kind,
                source=source,
                confirmed=True,
                known_index=known_index,
            )
        )

    for divergence in divergences:
        if divergence.kind is not DivergenceKind.TREND:
            continue
        if divergence.direction is BiDirection.DOWN:
            _emit(
                divergence.index,
                divergence.price,
                SignalKind.BUY1,
                "divergence",
                divergence.known_index,
            )
            pullback = _first_bi_in_direction(
                bis, divergence.index, BiDirection.DOWN
            )
            if (
                pullback is not None
                and pullback.end_price > divergence.price
            ):
                _emit(
                    pullback.end_index,
                    pullback.end_price,
                    SignalKind.BUY2,
                    "bi",
                    pullback.known_index,
                )
        else:
            _emit(
                divergence.index,
                divergence.price,
                SignalKind.SELL1,
                "divergence",
                divergence.known_index,
            )
            pullback = _first_bi_in_direction(
                bis, divergence.index, BiDirection.UP
            )
            if (
                pullback is not None
                and pullback.end_price < divergence.price
            ):
                _emit(
                    pullback.end_index,
                    pullback.end_price,
                    SignalKind.SELL2,
                    "bi",
                    pullback.known_index,
                )

    for zhongshu in zhongshus:
        _emit_third_signals(zhongshu, segments, _emit)

    signals.sort(key=lambda item: (item.index, item.kind.value))
    return tuple(signals)


def _make_divergence(
    a: Segment,
    c: Segment,
    direction: BiDirection,
    macd_hist: NDArray[np.float64],
    kind: DivergenceKind,
) -> Divergence | None:
    if c.known_index is None:
        return None
    area_a = _area(macd_hist, a, direction)
    area_c = _area(macd_hist, c, direction)
    if area_a is None or area_c is None or area_a <= 0.0:
        return None
    if area_c >= area_a:
        return None
    return Divergence(
        index=c.end_index,
        price=c.end_price,
        kind=kind,
        direction=direction,
        area_a=area_a,
        area_c=area_c,
        ratio=area_c / area_a,
        known_index=c.known_index,
    )


def _area(
    macd_hist: NDArray[np.float64],
    segment: Segment,
    direction: BiDirection,
) -> float | None:
    start = segment.start_index
    end = segment.end_index
    if start < 0 or end < start or end >= macd_hist.shape[0]:
        return None
    values = macd_hist[start : end + 1]
    if not bool(np.isfinite(values).all()):
        return None
    if direction is BiDirection.UP:
        return float(np.maximum(values, 0.0).sum())
    return float(np.maximum(-values, 0.0).sum())


def _trend_direction(
    relation: ZhongshuRelation,
) -> BiDirection | None:
    if relation is ZhongshuRelation.UP_TREND:
        return BiDirection.UP
    if relation is ZhongshuRelation.DOWN_TREND:
        return BiDirection.DOWN
    return None


def _last_segment_in_direction(
    segments: Sequence[Segment], at: int, direction: BiDirection
) -> int | None:
    for index in range(min(at, len(segments) - 1), -1, -1):
        if segments[index].direction is direction:
            return index
    return None


def _first_segment_in_direction(
    segments: Sequence[Segment], start: int, direction: BiDirection
) -> int | None:
    for index in range(max(start, 0), len(segments)):
        if segments[index].direction is direction:
            return index
    return None


def _first_bi_in_direction(
    bis: Sequence[Bi], at: int, direction: BiDirection
) -> Bi | None:
    for bi in bis:
        if bi.start_index < at:
            continue
        if bi.direction is direction:
            return bi
    return None


def _emit_third_signals(
    zhongshu: Zhongshu,
    segments: Sequence[Segment],
    emit: _Emit,
) -> None:
    for index in range(zhongshu.segment_end + 1, len(segments)):
        segment = segments[index]
        if (
            segment.direction is BiDirection.UP
            and segment.end_price > zhongshu.zg
        ):
            pullback = (
                segments[index + 1] if index + 1 < len(segments) else None
            )
            if (
                pullback is not None
                and pullback.direction is BiDirection.DOWN
                and pullback.end_price > zhongshu.zg
            ):
                emit(
                    pullback.end_index,
                    pullback.end_price,
                    SignalKind.BUY3,
                    "zhongshu",
                    pullback.known_index,
                )
            return
        if (
            segment.direction is BiDirection.DOWN
            and segment.end_price < zhongshu.zd
        ):
            pullback = (
                segments[index + 1] if index + 1 < len(segments) else None
            )
            if (
                pullback is not None
                and pullback.direction is BiDirection.UP
                and pullback.end_price < zhongshu.zd
            ):
                emit(
                    pullback.end_index,
                    pullback.end_price,
                    SignalKind.SELL3,
                    "zhongshu",
                    pullback.known_index,
                )
            return
