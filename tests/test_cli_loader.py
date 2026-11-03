from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.cli.errors import CliError, ExitCode
from chart_pattern_recognition.cli.loader import (
    DataRequest,
    cache_inventory,
    load_window,
    normalize_symbol,
    validate_interval,
)
from chart_pattern_recognition.cli.timeparse import TimeRange
from chart_pattern_recognition.server.binance import Market, OhlcvResult
from chart_pattern_recognition.server.klines_store import KlineKey, KlineStore


def _frame() -> pd.DataFrame:
    times = [0, 300, 600, 900]
    return pd.DataFrame(
        {
            "time": times,
            "open": [100.0, 101.0, 102.0, 103.0],
            "high": [101.0, 102.0, 103.0, 104.0],
            "low": [99.0, 100.0, 101.0, 102.0],
            "close": [101.0, 102.0, 103.0, 104.0],
            "volume": [1.0, 2.0, 3.0, 4.0],
        }
    )


def _store(tmp_path: Path) -> KlineStore:
    return KlineStore(cache_dir=tmp_path, clock=lambda: 10_000.0)


def test_cache_inventory_reports_coverage(tmp_path: Path) -> None:
    store = _store(tmp_path)
    key = KlineKey(Market.SPOT, "ETHUSDT", "5m")
    store.write(key, _frame(), earliest_verified=None)

    entries = cache_inventory(cache_dir=tmp_path)
    assert len(entries) == 1
    assert entries[0].symbol == "ETHUSDT"
    assert entries[0].interval == "5m"
    assert entries[0].bars == 4
    assert entries[0].gaps == 0
    assert entries[0].first_time == 0
    assert entries[0].last_time == 900


def test_cache_inventory_filters_symbol_and_interval(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.write(KlineKey(Market.SPOT, "ETHUSDT", "5m"), _frame(), earliest_verified=None)
    store.write(KlineKey(Market.SPOT, "BTCUSDT", "5m"), _frame(), earliest_verified=None)

    assert len(cache_inventory(cache_dir=tmp_path, symbol="ETHUSDT")) == 1
    assert len(cache_inventory(cache_dir=tmp_path, interval="5m")) == 2
    assert cache_inventory(cache_dir=tmp_path, symbol="SOLUSDT") == []


def test_offline_load_window_reads_cache(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.write(KlineKey(Market.SPOT, "ETHUSDT", "5m"), _frame(), earliest_verified=None)

    result = load_window(
        DataRequest(
            symbol="ETHUSDT",
            interval="5m",
            window=TimeRange(0, 900, 300),
            offline=True,
            cache_dir=tmp_path,
        )
    )
    assert result.source == "cache"
    assert result.market is Market.SPOT
    assert len(result.frame) == 4
    assert result.frame["time"].tolist() == [0, 300, 600, 900]


def test_offline_missing_cache_raises_data_error(tmp_path: Path) -> None:
    with pytest.raises(CliError) as error:
        load_window(
            DataRequest(
                symbol="ETHUSDT",
                interval="5m",
                window=TimeRange(0, 900, 300),
                offline=True,
                cache_dir=tmp_path,
            )
        )
    assert error.value.code is ExitCode.DATA


def test_offline_respects_explicit_market(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.write(KlineKey(Market.FUTURES, "ETHUSDT", "5m"), _frame(), earliest_verified=None)

    result = load_window(
        DataRequest(
            symbol="ETHUSDT",
            interval="5m",
            window=TimeRange(0, 900, 300),
            market=Market.FUTURES,
            offline=True,
            cache_dir=tmp_path,
        )
    )
    assert result.market is Market.FUTURES


def test_online_load_window_calls_range_loader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, int, int, object]] = []

    def fake_range(
        symbol: str,
        interval: str,
        start: int,
        end: int,
        *,
        market: object = None,
        cache_dir: object = None,
    ) -> OhlcvResult:
        calls.append((symbol, interval, start, end, cache_dir))
        return OhlcvResult(Market.SPOT, _frame())

    monkeypatch.setattr(
        "chart_pattern_recognition.server.quotes.load_ohlcv_range",
        fake_range,
    )
    result = load_window(
        DataRequest(
            symbol="ETHUSDT",
            interval="5m",
            window=TimeRange(0, 900, 300),
            offline=False,
            cache_dir=tmp_path,
        )
    )
    assert result.source == "online"
    assert len(result.frame) == 4
    assert calls and calls[0][4] == tmp_path


def test_normalize_symbol_and_interval() -> None:
    assert normalize_symbol(" ethusdt ") == "ETHUSDT"
    assert validate_interval("5m") == "5m"
    with pytest.raises(CliError) as error:
        normalize_symbol("ETH/USDT")
    assert error.value.code is ExitCode.USAGE
    with pytest.raises(CliError) as error:
        validate_interval("7m")
    assert error.value.code is ExitCode.USAGE
