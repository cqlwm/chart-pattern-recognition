"""破位前区间压缩比：只用破位根之前的数据，排除破位根自身。"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.analysis.compression import (
    CompressionSpec,
    compression_ratio,
)


def test_compression_ratio_uses_prior_windows() -> None:
    high = np.asarray([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    low = np.asarray([9.0, 10.0, 11.0, 12.0, 13.0, 14.0])
    spec = CompressionSpec(short_window=2, long_window=4)

    assert compression_ratio(high, low, 4, spec) == pytest.approx(0.5)

    tight_high = np.asarray([10.0, 11.0, 12.0, 12.0, 14.0, 15.0])
    tight_low = np.asarray([9.0, 9.5, 10.0, 10.0, 13.0, 14.0])
    assert compression_ratio(tight_high, tight_low, 4, spec) == pytest.approx(
        2 / 3
    )


def test_compression_ratio_excludes_break_bar() -> None:
    high = np.asarray([10.0, 11.0, 12.0, 13.0, 100.0])
    low = np.asarray([9.0, 10.0, 11.0, 12.0, -100.0])
    spec = CompressionSpec(short_window=2, long_window=4)

    assert compression_ratio(high, low, 4, spec) == pytest.approx(0.5)


def test_compression_ratio_returns_none_without_enough_history() -> None:
    high = np.asarray([10.0, 11.0, 12.0, 13.0])
    low = np.asarray([9.0, 10.0, 11.0, 12.0])
    spec = CompressionSpec(short_window=2, long_window=4)

    assert compression_ratio(high, low, 3, spec) is None


def test_compression_ratio_returns_none_for_zero_long_width() -> None:
    high = np.full(6, 10.0)
    low = np.full(6, 10.0)
    spec = CompressionSpec(short_window=2, long_window=4)

    assert compression_ratio(high, low, 5, spec) is None


def test_compression_ratio_can_be_zero_for_flat_short_window() -> None:
    high = np.asarray([10.0, 11.0, 12.0, 11.0, 11.0, 12.0])
    low = np.asarray([9.0, 10.0, 11.0, 11.0, 11.0, 11.0])
    spec = CompressionSpec(short_window=2, long_window=4)

    assert compression_ratio(high, low, 5, spec) == pytest.approx(0.0)


def test_compression_ratio_returns_none_for_non_finite() -> None:
    high = np.asarray([10.0, 11.0, np.nan, 13.0, 14.0])
    low = np.asarray([9.0, 10.0, 11.0, 12.0, 13.0])
    spec = CompressionSpec(short_window=2, long_window=4)

    assert compression_ratio(high, low, 4, spec) is None


def test_compression_ratio_rejects_mismatched_arrays() -> None:
    high = np.asarray([10.0, 11.0, 12.0])
    low = np.asarray([9.0, 10.0])

    with pytest.raises(ValueError):
        compression_ratio(high, low, 2)


def test_compression_ratio_rejects_out_of_range_index() -> None:
    high = np.asarray([10.0, 11.0, 12.0])
    low = np.asarray([9.0, 10.0, 11.0])

    with pytest.raises(ValueError):
        compression_ratio(high, low, 3)


def test_compression_spec_rejects_invalid_windows() -> None:
    with pytest.raises(ValueError):
        CompressionSpec(short_window=0, long_window=40)
    with pytest.raises(ValueError):
        CompressionSpec(short_window=40, long_window=40)
