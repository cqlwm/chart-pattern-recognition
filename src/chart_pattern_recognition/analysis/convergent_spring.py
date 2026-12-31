"""收敛内破未破外层低点：已确认 Zigzag 折点上的结构事实。

形态（多头方向）：

1. 外层上升笔：`L0 -> H1`，`H1 > L0`；
2. 收敛结构：随后至少 2 个严格递减的高点（LH）与 2 个严格递增的低点（HL），
   全部高点低于 `H1`，全部低点高于 `L0`；
3. 内部向下突破：收敛结束后的低点 `LL` 跌破最近一个内部低点，
   但仍高于外层低点 `L0`（`L0 < LL < 最近内部低点`）。

只使用 `confirmed=True` 且 `confirm_index <= settled_index` 的折点；事件可知时点
是终低点 `LL` 的 `confirm_index`（下一段突破根），不是极值根。该模块只描述结构，
不计算收益、不生成交易信号。

口径与解释边界：

- 主口径要求 `LL` 跌破**最近一个**内部低点，对应标签 `LL` 的定义；
  `require_break_below_all_internal_lows=True` 时要求跌破全部内部低点，作为稳健性对照。
- 同一终低点可能被多个外层低点解释，只保留**最近**的外层低点，避免重复计数。
- 不使用 ATR / 标签容差：收敛与突破全部用严格价格比较，避免隐藏参数。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from ..core.zigzag import PivotKind, ZigzagPivot

__all__ = [
    "DEFAULT_CONVERGENT_SPRING_SPEC",
    "ConvergentSpring",
    "ConvergentSpringSpec",
    "detect_convergent_springs",
    "spec_hash",
]


@dataclass(frozen=True, slots=True)
class ConvergentSpringSpec:
    """结构识别参数；价格比较始终严格，不含 ATR 容差。"""

    version: str = "convergent-spring-v1"
    min_internal_highs: int = 2
    min_internal_lows: int = 2
    require_break_below_all_internal_lows: bool = False

    def __post_init__(self) -> None:
        if self.min_internal_highs < 1:
            raise ValueError("min_internal_highs 必须 >= 1")
        if self.min_internal_lows < 1:
            raise ValueError("min_internal_lows 必须 >= 1")


DEFAULT_CONVERGENT_SPRING_SPEC = ConvergentSpringSpec()


@dataclass(frozen=True, slots=True)
class ConvergentSpring:
    """一次收敛内破结构；终低点确认时事件可知。"""

    outer_low: ZigzagPivot
    outer_high: ZigzagPivot
    internal_highs: tuple[ZigzagPivot, ...]
    internal_lows: tuple[ZigzagPivot, ...]
    final_low: ZigzagPivot
    confirm_index: int

    @property
    def pattern_id(self) -> str:
        return f"convergent-spring-{self.outer_low.index}-{self.final_low.index}"

    @property
    def entry_index(self) -> int:
        """入场时点 = 终低点确认根；按该根收盘成交。"""
        return self.confirm_index

    @property
    def stop_price(self) -> float:
        return self.final_low.price


def detect_convergent_springs(
    pivots: Sequence[ZigzagPivot],
    *,
    settled_index: int,
    spec: ConvergentSpringSpec = DEFAULT_CONVERGENT_SPRING_SPEC,
) -> tuple[ConvergentSpring, ...]:
    """在已确认折点序列上扫描收敛内破结构。

    Parameters
    ----------
    pivots : Sequence[ZigzagPivot]
        Zigzag 折点；函数内部只保留 `confirmed=True` 且
        `confirm_index <= settled_index` 的折点。
    settled_index : int
        最后一根已收盘 K 线下标；用于 as-of 过滤。
    spec : ConvergentSpringSpec
        内部高低点数量与突破范围口径。

    Raises
    ------
    ValueError
        折点 `index` 不严格递增，或 `kind` 不严格交替。
    """
    confirmed = [
        pivot
        for pivot in pivots
        if pivot.confirmed
        and pivot.confirm_index is not None
        and pivot.confirm_index <= settled_index
    ]
    _validate_pivots(confirmed)
    if len(confirmed) < spec.min_internal_highs + spec.min_internal_lows + 3:
        return ()

    best: dict[int, ConvergentSpring] = {}
    for i0 in range(len(confirmed) - 2):
        outer_low = confirmed[i0]
        if outer_low.kind is not PivotKind.LOW:
            continue
        outer_high = confirmed[i0 + 1]
        if outer_high.kind is not PivotKind.HIGH:
            continue
        if outer_high.price <= outer_low.price:
            continue

        internal_highs: list[ZigzagPivot] = []
        internal_lows: list[ZigzagPivot] = []
        for pivot in confirmed[i0 + 2 :]:
            if pivot.kind is PivotKind.HIGH:
                if pivot.price >= outer_high.price:
                    break
                if internal_highs and pivot.price >= internal_highs[-1].price:
                    break
                internal_highs.append(pivot)
                continue

            if pivot.price <= outer_low.price:
                break
            if internal_lows and pivot.price <= internal_lows[-1].price:
                event = _final_low_event(
                    outer_low=outer_low,
                    outer_high=outer_high,
                    internal_highs=internal_highs,
                    internal_lows=internal_lows,
                    final_low=pivot,
                    spec=spec,
                )
                if event is not None and (
                    pivot.index not in best
                    or i0 > _outer_low_position(confirmed, best[pivot.index].outer_low)
                ):
                    best[pivot.index] = event
                break
            internal_lows.append(pivot)

    return tuple(best[index] for index in sorted(best))


def spec_hash(spec: ConvergentSpringSpec = DEFAULT_CONVERGENT_SPRING_SPEC) -> str:
    """冻结规则指纹；任何口径改动都会改变指纹。"""
    payload = {
        "version": spec.version,
        "min_internal_highs": spec.min_internal_highs,
        "min_internal_lows": spec.min_internal_lows,
        "breakout_scope": (
            "all_internal_lows"
            if spec.require_break_below_all_internal_lows
            else "latest_internal_low"
        ),
        "confirm": "final_low_confirm_index",
        "entry": "confirm_bar_close",
        "stop": "final_low_price",
        "reward": "1R",
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return digest[:16]


def _final_low_event(
    *,
    outer_low: ZigzagPivot,
    outer_high: ZigzagPivot,
    internal_highs: Sequence[ZigzagPivot],
    internal_lows: Sequence[ZigzagPivot],
    final_low: ZigzagPivot,
    spec: ConvergentSpringSpec,
) -> ConvergentSpring | None:
    if len(internal_highs) < spec.min_internal_highs:
        return None
    if len(internal_lows) < spec.min_internal_lows:
        return None
    if final_low.price >= internal_lows[-1].price:
        return None
    if spec.require_break_below_all_internal_lows and final_low.price >= min(
        pivot.price for pivot in internal_lows
    ):
        return None
    confirm_index = final_low.confirm_index
    if confirm_index is None:
        return None
    return ConvergentSpring(
        outer_low=outer_low,
        outer_high=outer_high,
        internal_highs=tuple(internal_highs),
        internal_lows=tuple(internal_lows),
        final_low=final_low,
        confirm_index=confirm_index,
    )


def _outer_low_position(
    pivots: Sequence[ZigzagPivot],
    outer_low: ZigzagPivot,
) -> int:
    for position, pivot in enumerate(pivots):
        if pivot.index == outer_low.index:
            return position
    raise ValueError("外层低点不在折点序列中")


def _validate_pivots(pivots: Sequence[ZigzagPivot]) -> None:
    for previous, current in pairwise(pivots):
        if current.index <= previous.index:
            raise ValueError("折点 index 必须严格递增")
        if current.kind is previous.kind:
            raise ValueError("折点 kind 必须严格交替")
