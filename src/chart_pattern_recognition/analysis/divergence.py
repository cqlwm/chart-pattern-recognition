"""L4.5b 背离事实层：价格-only 折点上的价格/振荡器关系判定。

口径见 `.memory/30-preregistration-divergence.md`。纯函数：折点、振荡器与 ATR
由调用方传入，本模块不读盘、不触网、不看未来、**不计算任何收益**。

关键口径：

- 折点源必须是价格-only（`analysis/price_zigzag.py`）。AlphaTrend zigzag 的方向由
  ``mfi >= 50`` 决定，在它上面判 MFI 背离是自指，因此本模块只接受 `Swing`。
- 只比较**相邻**两个同类折点（P1 在前，P2 在后），不跨折点回看。
- 振荡器取 ``osc[pivot.index]``（极值根当根），不取腿内极值；严格不等才成事件。
- 价格关系复用 `analysis/labels.py::pivot_label`；``EQH / EQL / NA`` 不成事件。
- 事件可知时点是 ``P2.confirm_index``，**不是** ``P2.index``。
- 对照组 = 同折点类型 + 同价格结构 + 振荡器与价格同步（不构成背离），方向与本体一致。
- 本体与对照**各自独立去重**，互不消耗对方的折点。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike

from ..core.zigzag import PivotKind
from .labels import PivotLabel, pivot_label
from .swings import Swing

__all__ = [
    "DEFAULT_DIVERGENCE_SPEC",
    "DivergenceEvent",
    "DivergenceExclusions",
    "DivergenceKind",
    "DivergenceRole",
    "DivergenceScan",
    "DivergenceSpec",
    "detect_divergences",
    "spec_hash",
]


class DivergenceKind(StrEnum):
    """背离类型：隐藏 = 趋势延续，常规 = 趋势反转。"""

    HIDDEN = "hidden"
    REGULAR = "regular"


class DivergenceRole(StrEnum):
    """事件角色：本体（背离成立）或同几何对照（振荡器与价格同步）。"""

    PRIMARY = "primary"
    CONTROL = "control"


@dataclass(frozen=True, slots=True)
class DivergenceSpec:
    """预注册参数；`divergence-v1` 之后不得原地调参。"""

    version: str = "divergence-v1"
    zigzag_k: float = 3.5
    mfi_period: int = 14
    epsilon_atr: float = 0.1
    stop_atr: float = 1.0
    target_atr: float = 2.0
    max_hold_bars: int = 200
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if not isfinite(self.zigzag_k) or self.zigzag_k <= 0.0:
            raise ValueError("zigzag_k 必须为正的有限数")
        if self.mfi_period < 1:
            raise ValueError("mfi_period 必须 >= 1")
        if self.epsilon_atr < 0.0:
            raise ValueError("epsilon_atr 不能为负")
        if self.stop_atr <= 0.0 or self.target_atr <= 0.0:
            raise ValueError("stop_atr / target_atr 必须为正")
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars 必须 >= 1")
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("fee / slippage 不能为负")


DEFAULT_DIVERGENCE_SPEC = DivergenceSpec()


@dataclass(frozen=True, slots=True)
class DivergenceEvent:
    """一次背离或它的同几何对照（值对象，不含收益）。"""

    kind: DivergenceKind
    role: DivergenceRole
    direction: int
    pivot_kind: PivotKind
    price_label: PivotLabel
    first_index: int
    first_price: float
    first_osc: float
    second_index: int
    second_price: float
    second_osc: float
    confirm_index: int
    atr: float


@dataclass(frozen=True, slots=True)
class DivergenceExclusions:
    """排除计数；被过滤的候选必须留在分母里。"""

    candidates: int = 0
    unconfirmed: int = 0
    price_invalid: int = 0
    atr_invalid: int = 0
    osc_nan: int = 0
    eq_price: int = 0
    eq_osc: int = 0
    overlapping: int = 0


@dataclass(frozen=True, slots=True)
class DivergenceScan:
    """扫描结果：事件与排除计数。"""

    events: tuple[DivergenceEvent, ...]
    exclusions: DivergenceExclusions


def detect_divergences(
    swings: Sequence[Swing],
    oscillator: ArrayLike,
    atr: ArrayLike,
    *,
    as_of_index: int | None = None,
    kinds: Sequence[DivergenceKind] = (
        DivergenceKind.HIDDEN,
        DivergenceKind.REGULAR,
    ),
    spec: DivergenceSpec = DEFAULT_DIVERGENCE_SPEC,
) -> DivergenceScan:
    """扫描全部相邻同类折点对，返回背离事件与排除计数。

    Parameters
    ----------
    swings : Sequence[Swing]
        价格-only 折点，按时间升序。
    oscillator : ArrayLike
        与行情等长的振荡器序列（如 MFI）；取值位置为 ``swing.index``。
    atr : ArrayLike
        与行情等长的 ATR；取值位置为 ``P2.confirm_index``。
    as_of_index : int, optional
        最后一根可知 K 线下标；给出时 ``confirm_index > as_of_index`` 的事件不可见。
    kinds : Sequence[DivergenceKind], optional
        只产出指定类型的本体与对照；默认两种都产出。
    spec : DivergenceSpec, optional
        预注册参数。

    Returns
    -------
    DivergenceScan
        事件按 ``confirm_index`` 升序。

    Raises
    ------
    ValueError
        `oscillator` 与 `atr` 长度不一致，或折点下标越界。
    """
    osc_arr = np.asarray(oscillator, dtype=np.float64).reshape(-1)
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    if osc_arr.shape[0] != atr_arr.shape[0]:
        raise ValueError("oscillator 与 atr 长度必须一致")
    n = int(osc_arr.shape[0])

    ordered = sorted(swings, key=lambda item: item.index)
    for swing in ordered:
        if swing.index < 0 or swing.index >= n:
            raise ValueError(f"折点下标 {swing.index} 越界（序列长度 {n}）")

    requested = frozenset(kinds)
    events: list[DivergenceEvent] = []
    counts = {
        "candidates": 0,
        "unconfirmed": 0,
        "price_invalid": 0,
        "atr_invalid": 0,
        "osc_nan": 0,
        "eq_price": 0,
        "eq_osc": 0,
        "overlapping": 0,
    }

    by_kind: dict[PivotKind, list[Swing]] = {PivotKind.HIGH: [], PivotKind.LOW: []}
    for swing in ordered:
        by_kind[swing.kind].append(swing)

    for kind, group in by_kind.items():
        last_second_index: dict[DivergenceRole, int] = {
            DivergenceRole.PRIMARY: -1,
            DivergenceRole.CONTROL: -1,
        }
        for first, second in pairwise(group):
            counts["candidates"] += 1
            event = _evaluate_pair(
                first,
                second,
                kind=kind,
                osc=osc_arr,
                atr=atr_arr,
                as_of_index=as_of_index,
                requested=requested,
                spec=spec,
                counts=counts,
            )
            if event is None:
                continue
            if event.first_index <= last_second_index[event.role]:
                counts["overlapping"] += 1
                continue
            last_second_index[event.role] = event.second_index
            events.append(event)

    events.sort(key=lambda item: (item.confirm_index, item.second_index))
    return DivergenceScan(
        events=tuple(events),
        exclusions=DivergenceExclusions(**counts),
    )


def _evaluate_pair(
    first: Swing,
    second: Swing,
    *,
    kind: PivotKind,
    osc: np.ndarray,
    atr: np.ndarray,
    as_of_index: int | None,
    requested: frozenset[DivergenceKind],
    spec: DivergenceSpec,
    counts: dict[str, int],
) -> DivergenceEvent | None:
    """判定一对相邻同类折点；被排除时累加计数并返回 None。"""
    if not (isfinite(first.price) and isfinite(second.price)):
        counts["price_invalid"] += 1
        return None
    if as_of_index is not None and second.confirm_index > as_of_index:
        counts["unconfirmed"] += 1
        return None

    atr_value = float(atr[second.confirm_index])
    if not isfinite(atr_value) or atr_value <= 0.0:
        counts["atr_invalid"] += 1
        return None

    first_osc = float(osc[first.index])
    second_osc = float(osc[second.index])
    if not (isfinite(first_osc) and isfinite(second_osc)):
        counts["osc_nan"] += 1
        return None

    label = pivot_label(
        price=second.price,
        previous_price=first.price,
        atr_value=atr_value,
        kind="high" if kind is PivotKind.HIGH else "low",
        epsilon_atr=spec.epsilon_atr,
    )
    if label in (PivotLabel.NA, PivotLabel.EQH, PivotLabel.EQL):
        counts["eq_price"] += 1
        return None

    if first_osc == second_osc:
        counts["eq_osc"] += 1
        return None

    price_higher = second.price > first.price
    osc_higher = second_osc > first_osc
    # 振荡器与价格同向变化 = 同步（对照）；反向 = 背离（本体）。
    synchronized = price_higher == osc_higher

    if kind is PivotKind.HIGH:
        # 高点：LH + 振荡器更高 = 隐藏看空；HH + 振荡器更低 = 常规看空。
        divergence = (
            DivergenceKind.HIDDEN if not price_higher else DivergenceKind.REGULAR
        )
    else:
        # 低点：HL + 振荡器更低 = 隐藏看多；LL + 振荡器更高 = 常规看多。
        divergence = (
            DivergenceKind.HIDDEN if price_higher else DivergenceKind.REGULAR
        )

    if divergence not in requested:
        return None

    role = DivergenceRole.CONTROL if synchronized else DivergenceRole.PRIMARY
    direction = -1 if kind is PivotKind.HIGH else 1
    return DivergenceEvent(
        kind=divergence,
        role=role,
        direction=direction,
        pivot_kind=kind,
        price_label=label,
        first_index=first.index,
        first_price=first.price,
        first_osc=first_osc,
        second_index=second.index,
        second_price=second.price,
        second_osc=second_osc,
        confirm_index=second.confirm_index,
        atr=atr_value,
    )


def spec_hash(spec: DivergenceSpec = DEFAULT_DIVERGENCE_SPEC) -> str:
    """冻结规则指纹；任何口径改动都会改变指纹。"""
    payload = {
        "rule": "divergence",
        "version": spec.version,
        "pivot_source": "price_zigzag",
        "zigzag_k": spec.zigzag_k,
        "oscillator": "ta.MFI",
        "mfi_period": spec.mfi_period,
        "osc_at": "pivot.index",
        "compare": "adjacent_same_kind",
        "epsilon_atr": spec.epsilon_atr,
        "entry": "close[second.confirm_index]",
        "stop_atr": spec.stop_atr,
        "target_atr": spec.target_atr,
        "max_hold_bars": spec.max_hold_bars,
        "fee": spec.fee,
        "slippage": spec.slippage,
        "control": "same_kind_same_price_structure_osc_synchronized",
        "overlap": "first_non_overlapping_per_role",
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
