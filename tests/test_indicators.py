"""指标纯实现的口径测试：warmup 位置、种子、递推、死区与边界。

只跑本项目自己的实现，不依赖 TA-Lib。对 TA-Lib 的逐位校验在
`test_indicators_conformance.py`，两者分工：这里固定「我们认定的口径」，
那里固定「和参照实现一致」。
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.atr import atr_series, ema_series
from chart_pattern_recognition.core.indicators import (
    money_flow_index,
    sma_seeded_ema,
    wilders_atr,
)
from chart_pattern_recognition.core.oscillators import mfi_series

# 收盘 9/11/10/12 的 TR：2.0 / 3.0 / 1.0 / 4.0，period=2 时种子=(3.0+1.0)/2=2.0
_ATR_HIGH = np.array([10.0, 12.0, 11.0, 13.0])
_ATR_LOW = np.array([8.0, 9.0, 10.0, 9.0])
_ATR_CLOSE = np.array([9.0, 11.0, 10.0, 12.0])


def _flat_frame(n: int, close: float = 100.0) -> tuple[np.ndarray, ...]:
    close_arr = np.full(n, close, dtype=np.float64)
    return (
        close_arr * 1.01,
        close_arr * 0.99,
        close_arr,
        np.full(n, 1000.0, dtype=np.float64),
    )


def _walk(n: int, seed: int = 5) -> tuple[np.ndarray, ...]:
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.4, n))
    close = np.abs(close) + 1.0
    return (
        close + rng.uniform(0.0, 0.3, n),
        close - rng.uniform(0.0, 0.3, n),
        close,
        rng.uniform(1.0, 1000.0, n),
    )


# ---------------------------------------------------------------- ATR ----
def test_atr_warmup_is_exactly_period_nan() -> None:
    high, low, close, _ = _walk(40)

    atr = wilders_atr(high, low, close, 8)

    assert bool(np.isnan(atr[:8]).all()), "前 period 根必须是 NaN warmup"
    assert bool(np.isfinite(atr[8:]).all()), "warmup 之后必须全部有限"


def test_atr_matches_hand_computed_wilder_steps() -> None:
    atr = wilders_atr(_ATR_HIGH, _ATR_LOW, _ATR_CLOSE, 2)

    assert bool(np.isnan(atr[:2]).all())
    assert atr[2] == 2.0, f"种子应为 TR[1..period] 的简单平均，实际 {atr[2]!r}"
    assert atr[3] == 3.0, f"Wilder 递推一步应为 3.0，实际 {atr[3]!r}"


def test_atr_true_range_uses_previous_close_gap() -> None:
    """跳空时 TR 取「昨收到今高」与「昨收到今低」的较大者，而不是当根振幅。"""
    high = np.array([10.0, 20.0, 20.0])
    low = np.array([9.0, 18.0, 18.0])
    close = np.array([9.5, 19.0, 19.0])

    atr = wilders_atr(high, low, close, 1)

    # bar1：昨收 9.5 跳到 18~20，TR = max(2.0, 10.5, 8.5) = 10.5
    assert atr[1] == 10.5, f"跳空应计入昨收距离，实际 {atr[1]!r}"
    assert atr[2] == 2.0, f"日内无跳空时退化为 high-low，实际 {atr[2]!r}"


def test_atr_period_one_reduces_to_true_range() -> None:
    high, low, close, _ = _walk(30)
    tr_target = np.maximum(
        high[1:] - low[1:],
        np.maximum(np.abs(close[:-1] - high[1:]), np.abs(close[:-1] - low[1:])),
    )

    atr = wilders_atr(high, low, close, 1)

    assert np.array_equal(atr[1:], tr_target), "period=1 的 ATR 就是移位一根的 TR"


def test_atr_is_all_nan_when_series_is_not_longer_than_period() -> None:
    atr = wilders_atr(_ATR_HIGH, _ATR_LOW, _ATR_CLOSE, 4)

    assert bool(np.isnan(atr).all()), "样本不足 period+1 根时全 NaN"


def test_atr_does_not_mutate_inputs() -> None:
    high, low, close, _ = _walk(20)
    copies = (high.copy(), low.copy(), close.copy())

    wilders_atr(high, low, close, 8)

    assert np.array_equal(high, copies[0])
    assert np.array_equal(low, copies[1])
    assert np.array_equal(close, copies[2])


def test_atr_is_causal() -> None:
    high, low, close, _ = _walk(80)
    before = wilders_atr(high, low, close, 8)

    poisoned_high = high.copy()
    poisoned_low = low.copy()
    poisoned_close = close.copy()
    poisoned_high[60:] *= 10.0
    poisoned_low[60:] /= 10.0
    poisoned_close[60:] *= 3.0
    after = wilders_atr(poisoned_high, poisoned_low, poisoned_close, 8)

    assert np.array_equal(before[:60], after[:60], equal_nan=True), (
        "污染未来不得改变过去的 ATR"
    )


# ---------------------------------------------------------------- EMA ----
def test_ema_warmup_is_period_minus_one_nan() -> None:
    close = np.array([1.0, 2.0, 3.0, 4.0, 5.0])

    ema = sma_seeded_ema(close, 3)

    assert bool(np.isnan(ema[:2]).all()), "前 period-1 根必须是 NaN warmup"
    assert ema[2] == 2.0, f"种子必须是前 period 根的简单平均，实际 {ema[2]!r}"
    assert ema[3] == 3.0, f"半衰一步应为 3.0，实际 {ema[3]!r}"
    assert ema[4] == 4.0, f"半衰一步应为 4.0，实际 {ema[4]!r}"


def test_ema_keeps_flat_series_exactly_on_level() -> None:
    """平滑系数必须满足 beta+k=1，否则平盘序列会缓慢漂移。"""
    close = np.full(400, 37.25, dtype=np.float64)

    for period in (2, 3, 14, 200):
        ema = sma_seeded_ema(close, period)
        finite = ema[np.isfinite(ema)]
        assert bool(np.all(finite == 37.25)), f"period={period} 平盘 EMA 发生了漂移"


def test_ema_period_one_copies_input() -> None:
    close = np.array([1.5, 2.5, 3.5])

    assert np.array_equal(sma_seeded_ema(close, 1), close)


def test_ema_is_all_nan_when_series_shorter_than_period() -> None:
    assert bool(np.isnan(sma_seeded_ema(np.array([1.0, 2.0]), 3)).all())


def test_ema_is_causal() -> None:
    close = np.linspace(100.0, 140.0, 60)
    before = sma_seeded_ema(close, 10)

    poisoned = close.copy()
    poisoned[40:] *= 5.0
    after = sma_seeded_ema(poisoned, 10)

    assert np.array_equal(before[:40], after[:40], equal_nan=True)


# ---------------------------------------------------------------- MFI ----
def test_mfi_warmup_is_exactly_period_nan() -> None:
    high, low, close, volume = _walk(60)

    mfi = money_flow_index(high, low, close, volume, 14)

    assert bool(np.isnan(mfi[:14]).all())
    assert bool(np.isfinite(mfi[14:]).all())


def test_mfi_is_100_on_pure_inflow_and_0_on_pure_outflow() -> None:
    volume = np.full(60, 1000.0, dtype=np.float64)
    rising = np.linspace(100.0, 200.0, 60)
    falling = np.linspace(200.0, 100.0, 60)

    up = money_flow_index(rising * 1.01, rising * 0.99, rising, volume, 14)
    down = money_flow_index(falling * 1.01, falling * 0.99, falling, volume, 14)

    assert float(up[-1]) == 100.0, f"单调涨应饱和到 100，实际 {float(up[-1])!r}"
    assert float(down[-1]) == 0.0, f"单调跌应退化为 0，实际 {float(down[-1])!r}"


def test_mfi_degenerates_to_zero_when_typical_price_never_moves() -> None:
    """完全横盘时正负资金流都是 0，口径固定为 0（不是中性 50）。"""
    high, low, close, volume = _flat_frame(60)

    mfi = money_flow_index(high, low, close, volume, 14)

    assert bool(np.all(mfi[14:] == 0.0)), (
        f"横盘应退化为 0，实际范围 [{float(mfi[14:].min())}, {float(mfi[14:].max())}]"
    )


def test_mfi_dead_zone_treats_one_ulp_moves_as_no_flow() -> None:
    """典型价变动小于 1e-14×(两侧模长之和) 时按零资金流处理，整根不计入正/负。"""
    close = np.empty(60, dtype=np.float64)
    close[0] = 1.0
    for i in range(1, close.size):
        close[i] = math.nextafter(close[i - 1], math.inf)  # 每次只前进 1 个 ulp

    mfi = money_flow_index(close, close, close, np.full(60, 1e6), 14)

    assert bool(np.all(mfi[14:] == 0.0)), "1 ulp 的典型价变动必须落在死区内"


def test_mfi_resets_sums_after_a_full_window_of_no_flow() -> None:
    """连续 period 根零资金流后累加和强制归零，之后一根放量上涨只剩它自己。"""
    flat_close = np.full(30, 100.0, dtype=np.float64)
    volume = np.concatenate([np.zeros(30), np.array([5000.0])])
    close = np.concatenate([flat_close, np.array([100.5])])
    high = close * 1.01
    low = close * 0.99

    mfi = money_flow_index(high, low, close, volume, 14)

    assert bool(np.all(mfi[14:30] == 0.0))
    assert float(mfi[30]) == 100.0, (
        f"零资金流窗口被清零后，唯一一根流入应给出 100，实际 {float(mfi[30])!r}"
    )


def test_mfi_stays_within_bounds() -> None:
    high, low, close, volume = _walk(400, seed=7)

    mfi = money_flow_index(high, low, close, volume, 14)

    finite = mfi[np.isfinite(mfi)]
    assert bool(np.all(finite >= 0.0)) and bool(np.all(finite <= 100.0)), (
        f"MFI 必须落在 [0, 100]，实际 [{float(finite.min())}, {float(finite.max())}]"
    )


def test_mfi_ignores_moves_older_than_the_window() -> None:
    """窗口外的资金流必须滑出：16 根下跌后接 14 根上涨，最后一根的窗口里全是流入。"""
    close = np.concatenate(
        [np.linspace(110.0, 100.0, 16), np.linspace(101.0, 114.0, 14)]
    )
    volume = np.full(close.size, 1000.0)

    mfi = money_flow_index(close * 1.01, close * 0.99, close, volume, 14)

    # 滑动窗口里负流刚滑出时，回减残渣会让结果比 100 少 1 个 ulp（参照实现完全相同），
    # 所以这里断言「已饱和」而不是严格等于 100。
    assert 99.999 < float(mfi[-1]) <= 100.0, (
        f"14 根上涨后窗口里只剩流入，MFI 应饱和，实际 {float(mfi[-1])!r}"
    )


def test_mfi_is_causal() -> None:
    high, low, close, volume = _walk(80, seed=11)
    before = money_flow_index(high, low, close, volume, 14)

    poisoned_high = high.copy()
    poisoned_low = low.copy()
    poisoned_close = close.copy()
    poisoned_volume = volume.copy()
    poisoned_high[60:] *= 100.0
    poisoned_low[60:] /= 100.0
    poisoned_close[60:] *= 10.0
    poisoned_volume[60:] *= 1000.0
    after = money_flow_index(poisoned_high, poisoned_low, poisoned_close, poisoned_volume, 14)

    assert np.array_equal(before[:60], after[:60], equal_nan=True)


def test_mfi_returns_empty_array_for_empty_input() -> None:
    empty = np.asarray([], dtype=np.float64)

    assert money_flow_index(empty, empty, empty, empty, 14).shape == (0,)


# ------------------------------------------------------------ 公开出口 ----
def test_series_wrappers_reject_non_finite_input() -> None:
    high, low, close, volume = _walk(30)
    broken = close.copy()
    broken[5] = np.nan

    with pytest.raises(ValueError, match="非有限值"):
        atr_series(high, low, broken, period=8)
    with pytest.raises(ValueError, match="非有限值"):
        ema_series(broken, period=9)
    with pytest.raises(ValueError, match="非有限值"):
        mfi_series(high, low, broken, volume, period=14)


def test_series_wrappers_reject_non_positive_period() -> None:
    high, low, close, _ = _walk(30)

    with pytest.raises(ValueError, match="period 必须为正"):
        atr_series(high, low, close, period=0)
    with pytest.raises(ValueError, match="period 必须为正"):
        ema_series(close, period=-1)


def test_series_wrappers_accept_pandas_series() -> None:
    frame = pd.DataFrame({"high": [2.0, 3.0, 4.0], "low": [1.0, 2.0, 3.0], "close": [1.5, 2.5, 3.5]})

    atr = atr_series(frame["high"], frame["low"], frame["close"], period=1)

    assert atr.shape == (3,)
    assert atr[1] == 1.5, f"period=1 时 ATR 应等于移位一根的 TR，实际 {atr[1]!r}"
