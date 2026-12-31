"""价格 ATR ZigZag 测试：阈值、确认时点、极值价格、交替性与未来不变性。"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

import numpy as np
import pytest

from chart_pattern_recognition.analysis.price_zigzag import (
    PriceZigzagSpec,
    detect_price_zigzag,
)
from chart_pattern_recognition.core.zigzag import PivotKind

_CLOSES: list[float] = [
    100,
    102,
    104,
    106,
    108,
    110,
    108,
    106,
    104,
    102,
    100,
    102,
    104,
    106,
    108,
    110,
    112,
    114,
    116,
    118,
    116,
    114,
    112,
    110,
]


def _frame_from_closes(
    closes: Sequence[float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    close = np.asarray(closes, dtype=np.float64)
    high = close + 1.0
    low = close - 1.0
    atr = np.ones(close.shape[0], dtype=np.float64)
    return high, low, close, atr


def test_price_zigzag_confirms_only_after_threshold() -> None:
    high, low, close, atr = _frame_from_closes(_CLOSES)

    pivots = detect_price_zigzag(high, low, close, atr)

    first_high = next(pivot for pivot in pivots if pivot.index == 5)
    assert first_high.kind is PivotKind.HIGH
    assert first_high.confirm_index == 7, "确认根是回撤触发根，不是极值根"

    second_high = next(pivot for pivot in pivots if pivot.index == 19)
    assert second_high.kind is PivotKind.HIGH
    assert second_high.confirm_index == 21
    assert all(pivot.confirm_index != 20 for pivot in pivots), "阈值未触发前不得提前确认"


def test_price_zigzag_pivot_price_uses_extreme_high_low() -> None:
    high, low, close, atr = _frame_from_closes(_CLOSES)

    pivots = detect_price_zigzag(high, low, close, atr)

    assert pivots, "合成序列应至少产出一个折点"
    for pivot in pivots:
        expected = high[pivot.index] if pivot.kind is PivotKind.HIGH else low[pivot.index]
        assert pivot.price == expected, f"{pivot.kind} 折点价格必须取极值根的 high/low"


def test_price_zigzag_alternates() -> None:
    n = 240
    close = 100.0 + 10.0 * np.sin(np.arange(n, dtype=np.float64) / 8.0)
    high = close + 1.0
    low = close - 1.0
    atr = np.ones(n, dtype=np.float64)

    pivots = detect_price_zigzag(high, low, close, atr)

    assert len(pivots) >= 4, f"正弦序列应产出至少 4 个折点，实际 {len(pivots)}"
    assert all(
        left.kind is not right.kind
        for left, right in pairwise(pivots)
    ), "折点必须严格交替"


def test_price_zigzag_future_bars_do_not_change_confirmed_pivots() -> None:
    n = 240
    cutoff = 180
    close = 100.0 + 10.0 * np.sin(np.arange(n, dtype=np.float64) / 8.0)
    high = close + 1.0
    low = close - 1.0
    atr = np.ones(n, dtype=np.float64)

    prefix = detect_price_zigzag(high[:cutoff], low[:cutoff], close[:cutoff], atr[:cutoff])
    full = detect_price_zigzag(high, low, close, atr)

    settled_prefix = tuple(pivot for pivot in prefix if pivot.confirm_index < cutoff)
    settled_full = tuple(pivot for pivot in full if pivot.confirm_index < cutoff)
    assert settled_full == settled_prefix, "追加未来 K 线不得改变已确认折点"


def test_price_zigzag_same_bar_double_trigger_prefers_high() -> None:
    high = np.array([10.0, 10.5, 0.5], dtype=np.float64)
    low = np.array([0.0, -0.5, -0.5], dtype=np.float64)
    close = np.array([5.0, 5.0, 0.0], dtype=np.float64)
    atr = np.ones(3, dtype=np.float64)

    pivots = detect_price_zigzag(high, low, close, atr)

    assert len(pivots) == 1, "同根同时触发多空时只产出一个折点"
    pivot = pivots[0]
    assert pivot.kind is PivotKind.HIGH
    assert (pivot.index, pivot.confirm_index) == (1, 1)
    assert pivot.price == pytest.approx(10.5)


def test_price_zigzag_empty_input_returns_empty() -> None:
    empty = np.array([], dtype=np.float64)

    assert detect_price_zigzag(empty, empty, empty, empty) == ()


def test_price_zigzag_rejects_invalid_spec_and_lengths() -> None:
    with pytest.raises(ValueError, match="version"):
        PriceZigzagSpec(version="")
    with pytest.raises(ValueError, match="k"):
        PriceZigzagSpec(k=0.0)

    frame = _frame_from_closes(_CLOSES)
    high, low, close, atr = frame
    with pytest.raises(ValueError, match="长度"):
        detect_price_zigzag(high, low[:-1], close, atr)
    with pytest.raises(ValueError, match="长度"):
        detect_price_zigzag(high, low, close, atr[:-1])
