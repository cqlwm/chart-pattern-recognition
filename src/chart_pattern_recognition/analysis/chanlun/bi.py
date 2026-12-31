"""由 AlphaTrendZigzag 折点构造缠论笔。

口径（详见 `.memory/55-chanlun-indicator-spec.md`）：

- 相邻折点构成一笔；LOW → HIGH 为向上笔，HIGH → LOW 为向下笔。
- 价格取折点价格（段内 low/high 极值），不取 close。
- 笔的确认时点 = 终点折点的 `confirm_index`；末笔未确认时为 provisional。
- 不做 K 线包含/分型，也不做最小 K 线数过滤。
- 异常腿（向上笔终点不高于起点、向下笔终点不低于起点）视为数据缺陷，
  抛 `ValueError`，不做静默修复。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import pairwise

from ...core.zigzag import PivotKind, ZigzagPivot
from .model import Bi, BiDirection

__all__ = ["build_bis"]


def build_bis(pivots: Sequence[ZigzagPivot]) -> tuple[Bi, ...]:
    """把交替折点序列转换为笔序列。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按时间顺序排列的折点；索引严格递增、类型严格交替，只有最后一个
        折点可以未确认。

    Returns
    -------
    tuple[Bi, ...]
        相邻折点构成的笔；空输入或单折点返回空元组。末笔在终点折点未确认时
        为 provisional（`confirmed=False`、`known_index=None`）。

    Raises
    ------
    ValueError
        折点索引不递增、类型不交替、价格非有限、确认状态与 `confirm_index`
        不一致，或出现向上笔终点不高于起点 / 向下笔终点不低于起点的异常腿。
    """
    _validate_pivots(pivots)
    if len(pivots) < 2:
        return ()

    bis: list[Bi] = []
    for start, end in pairwise(pivots):
        direction = _direction(start, end)
        if direction is BiDirection.UP:
            if end.price <= start.price:
                raise ValueError(
                    "向上笔终点必须高于起点："
                    f"start=({start.index}, {start.price}), "
                    f"end=({end.index}, {end.price})"
                )
        elif end.price >= start.price:
            raise ValueError(
                "向下笔终点必须低于起点："
                f"start=({start.index}, {start.price}), "
                f"end=({end.index}, {end.price})"
            )

        bis.append(
            Bi(
                start_index=start.index,
                end_index=end.index,
                start_price=start.price,
                end_price=end.price,
                direction=direction,
                confirmed=end.confirmed,
                known_index=end.confirm_index if end.confirmed else None,
            )
        )
    return tuple(bis)


def _validate_pivots(pivots: Sequence[ZigzagPivot]) -> None:
    """校验折点序列的输入契约；空序列合法。"""
    if not pivots:
        return

    last_position = len(pivots) - 1
    for position, pivot in enumerate(pivots):
        _validate_pivot(pivot)
        if position < last_position and not pivot.confirmed:
            raise ValueError(
                "只有最后一个折点可以未确认："
                f"index={pivot.index}, position={position}"
            )

    for previous, current in pairwise(pivots):
        if current.index <= previous.index:
            raise ValueError(
                "折点索引必须严格递增："
                f"index={current.index} <= {previous.index}"
            )
        if current.kind is previous.kind:
            raise ValueError(
                "相邻折点类型必须交替："
                f"index={previous.index} 与 {current.index} 都是 {current.kind.name}"
            )


def _validate_pivot(pivot: ZigzagPivot) -> None:
    """校验单个折点的价格与确认状态。"""
    if not math.isfinite(pivot.price):
        raise ValueError(
            f"折点价格必须为有限数：index={pivot.index}, price={pivot.price}"
        )
    if pivot.confirmed and pivot.confirm_index is None:
        raise ValueError(
            f"已确认折点必须提供 confirm_index：index={pivot.index}"
        )
    if not pivot.confirmed and pivot.confirm_index is not None:
        raise ValueError(
            f"未确认折点不得提供 confirm_index：index={pivot.index}"
        )
    if (
        pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= pivot.index
    ):
        raise ValueError(
            "confirm_index 必须大于折点 index："
            f"index={pivot.index}, confirm_index={pivot.confirm_index}"
        )


def _direction(start: ZigzagPivot, end: ZigzagPivot) -> BiDirection:
    """由起点/终点折点类型确定笔方向。"""
    if start.kind is PivotKind.LOW and end.kind is PivotKind.HIGH:
        return BiDirection.UP
    if start.kind is PivotKind.HIGH and end.kind is PivotKind.LOW:
        return BiDirection.DOWN
    raise ValueError(
        "相邻折点类型必须交替："
        f"index={start.index} 与 {end.index} 都是 {end.kind.name}"
    )
