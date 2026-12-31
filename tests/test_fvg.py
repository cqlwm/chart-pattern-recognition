"""`analysis/fvg.py` 的纯函数测试。

FVG 是 4h 上三根 K 线的无重叠缺口：看涨 `low[i] > high[i-2]`，看跌
`high[i] < low[i-2]`。本文件只测几何、失效、年龄与因果映射，不涉及收益。
"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.fvg import (
    Fvg,
    FvgSide,
    active_fvgs_by_bar,
    detect_fvgs,
    first_fvg_in_range,
    map_ltf_to_htf_bar,
    select_fvg,
)

# ---------------------------------------------------------------------------
# 几何
# ---------------------------------------------------------------------------


def _arrays(
    high: list[float], low: list[float], close: list[float], atr: list[float] | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    length = len(high)
    return (
        np.asarray(high, dtype=np.float64),
        np.asarray(low, dtype=np.float64),
        np.asarray(close, dtype=np.float64),
        np.asarray(atr if atr is not None else [1.0] * length, dtype=np.float64),
    )


def test_detect_bullish_fvg_geometry() -> None:
    high, low, close, atr = _arrays(
        [100.0, 101.0, 105.0],
        [99.0, 100.0, 103.0],
        [99.5, 100.5, 104.0],
    )

    fvgs = detect_fvgs(high, low, close, atr)

    assert len(fvgs) == 1
    fvg = fvgs[0]
    assert fvg.side is FvgSide.BULLISH
    assert fvg.formed_index == 2
    assert fvg.gap_low == pytest.approx(100.0)
    assert fvg.gap_high == pytest.approx(103.0)
    assert fvg.height_atr == pytest.approx(3.0)
    assert fvg.expires_index == 3


def test_detect_bearish_fvg_geometry() -> None:
    high, low, close, atr = _arrays(
        [99.0, 98.0, 95.0],
        [98.0, 97.0, 94.0],
        [98.5, 97.5, 94.5],
    )

    fvgs = detect_fvgs(high, low, close, atr)

    assert len(fvgs) == 1
    fvg = fvgs[0]
    assert fvg.side is FvgSide.BEARISH
    assert fvg.formed_index == 2
    assert fvg.gap_low == pytest.approx(95.0)
    assert fvg.gap_high == pytest.approx(98.0)
    assert fvg.height_atr == pytest.approx(3.0)


def test_min_gap_atr_filters_noise() -> None:
    # 缺口只有 0.05，小于 0.25 × ATR(1.0)，应被丢弃。
    high, low, close, atr = _arrays(
        [100.0, 100.2, 100.6],
        [99.9, 100.0, 100.05],
        [100.0, 100.2, 100.4],
    )

    assert detect_fvgs(high, low, close, atr, min_gap_atr=0.25) == ()


def test_min_gap_atr_keeps_exact_boundary() -> None:
    # 缺口 2.0 = 0.5 × ATR(4.0)，恰好等于门槛，按 >= 保留。
    high, low, close, atr = _arrays(
        [100.0, 101.0, 106.0],
        [99.0, 100.0, 102.0],
        [99.5, 100.5, 105.0],
        [4.0, 4.0, 4.0],
    )

    fvgs = detect_fvgs(high, low, close, atr, min_gap_atr=0.5)

    assert len(fvgs) == 1


# ---------------------------------------------------------------------------
# 失效与年龄
# ---------------------------------------------------------------------------


def test_bullish_fvg_invalidated_by_close_below_far_edge() -> None:
    high, low, close, atr = _arrays(
        [100.0, 101.0, 105.0, 101.0, 104.0],
        [99.0, 100.0, 103.0, 98.5, 100.5],
        [99.5, 100.5, 104.0, 99.0, 101.0],
    )

    fvgs = detect_fvgs(high, low, close, atr)

    assert len(fvgs) == 1
    assert fvgs[0].expires_index == 3, "第 3 根收盘 99 < gap_low 100，FVG 从该根起失效"


def test_bullish_fvg_survives_close_inside_gap() -> None:
    high, low, close, atr = _arrays(
        [100.0, 101.0, 105.0, 104.0],
        [99.0, 100.0, 103.0, 100.5],
        [99.5, 100.5, 104.0, 102.0],
    )

    fvgs = detect_fvgs(high, low, close, atr)

    assert len(fvgs) == 1
    assert fvgs[0].expires_index == 4, "收盘仍在缺口内，不应失效"


def test_bearish_fvg_invalidated_by_close_above_far_edge() -> None:
    high, low, close, atr = _arrays(
        [99.0, 98.0, 95.0, 99.5],
        [98.0, 97.0, 94.0, 97.5],
        [98.5, 97.5, 94.5, 99.0],
    )

    fvgs = detect_fvgs(high, low, close, atr)

    assert len(fvgs) == 1
    assert fvgs[0].expires_index == 3, "第 3 根收盘 99 > gap_high 98，空头 FVG 失效"


def test_fvg_age_limit() -> None:
    high, low, close, atr = _arrays(
        [100.0, 101.0, 105.0, 104.0, 104.0, 104.0],
        [99.0, 100.0, 103.0, 100.5, 100.5, 100.5],
        [99.5, 100.5, 104.0, 103.0, 103.0, 103.0],
    )

    fvgs = detect_fvgs(high, low, close, atr, max_age_bars=1)

    assert len(fvgs) == 1
    assert fvgs[0].expires_index == 4, "formed=2，max_age=1 → 只允许 b=2/3"
    active = active_fvgs_by_bar(fvgs, bars=6)
    assert len(active[2]) == 1
    assert len(active[3]) == 1
    assert len(active[4]) == 0


def test_fvg_age_limit_ignores_invalidation_beyond_max_age() -> None:
    # formed=2 看涨缺口 gap_low=100.0，直到第 6 根收盘 99.0 才收盘跌破；
    # max_age_bars=1 时 expires_index 必须取年龄上界 2+1+1=4，而不是窗口外失效根 6。
    high, low, close, atr = _arrays(
        [101.0, 102.0, 106.0, 105.0, 105.0, 105.0, 104.0],
        [100.0, 101.0, 103.0, 101.0, 101.0, 101.0, 98.0],
        [100.5, 101.5, 105.0, 102.0, 102.0, 102.0, 99.0],
    )

    fvgs = detect_fvgs(high, low, close, atr, max_age_bars=1)

    assert len(fvgs) == 1
    assert fvgs[0].formed_index == 2
    assert fvgs[0].expires_index == 4


# ---------------------------------------------------------------------------
# 活动列表与选择
# ---------------------------------------------------------------------------


def test_active_fvgs_by_bar_respects_formation_and_expiry() -> None:
    fvg = Fvg(
        side=FvgSide.BULLISH,
        formed_index=2,
        expires_index=5,
        gap_low=100.0,
        gap_high=103.0,
        height_atr=3.0,
    )

    active = active_fvgs_by_bar((fvg,), bars=6)

    assert [len(row) for row in active] == [0, 0, 1, 1, 1, 0]


def test_select_fvg_prefers_latest_containing_zone() -> None:
    old = Fvg(FvgSide.BULLISH, 0, 20, 100.0, 104.0, 4.0)
    new = Fvg(FvgSide.BULLISH, 5, 20, 101.0, 105.0, 4.0)

    chosen = select_fvg((old, new), FvgSide.BULLISH, 102.0)

    assert chosen is new


def test_select_fvg_rejects_wrong_side_and_outside_price() -> None:
    fvg = Fvg(FvgSide.BULLISH, 0, 20, 100.0, 103.0, 3.0)

    assert select_fvg((fvg,), FvgSide.BEARISH, 101.0) is None
    assert select_fvg((fvg,), FvgSide.BULLISH, 99.0) is None
    assert select_fvg((fvg,), FvgSide.BULLISH, 103.0) is fvg


# ---------------------------------------------------------------------------
# 因果映射：4h 与 15m 同一时刻收盘时，不能使用该 4h FVG
# ---------------------------------------------------------------------------


def test_map_ltf_to_htf_requires_strictly_closed_htf() -> None:
    htf_times = np.array([0, 14_400, 28_800], dtype=np.int64)
    # 15m 根的开盘时间 03:45、04:00、04:15；对应收盘 04:00、04:15、04:30。
    ltf_times = np.array([13_500, 14_400, 15_300], dtype=np.int64)

    mapped = map_ltf_to_htf_bar(
        ltf_times,
        htf_times,
        ltf_bar_seconds=900,
        htf_bar_seconds=14_400,
    )

    assert mapped.tolist() == [-1, 0, 0], (
        "04:00 收盘的 15m 不能使用同一时刻收盘的 4h FVG；04:15 才能用"
    )


def test_map_ltf_to_htf_returns_previous_bar_after_close() -> None:
    htf_times = np.array([0, 14_400, 28_800], dtype=np.int64)
    ltf_times = np.array([15_300, 30_600], dtype=np.int64)  # 04:15、08:30 收盘

    mapped = map_ltf_to_htf_bar(
        ltf_times,
        htf_times,
        ltf_bar_seconds=900,
        htf_bar_seconds=14_400,
    )

    assert mapped.tolist() == [0, 1]


def test_map_ltf_to_htf_rejects_unsorted_htf() -> None:
    htf_times = np.array([0, 28_800, 14_400], dtype=np.int64)
    ltf_times = np.array([15_300], dtype=np.int64)

    with pytest.raises(ValueError, match="升序"):
        map_ltf_to_htf_bar(
            ltf_times,
            htf_times,
            ltf_bar_seconds=900,
            htf_bar_seconds=14_400,
        )


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------


def test_detect_fvgs_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="等长"):
        detect_fvgs(
            np.array([1.0, 2.0, 3.0]),
            np.array([1.0, 2.0]),
            np.array([1.0, 2.0, 3.0]),
            np.array([1.0, 1.0, 1.0]),
        )


def test_detect_fvgs_handles_short_input() -> None:
    assert detect_fvgs(
        np.array([1.0, 2.0]),
        np.array([1.0, 2.0]),
        np.array([1.0, 2.0]),
        np.array([1.0, 1.0]),
    ) == ()


# ---------------------------------------------------------------------------
# 区间内首个同向 FVG
# ---------------------------------------------------------------------------


def _fvg(side: FvgSide, formed: int, expires: int) -> Fvg:
    return Fvg(
        side=side,
        formed_index=formed,
        expires_index=expires,
        gap_low=100.0,
        gap_high=101.0,
        height_atr=1.0,
    )


def test_first_fvg_in_range_returns_earliest_not_latest() -> None:
    fvgs = (_fvg(FvgSide.BULLISH, 2, 20), _fvg(FvgSide.BULLISH, 5, 20), _fvg(FvgSide.BULLISH, 8, 20))

    found = first_fvg_in_range(
        fvgs, FvgSide.BULLISH, start_index=2, end_index=8, active_at=8
    )

    assert found is not None
    assert found.formed_index == 2, "必须取最早形成，不是最近形成"


def test_first_fvg_in_range_skips_other_side_and_outside_range() -> None:
    fvgs = (
        _fvg(FvgSide.BEARISH, 2, 20),
        _fvg(FvgSide.BULLISH, 1, 20),
        _fvg(FvgSide.BULLISH, 9, 20),
        _fvg(FvgSide.BULLISH, 6, 20),
    )

    found = first_fvg_in_range(
        fvgs, FvgSide.BULLISH, start_index=2, end_index=8, active_at=8
    )

    assert found is not None
    assert found.formed_index == 6


def test_first_fvg_in_range_requires_still_active_at_decision() -> None:
    fvgs = (_fvg(FvgSide.BULLISH, 2, 5), _fvg(FvgSide.BULLISH, 6, 20))

    found = first_fvg_in_range(
        fvgs, FvgSide.BULLISH, start_index=2, end_index=8, active_at=5
    )

    assert found is not None
    assert found.formed_index == 6, "expires_index == active_at 表示已失效，不能算首个"


def test_first_fvg_in_range_allows_formation_on_decision_bar() -> None:
    fvgs = (_fvg(FvgSide.BULLISH, 8, 20),)

    found = first_fvg_in_range(
        fvgs, FvgSide.BULLISH, start_index=8, end_index=8, active_at=8
    )

    assert found is not None
    assert found.formed_index == 8


def test_first_fvg_in_range_returns_none_when_empty() -> None:
    assert (
        first_fvg_in_range(
            (), FvgSide.BULLISH, start_index=0, end_index=10, active_at=10
        )
        is None
    )
