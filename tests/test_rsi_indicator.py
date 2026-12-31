"""Wilder RSI 纯 Python 算术与叶子入口测试（与 TA-Lib 参照对拍、截断无前视）。"""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.core.indicators import relative_strength_index
from chart_pattern_recognition.core.oscillators import rsi_series

try:  # pragma: no cover - 未装 dev 依赖时跳过参照对拍
    import talib as _talib
except ModuleNotFoundError:
    _talib = None


def _walk(n: int = 600, seed: int = 7) -> NDArray[np.float64]:
    rng = np.random.default_rng(seed)
    return 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.012, n)))


@pytest.mark.parametrize("period", [2, 3, 8, 14, 30, 200])
def test_relative_strength_index_matches_talib(period: int) -> None:
    if _talib is None:
        pytest.skip("未安装 TA-Lib（dev 依赖），跳过参照校验")
    close = _walk(1500, seed=period)

    actual = relative_strength_index(close, period)
    expected = _talib.RSI(close, timeperiod=period)

    assert np.array_equal(np.isfinite(actual), np.isfinite(expected)), "NaN warmup 位置必须一致"
    mask = np.isfinite(actual)
    np.testing.assert_allclose(actual[mask], expected[mask], rtol=1e-12, atol=1e-12)


def test_rsi_wilder_recursion_manual_values() -> None:
    # period=2：第 1 根 +2（gain=2, loss=0），第 2 根 -1（gain=0, loss=1）
    close = np.array([10.0, 12.0, 11.0, 12.0], dtype=np.float64)

    out = rsi_series(close, period=2)

    assert np.isnan(out[0]) and np.isnan(out[1])
    # 种子 avg_gain=1.0, avg_loss=0.5 → RS=2 → RSI = 100 - 100/3
    assert out[2] == pytest.approx(100.0 - 100.0 / 3.0)
    # 第 3 根再涨 1：avg_gain = (1*1 + 1)/2 = 1.0，avg_loss = (0.5*1 + 0)/2 = 0.25
    assert out[3] == pytest.approx(100.0 - 100.0 / (1.0 + 4.0))


def test_rsi_boundary_values_flat_up_down() -> None:
    period = 14
    flat = rsi_series(np.full(40, 100.0), period)
    up = rsi_series(np.linspace(100.0, 140.0, 40), period)
    down = rsi_series(np.linspace(100.0, 60.0, 40), period)

    assert np.isnan(flat[:period]).all()
    # TA-Lib 口径：种子窗口完全无波动时 RSI = 0（不伪造中性 50）
    assert float(flat[period]) == 0.0
    assert float(up[period]) == 100.0
    assert float(down[period]) == 0.0
    assert np.all(np.isfinite(flat[period:]))


def test_rsi_series_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="period"):
        rsi_series(np.array([1.0, 2.0, 3.0]), period=1)
    with pytest.raises(ValueError, match="period"):
        rsi_series(np.array([1.0, 2.0, 3.0]), period=0)
    with pytest.raises(ValueError):
        rsi_series(np.array([1.0, np.nan, 3.0]), period=2)
    with pytest.raises(ValueError):
        rsi_series(np.array([[1.0, 2.0]]), period=2)
    with pytest.raises(ValueError, match="period"):
        relative_strength_index(np.array([1.0, 2.0, 3.0]), period=1)


def test_rsi_short_and_empty_inputs_return_all_nan_or_empty() -> None:
    assert rsi_series(np.array([]), period=14).size == 0
    out = rsi_series(np.arange(10, dtype=np.float64) + 100.0, period=14)
    assert out.shape == (10,)
    assert bool(np.isnan(out).all())


def test_rsi_truncation_prefix_is_bitwise_invariant() -> None:
    close = _walk(500, seed=99)

    for period in (2, 14, 50):
        full = rsi_series(close, period)
        for cut in (period + 1, period + 2, 37, 120, 499):
            prefix = rsi_series(close[:cut], period)
            np.testing.assert_array_equal(prefix, full[:cut])
