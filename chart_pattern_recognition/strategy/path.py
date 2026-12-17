"""单笔交易路径统计：行情偏移与持仓偏移。

- 行情偏移 `mfe/mae`：`[entry_index, exit_index]` 的 high/low，相对入场价的小数，
  含入场根，只描述"行情走了多少"。
- 持仓偏移 `mfe_pct/mae_pct`：从入场根下一根到出场根的 high/low，相对入场价的小数；
  止损/止盈触发侧截断到出场价。路径统计只需要入场与出场，不依赖止损。
- R 口径 `mfe_r/mae_r`：同一持仓窗口，按初始风险 R 归一；无止损时为空。

口径见 `.memory/04-evaluation.md` 第三十二节。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from .contracts import ExitKind, PathShape


@dataclass(frozen=True, slots=True)
class PathMetrics:
    """一笔交易的路径摘要；`mae/mae_pct/mae_r` 为负值，其余偏移为非负。"""

    mfe: float
    mae: float
    mfe_pct: float
    mae_pct: float
    mfe_r: float | None
    mae_r: float | None
    bars_to_mfe: int | None
    bars_to_mae: int | None
    path_shape: PathShape


def measure_path(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    entry_index: int,
    exit_index: int,
    entry_price: float,
    exit_price: float,
    direction: int,
    risk: float | None,
    exit_kind: ExitKind,
) -> PathMetrics:
    """计算单笔路径指标；纯函数，不修改输入数组。"""
    _validate(
        high=high,
        low=low,
        entry_index=entry_index,
        exit_index=exit_index,
        entry_price=entry_price,
        exit_price=exit_price,
        direction=direction,
        risk=risk,
    )

    entry = float(entry_price)
    exit_value = float(exit_price)

    market_high = float(np.max(high[entry_index : exit_index + 1]))
    market_low = float(np.min(low[entry_index : exit_index + 1]))
    if direction > 0:
        market_favorable = max(0.0, market_high - entry)
        market_adverse = max(0.0, entry - market_low)
    else:
        market_favorable = max(0.0, entry - market_low)
        market_adverse = max(0.0, market_high - entry)

    mfe = market_favorable / entry
    mae = -market_adverse / entry

    start = entry_index + 1
    if start > exit_index:
        return PathMetrics(
            mfe=mfe,
            mae=mae,
            mfe_pct=0.0,
            mae_pct=0.0,
            mfe_r=0.0 if risk is not None else None,
            mae_r=0.0 if risk is not None else None,
            bars_to_mfe=0,
            bars_to_mae=0,
            path_shape=PathShape.FLAT,
        )

    window_high = high[start : exit_index + 1]
    window_low = low[start : exit_index + 1]

    if direction > 0:
        favorable_offset = int(np.argmax(window_high))
        adverse_offset = int(np.argmin(window_low))
        favorable_price = float(window_high[favorable_offset])
        adverse_price = float(window_low[adverse_offset])
        if exit_kind is ExitKind.TARGET:
            favorable_price = min(favorable_price, exit_value)
        if exit_kind is ExitKind.STOP:
            adverse_price = max(adverse_price, exit_value)
        favorable_move = max(0.0, favorable_price - entry)
        adverse_move = max(0.0, entry - adverse_price)
    else:
        favorable_offset = int(np.argmin(window_low))
        adverse_offset = int(np.argmax(window_high))
        favorable_price = float(window_low[favorable_offset])
        adverse_price = float(window_high[adverse_offset])
        if exit_kind is ExitKind.TARGET:
            favorable_price = max(favorable_price, exit_value)
        if exit_kind is ExitKind.STOP:
            adverse_price = min(adverse_price, exit_value)
        favorable_move = max(0.0, entry - favorable_price)
        adverse_move = max(0.0, adverse_price - entry)

    bars_to_favorable = start + favorable_offset - entry_index
    bars_to_adverse = start + adverse_offset - entry_index

    if risk is None:
        mfe_r = None
        mae_r = None
    else:
        mfe_r = favorable_move / risk
        mae_r = -adverse_move / risk

    return PathMetrics(
        mfe=mfe,
        mae=mae,
        mfe_pct=favorable_move / entry,
        mae_pct=-adverse_move / entry,
        mfe_r=mfe_r,
        mae_r=mae_r,
        bars_to_mfe=bars_to_favorable,
        bars_to_mae=bars_to_adverse,
        path_shape=_classify_shape(
            favorable_move=favorable_move,
            adverse_move=adverse_move,
            bars_to_favorable=bars_to_favorable,
            bars_to_adverse=bars_to_adverse,
        ),
    )


def _classify_shape(
    *,
    favorable_move: float,
    adverse_move: float,
    bars_to_favorable: int,
    bars_to_adverse: int,
) -> PathShape:
    if favorable_move <= 0.0 and adverse_move <= 0.0:
        return PathShape.FLAT
    if adverse_move <= 0.0:
        return PathShape.FAVORABLE_ONLY
    if favorable_move <= 0.0:
        return PathShape.ADVERSE_ONLY
    if bars_to_favorable < bars_to_adverse:
        return PathShape.FAVORABLE_FIRST
    if bars_to_adverse < bars_to_favorable:
        return PathShape.ADVERSE_FIRST
    return PathShape.SAME_BAR


def _validate(
    *,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    entry_index: int,
    exit_index: int,
    entry_price: float,
    exit_price: float,
    direction: int,
    risk: float | None,
) -> None:
    if direction not in (1, -1):
        raise ValueError(f"direction 只能是 +1/-1，实际 {direction}")
    if len(high) != len(low):
        raise ValueError(f"high/low 长度必须一致，实际 {len(high)} / {len(low)}")
    if entry_index < 0:
        raise ValueError(f"entry_index 不能为负，实际 {entry_index}")
    if exit_index < entry_index:
        raise ValueError(
            f"exit_index 不能早于 entry_index，实际 {exit_index} < {entry_index}"
        )
    if exit_index >= len(high):
        raise ValueError(f"exit_index 超出 K 线范围，实际 {exit_index} >= {len(high)}")
    if not isfinite(entry_price) or entry_price <= 0.0:
        raise ValueError(f"entry_price 必须为正的有限数，实际 {entry_price}")
    if not isfinite(exit_price) or exit_price <= 0.0:
        raise ValueError(f"exit_price 必须为正的有限数，实际 {exit_price}")
    if risk is not None and (not isfinite(risk) or risk <= 0.0):
        raise ValueError(f"risk 必须为正的有限数，实际 {risk}")
    if not bool(np.all(np.isfinite(high[entry_index : exit_index + 1]))):
        raise ValueError("high 在持仓窗口内必须为有限数")
    if not bool(np.all(np.isfinite(low[entry_index : exit_index + 1]))):
        raise ValueError("low 在持仓窗口内必须为有限数")
