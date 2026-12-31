"""由已确认 zigzag 折点构造的两点趋势通道。

规则（`trend-channel-v4`）：

- 上沿 = 最近两个已确认 HIGH，下沿 = 最近两个已确认 LOW；
- 线是两点之间的**线性**价格插值（图表上的直线，不是对数线性）；
- 第二个锚点确认后才可知，`valid_from = second.confirm_index`；
- 每条线带 `valid_until`：被同角色下一条线替换的前一根，最新线为 `None`；
- `lines` 返回 `valid_from <= settled_index` 的全部 epoch；
  `latest_channel_lines(per_role=N)` 只做展示截断，不影响破线扫描；
- 破线只报首次穿越；收盘回到线内（含等于线）后重新武装，可再次触发；
- 破线必须得到 AlphaTrend 同向确认，否则不标记：
  A. 破线当根 AlphaTrend 已在信号方向（下沿跌破需看跌，上沿升破需看涨）；
  B. 破线时方向不符，但价格一直守在破线外侧，期间 AlphaTrend 转为信号方向；
     确认根才标记。价格先收盘回到线内则本次破线作废；
- 线在可知时若收盘已在线外，视为「出生即破」：不在出生根发信号，但进入候选；
  之后 AlphaTrend 转为信号方向且价格仍在线外时，在转向根标记（B 的变体）。

只做图表事实，不产生策略信号、不计算收益、不写证据。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from itertools import pairwise
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "TREND_CHANNEL_VERSION",
    "BreakTrigger",
    "ChannelBreak",
    "ChannelLine",
    "ChannelRole",
    "ChannelSide",
    "TrendChannel",
    "build_trend_channel",
    "latest_channel_lines",
]

TREND_CHANNEL_VERSION = "trend-channel-v4"


class ChannelRole(StrEnum):
    """通道线的角色。"""

    UPPER = "upper"
    LOWER = "lower"


class ChannelSide(StrEnum):
    """破线给出的方向标记。"""

    LONG = "long"
    SHORT = "short"


class BreakTrigger(StrEnum):
    """标记由哪一步确认。"""

    BREAK = "break"
    TREND_CONFIRM = "trend_confirm"


@dataclass(frozen=True, slots=True)
class ChannelLine:
    """两个同类已确认折点确定的线性趋势线。"""

    role: ChannelRole
    first_index: int
    first_price: float
    second_index: int
    second_price: float
    slope: float
    valid_from: int
    valid_until: int | None

    def value_at(self, index: int) -> float:
        """趋势线在 `index` 处的价格。"""
        return self.first_price + self.slope * (index - self.first_index)


@dataclass(frozen=True, slots=True)
class ChannelBreak:
    """一次经 AlphaTrend 确认的顺势破线事件。"""

    side: ChannelSide
    role: ChannelRole
    index: int
    price: float
    line_price: float
    first_index: int
    second_index: int
    break_index: int
    trigger: BreakTrigger


@dataclass(frozen=True, slots=True)
class TrendChannel:
    """窗口内全部通道 epoch 与破线事件。"""

    lines: tuple[ChannelLine, ...]
    breaks: tuple[ChannelBreak, ...]
    version: str = TREND_CHANNEL_VERSION


@dataclass(frozen=True, slots=True)
class _PendingBreak:
    """已破线、等待 AlphaTrend 同向确认的候选。"""

    break_index: int
    line_price: float


_ROLE_KINDS: tuple[tuple[PivotKind, ChannelRole], ...] = (
    (PivotKind.LOW, ChannelRole.LOWER),
    (PivotKind.HIGH, ChannelRole.UPPER),
)


def build_trend_channel(
    pivots: Sequence[ZigzagPivot],
    close: ArrayLike,
    *,
    alpha_trend: ArrayLike,
    settled_index: int,
) -> TrendChannel:
    """构造趋势通道并扫描经 AlphaTrend 确认的破线事件。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        按 `index` 严格递增的折点；未确认折点被忽略。
    close : ArrayLike
        收盘价序列。
    alpha_trend : ArrayLike
        AlphaTrend 方向计数，符号为方向；0 / NaN 视为无方向。
    settled_index : int
        最后一根已收盘 K 线的下标；之后的行情不参与计算。

    Returns
    -------
    TrendChannel
        `lines` 为全部可见 epoch（先 lower 后 upper），`breaks` 按标记时间排列。

    Raises
    ------
    ValueError
        `close` / `alpha_trend` 不是一维、长度不一致、`settled_index` 越界、
        折点顺序错误或价格非正。
    """
    close_arr = np.asarray(close, dtype=np.float64)
    if close_arr.ndim != 1:
        raise ValueError("close 必须是一维序列")
    length = int(close_arr.shape[0])
    trend_sign = _trend_sign(alpha_trend, length)
    if not 0 <= settled_index < length:
        raise ValueError("settled_index 必须落在 [0, len(close)) 内")
    _validate_pivots(pivots, length=length)

    epochs: dict[ChannelRole, list[ChannelLine]] = {
        role: _build_epochs(pivots, kind, role, settled_index)
        for kind, role in _ROLE_KINDS
    }

    active: dict[ChannelRole, ChannelLine | None] = {role: None for role in epochs}
    armed: dict[ChannelRole, bool] = {role: False for role in epochs}
    pending: dict[ChannelRole, _PendingBreak | None] = {
        role: None for role in epochs
    }
    cursor: dict[ChannelRole, int] = {role: 0 for role in epochs}
    breaks: list[ChannelBreak] = []

    for index in range(settled_index + 1):
        price = float(close_arr[index])
        for _, role in _ROLE_KINDS:
            queue = epochs[role]
            position = cursor[role]
            while position < len(queue) and queue[position].valid_from <= index:
                line = queue[position]
                active[role] = line
                line_now = line.value_at(index)
                inside = _inside(role, price, line_now)
                armed[role] = inside
                pending[role] = None
                if not inside and _is_slope_side(role, line):
                    # 出生即破不立即发信号，等一次后续同向翻转确认。
                    pending[role] = _PendingBreak(
                        break_index=index,
                        line_price=line_now,
                    )
                position += 1
            cursor[role] = position

            line = active[role]
            if line is None or index == line.valid_from:
                continue
            if not isfinite(price):
                continue
            line_now = line.value_at(index)
            waiting = pending[role]

            if waiting is not None:
                if _inside(role, price, line_now):
                    pending[role] = None
                    armed[role] = True
                    continue
                if _is_signal_side(role, trend_sign[index]) and (
                    trend_sign[index - 1] != trend_sign[index]
                ):
                    breaks.append(
                        _break_event(
                            role,
                            index=index,
                            price=price,
                            line_price=waiting.line_price,
                            line=line,
                            break_index=waiting.break_index,
                            trigger=BreakTrigger.TREND_CONFIRM,
                        )
                    )
                    pending[role] = None
                    armed[role] = False
                continue

            if not armed[role]:
                armed[role] = _inside(role, price, line_now)
                continue
            if not _outside(role, price, line_now):
                continue
            if not _is_slope_side(role, line):
                continue
            if _is_signal_side(role, trend_sign[index]):
                breaks.append(
                    _break_event(
                        role,
                        index=index,
                        price=price,
                        line_price=line_now,
                        line=line,
                        break_index=index,
                        trigger=BreakTrigger.BREAK,
                    )
                )
                armed[role] = False
            else:
                pending[role] = _PendingBreak(
                    break_index=index,
                    line_price=line_now,
                )
                armed[role] = False

    lines = tuple(epochs[ChannelRole.LOWER]) + tuple(epochs[ChannelRole.UPPER])
    return TrendChannel(lines=lines, breaks=tuple(breaks))


def latest_channel_lines(
    lines: Sequence[ChannelLine],
    *,
    per_role: int,
) -> tuple[ChannelLine, ...]:
    """按角色保留最近 `per_role` 条线；只做展示截断，不影响破线事件。"""
    if per_role < 1:
        raise ValueError("per_role 必须 >= 1")
    result: list[ChannelLine] = []
    for role in (ChannelRole.LOWER, ChannelRole.UPPER):
        role_lines = [line for line in lines if line.role is role]
        result.extend(role_lines[-per_role:])
    return tuple(result)


def _break_event(
    role: ChannelRole,
    *,
    index: int,
    price: float,
    line_price: float,
    line: ChannelLine,
    break_index: int,
    trigger: BreakTrigger,
) -> ChannelBreak:
    return ChannelBreak(
        side=ChannelSide.SHORT if role is ChannelRole.LOWER else ChannelSide.LONG,
        role=role,
        index=index,
        price=price,
        line_price=line_price,
        first_index=line.first_index,
        second_index=line.second_index,
        break_index=break_index,
        trigger=trigger,
    )


def _build_epochs(
    pivots: Sequence[ZigzagPivot],
    kind: PivotKind,
    role: ChannelRole,
    settled_index: int,
) -> list[ChannelLine]:
    anchors = [
        pivot
        for pivot in pivots
        if pivot.kind is kind and pivot.confirmed and pivot.confirm_index is not None
    ]
    epochs: list[ChannelLine] = []
    for first, second in pairwise(anchors):
        assert second.confirm_index is not None
        span = second.index - first.index
        if span <= 0:
            continue
        valid_from = second.confirm_index
        if valid_from > settled_index:
            continue
        epochs.append(
            ChannelLine(
                role=role,
                first_index=first.index,
                first_price=first.price,
                second_index=second.index,
                second_price=second.price,
                slope=(second.price - first.price) / span,
                valid_from=valid_from,
                valid_until=None,
            )
        )
    for index in range(len(epochs) - 1):
        epoch = epochs[index]
        following = epochs[index + 1]
        if following.valid_from <= epoch.valid_from:
            raise ValueError("通道 epoch 的 valid_from 必须严格递增")
        epochs[index] = replace(epoch, valid_until=following.valid_from - 1)
    return epochs


def _trend_sign(values: ArrayLike, length: int) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1 or array.shape[0] != length:
        raise ValueError("alpha_trend 必须是一维且与 close 等长")
    signs = np.sign(array)
    return np.where(np.isnan(signs), 0.0, signs)


def _inside(role: ChannelRole, price: float, line_price: float) -> bool:
    if role is ChannelRole.LOWER:
        return price >= line_price
    return price <= line_price


def _outside(role: ChannelRole, price: float, line_price: float) -> bool:
    if role is ChannelRole.LOWER:
        return price < line_price
    return price > line_price


def _is_slope_side(role: ChannelRole, line: ChannelLine) -> bool:
    if role is ChannelRole.LOWER:
        return line.slope > 0.0
    return line.slope < 0.0


def _is_signal_side(role: ChannelRole, sign: float) -> bool:
    """信号方向：下沿跌破做空需看跌，上沿升破做多需看涨。"""
    if role is ChannelRole.LOWER:
        return sign < 0.0
    return sign > 0.0


def _validate_pivots(pivots: Sequence[ZigzagPivot], *, length: int) -> None:
    previous_index = -1
    for pivot in pivots:
        if pivot.index <= previous_index:
            raise ValueError("折点 index 必须严格递增")
        if not 0 <= pivot.index < length:
            raise ValueError(f"折点 index 超出范围: {pivot.index}")
        if not isfinite(pivot.price) or pivot.price <= 0.0:
            raise ValueError("折点价格必须为正")
        previous_index = pivot.index
