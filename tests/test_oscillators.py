"""振荡器叶子模块测试：MFI 口径、warmup、长度校验与入参纯净性。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.oscillators import mfi_series

_PERIOD = 14


def _frame(n: int, *, close: float = 100.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "high": np.full(n, close * 1.01, dtype=np.float64),
            "low": np.full(n, close * 0.99, dtype=np.float64),
            "close": np.full(n, close, dtype=np.float64),
            "volume": np.full(n, 1000.0, dtype=np.float64),
        }
    )


def test_returns_array_with_same_length_as_input() -> None:
    frame = _frame(60)

    result = mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    assert result.shape == (60,), f"输出长度必须等于输入长度，实际 {result.shape}"


def test_warmup_prefix_is_nan() -> None:
    frame = _frame(60)

    result = mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    assert bool(np.isnan(result[:_PERIOD]).all()), "前 period 根必须是 NaN warmup"
    assert bool(np.isfinite(result[_PERIOD:]).all()), "warmup 之后必须全部有限"


def test_fully_flat_price_degenerates_to_zero() -> None:
    """完全横盘时正负资金流都是 0，MFI 返回 0（退化），不是中性 50。

    这是参照口径（TA-Lib）的既定行为，`indicators.money_flow_index` 如实复刻它。
    事实层不会因此误判：完全横盘时 `price_zigzag` 产不出折点（需要 k×ATR 回撤确认）。
    """
    frame = _frame(60)

    result = mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    tail = result[_PERIOD:]
    assert bool(np.all(tail == 0.0)), (
        f"完全横盘时 MFI 退化为 0，实际范围 "
        f"[{float(np.nanmin(tail)):.2f}, {float(np.nanmax(tail)):.2f}]"
    )


def test_mfi_can_saturate_at_bounds() -> None:
    """MFI 会饱和到 0 / 100；事实层比较振荡器高低时必须知道这个边界。"""
    n = 60
    volume = np.full(n, 1000.0, dtype=np.float64)
    rising = np.linspace(100.0, 200.0, n)
    up = mfi_series(
        rising * 1.01, rising * 0.99, rising, volume, period=_PERIOD
    )

    assert float(up[-1]) == 100.0, (
        f"单调上涨且量恒定时 MFI 饱和到 100，实际 {float(up[-1]):.2f}"
    )


def test_wavy_price_stays_in_interior_range() -> None:
    """有涨有跌时 MFI 落在内部区间，不触碰边界。"""
    n = 60
    rng = np.random.default_rng(3)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.3, n))
    close = np.abs(close) + 1.0
    frame = pd.DataFrame(
        {
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(n, 1000.0, dtype=np.float64),
        }
    )

    result = mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    tail = result[_PERIOD:]
    assert bool(np.all(tail > 0.0)) and bool(np.all(tail < 100.0)), (
        f"有涨有跌时 MFI 必须在 (0, 100) 内，实际范围 "
        f"[{float(np.nanmin(tail)):.2f}, {float(np.nanmax(tail)):.2f}]"
    )


def test_values_stay_within_zero_hundred() -> None:
    rng = np.random.default_rng(7)
    n = 400
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, n))
    close = np.abs(close) + 1.0
    frame = pd.DataFrame(
        {
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1.0, 1000.0, n),
        }
    )

    result = mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    finite = result[np.isfinite(result)]
    assert bool(np.all(finite >= 0.0)) and bool(np.all(finite <= 100.0)), (
        f"MFI 必须落在 [0, 100]，实际 [{float(finite.min()):.2f}, {float(finite.max()):.2f}]"
    )


def test_does_not_mutate_input_series() -> None:
    frame = _frame(60)
    high = frame["high"].to_numpy(dtype=np.float64).copy()

    mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    assert np.array_equal(frame["high"].to_numpy(dtype=np.float64), high), (
        "入参序列不得被修改"
    )


def test_raises_when_lengths_differ() -> None:
    frame = _frame(60)

    with pytest.raises(ValueError, match="长度必须一致"):
        mfi_series(
            frame["high"],
            frame["low"],
            frame["close"],
            frame["volume"].iloc[:-1],
            period=_PERIOD,
        )


def test_raises_when_period_not_positive() -> None:
    frame = _frame(60)

    with pytest.raises(ValueError, match="period 必须为正"):
        mfi_series(
            frame["high"], frame["low"], frame["close"], frame["volume"], period=0
        )


def test_empty_input_returns_empty_array() -> None:
    empty = np.asarray([], dtype=np.float64)

    result = mfi_series(empty, empty, empty, empty, period=_PERIOD)

    assert result.shape == (0,), f"空输入应返回空数组，实际 {result.shape}"


def test_is_causal_future_change_does_not_affect_past() -> None:
    """未来价格变化不得改变过去的 MFI 值——背离事实层依赖这个性质。"""
    n = 80
    rng = np.random.default_rng(11)
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, n))
    close = np.abs(close) + 1.0
    frame = pd.DataFrame(
        {
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(n, 1000.0, dtype=np.float64),
        }
    )
    before = mfi_series(
        frame["high"], frame["low"], frame["close"], frame["volume"], period=_PERIOD
    )

    poisoned = frame.copy()
    poisoned.loc[60:, "high"] = poisoned.loc[60:, "high"] * 100.0
    poisoned.loc[60:, "low"] = poisoned.loc[60:, "low"] / 100.0
    poisoned.loc[60:, "close"] = poisoned.loc[60:, "close"] * 10.0
    poisoned.loc[60:, "volume"] = poisoned.loc[60:, "volume"] * 1000.0
    after = mfi_series(
        poisoned["high"],
        poisoned["low"],
        poisoned["close"],
        poisoned["volume"],
        period=_PERIOD,
    )

    assert np.array_equal(before[:60], after[:60], equal_nan=True), (
        "污染未来不得改变过去：MFI 必须是因果序列"
    )
