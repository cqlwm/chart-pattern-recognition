"""L0.2 衍生品存储：原子写、增量合并、幂等、缺口统计；全部使用 tmp_path。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.derivatives.contracts import (
    METRIC_SPECS,
    Metric,
    empty_metric_frame,
)
from chart_pattern_recognition.derivatives.store import (
    DerivativeStore,
    merge_frames,
    missing_bars,
)

_T0 = 1_700_000_000
_HOUR = 3_600


def _frame(times: list[int], values: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": pd.Series(times, dtype="int64"),
            "open_interest": pd.Series(values, dtype="float64"),
            "open_interest_value": pd.Series(
                [value * 10_000 for value in values], dtype="float64"
            ),
        }
    )


def test_write_then_read_roundtrip_uses_market_metric_symbol_path(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)
    frame = _frame([_T0, _T0 + _HOUR], [100.0, 101.0])

    store.write(Metric.OPEN_INTEREST, "BTCUSDT", "1h", frame)

    path = store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    assert path == tmp_path / "usdm" / "open_interest" / "BTCUSDT_1h.parquet"
    assert path.exists()
    stored = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    assert stored["time"].tolist() == [_T0, _T0 + _HOUR]
    assert stored["open_interest"].tolist() == [100.0, 101.0]


def test_read_missing_file_returns_typed_empty_frame(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    frame = store.read(Metric.BASIS, "ETHUSDT", "1h")

    assert frame.empty
    assert list(frame.columns) == list(METRIC_SPECS[Metric.BASIS].columns)


def test_read_corrupt_file_returns_empty_frame(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)
    path = store.path(Metric.TAKER_VOLUME, "BTCUSDT", "1h")
    path.parent.mkdir(parents=True)
    path.write_text("not a parquet file", encoding="utf-8")

    frame = store.read(Metric.TAKER_VOLUME, "BTCUSDT", "1h")

    assert frame.empty
    assert list(frame.columns) == list(METRIC_SPECS[Metric.TAKER_VOLUME].columns)


def test_merge_frames_deduplicates_by_time_keeping_last() -> None:
    existing = _frame([_T0, _T0 + _HOUR], [1.0, 2.0])
    incoming = _frame([_T0 + _HOUR, _T0 + 2 * _HOUR], [20.0, 3.0])

    merged = merge_frames(METRIC_SPECS[Metric.OPEN_INTEREST], [existing, incoming])

    assert merged["time"].tolist() == [_T0, _T0 + _HOUR, _T0 + 2 * _HOUR]
    assert merged["open_interest"].tolist() == [1.0, 20.0, 3.0]


def test_merge_frames_handles_empty_inputs() -> None:
    spec = METRIC_SPECS[Metric.OPEN_INTEREST]

    merged = merge_frames(spec, [empty_metric_frame(spec), empty_metric_frame(spec)])

    assert merged.empty
    assert list(merged.columns) == list(spec.columns)


def test_write_is_idempotent_for_same_rows(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)
    frame = _frame([_T0, _T0 + _HOUR], [1.0, 2.0])

    store.write(Metric.OPEN_INTEREST, "BTCUSDT", "1h", frame)
    first = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")
    store.write(Metric.OPEN_INTEREST, "BTCUSDT", "1h", frame)
    second = store.read(Metric.OPEN_INTEREST, "BTCUSDT", "1h")

    assert first["time"].tolist() == second["time"].tolist()
    assert len(second) == 2


def test_write_does_not_create_file_for_empty_frame(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    store.write(
        Metric.OPEN_INTEREST,
        "BTCUSDT",
        "1h",
        empty_metric_frame(METRIC_SPECS[Metric.OPEN_INTEREST]),
    )

    assert not store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h").exists()


def test_missing_bars_counts_internal_gap() -> None:
    frame = _frame([_T0, _T0 + 3 * _HOUR], [1.0, 2.0])

    assert missing_bars(frame, "1h") == 2


def test_missing_bars_is_zero_for_continuous_series() -> None:
    frame = _frame([_T0 + index * _HOUR for index in range(5)], [1.0] * 5)

    assert missing_bars(frame, "1h") == 0


def test_missing_bars_is_zero_for_less_than_two_rows() -> None:
    assert missing_bars(_frame([_T0], [1.0]), "1h") == 0
    assert missing_bars(empty_metric_frame(METRIC_SPECS[Metric.OPEN_INTEREST]), "1h") == 0


def test_store_isolates_market_metric_symbol_and_period(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    assert store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h") != store.path(
        Metric.OPEN_INTEREST, "BTCUSDT", "4h"
    )
    assert store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h") != store.path(
        Metric.OPEN_INTEREST, "ETHUSDT", "1h"
    )
    assert store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h") != store.path(
        Metric.BASIS, "BTCUSDT", "1h"
    )
    assert store.path(
        Metric.OPEN_INTEREST, "BTCUSDT", "1h", market=Market.SPOT
    ) != store.path(Metric.OPEN_INTEREST, "BTCUSDT", "1h")


def test_store_rejects_symbol_with_path_separator(tmp_path: Path) -> None:
    store = DerivativeStore(tmp_path)

    with pytest.raises(ValueError, match="symbol"):
        store.path(Metric.OPEN_INTEREST, "../BTCUSDT", "1h")
