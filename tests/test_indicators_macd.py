"""MACD 迁移回归与 TA-Lib 稳定区校验。

MACD 的 warmup 口径沿用 `alpha_flip_context.macd_series`：
fast/slow 分别用 `sma_seeded_ema`，line 从 slow-1 起有效，signal 在 line 首个
有效值之后重新播种。TA-Lib 官方 MACD 在 warmup 段采用 lockstep 双 EMA 种子，
两者稳定区收敛、warmup 段不同；因此只比较序列末段，不在 warmup 段做逐位断言。
"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.core.indicators import macd


def _close_series(n: int = 600) -> np.ndarray:
    i = np.arange(n, dtype=np.float64)
    return 100.0 + 8.0 * np.sin(i * 0.13) + 0.02 * i


def test_macd_matches_frozen_warmup_and_values() -> None:
    close = _close_series()
    line, signal, hist = macd(close, fast=12, slow=26, signal=9)

    assert np.flatnonzero(np.isfinite(line))[0] == 25
    assert np.flatnonzero(np.isfinite(signal))[0] == 33
    assert np.isnan(line[:25]).all()
    assert np.isnan(signal[:33]).all()
    assert np.isnan(hist[:33]).all()

    expected_line = {
        33: -3.3093448932025638,
        50: 0.35166685542147036,
        100: 1.192004301222326,
        300: 2.9067316937489096,
        599: 2.1024290561528289,
    }
    expected_signal = {
        33: -2.5319646693115678,
        50: -0.97971700552057295,
        100: -0.1093605123472861,
        300: 1.9057704820564467,
        599: 2.4996524372171534,
    }
    expected_hist = {
        33: -0.77738022389099593,
        50: 1.3313838609420432,
        100: 1.3013648135696121,
        300: 1.0009612116924629,
        599: -0.39722338106432442,
    }
    for index, value in expected_line.items():
        assert line[index] == pytest.approx(value, rel=0.0, abs=1e-12)
    for index, value in expected_signal.items():
        assert signal[index] == pytest.approx(value, rel=0.0, abs=1e-12)
    for index, value in expected_hist.items():
        assert hist[index] == pytest.approx(value, rel=0.0, abs=1e-12)

    np.testing.assert_array_equal(hist[33:], (line - signal)[33:])


def test_macd_requires_valid_periods() -> None:
    close = _close_series(100)

    with pytest.raises(ValueError, match="fast"):
        macd(close, fast=26, slow=12)
    with pytest.raises(ValueError, match="signal"):
        macd(close, signal=0)


def test_macd_short_input_returns_all_nan() -> None:
    line, signal, hist = macd(np.arange(10.0), fast=12, slow=26, signal=9)

    assert np.isnan(line).all()
    assert np.isnan(signal).all()
    assert np.isnan(hist).all()


def test_macd_converges_to_talib_after_warmup() -> None:
    talib = pytest.importorskip("talib")
    close = _close_series(1200)

    line, signal, hist = macd(close, fast=12, slow=26, signal=9)
    ta_line, ta_signal, ta_hist = talib.MACD(
        close, fastperiod=12, slowperiod=26, signalperiod=9
    )

    tail = slice(len(close) - 200, len(close))
    for ours, theirs in (
        (line, ta_line),
        (signal, ta_signal),
        (hist, ta_hist),
    ):
        np.testing.assert_allclose(
            ours[tail],
            theirs[tail],
            rtol=1e-9,
            atol=1e-12,
            equal_nan=True,
        )
