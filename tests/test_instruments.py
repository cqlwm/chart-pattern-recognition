"""行情身份：Market / Instrument / 别名解析的回归测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.core.instruments import (
    Instrument,
    InstrumentParseError,
    Market,
    UnsupportedMarketError,
    kline_cache_path,
    parse_alias,
)


def test_market_values_are_stable() -> None:
    assert Market.SPOT.value == "spot"
    assert Market.USDM.value == "usdm"
    assert Market.COINM.value == "coinm"


def test_parse_bare_symbol_is_spot() -> None:
    instrument = parse_alias("btcusdt")

    assert instrument.market is Market.SPOT
    assert instrument.symbol == "BTCUSDT"
    assert instrument.key == "binance:spot:BTCUSDT"
    assert instrument.display_alias == "BTCUSDT"


def test_parse_dot_p_is_usdm_perpetual() -> None:
    instrument = parse_alias("BTCUSDT.P")

    assert instrument.market is Market.USDM
    assert instrument.symbol == "BTCUSDT"
    assert instrument.key == "binance:usdm:BTCUSDT"
    assert instrument.display_alias == "BTCUSDT.P"


def test_parse_coinm_alias_maps_to_official_perpetual_symbol() -> None:
    instrument = parse_alias("BTCUSD.P")

    assert instrument.market is Market.COINM
    assert instrument.symbol == "BTCUSD_PERP"
    assert instrument.key == "binance:coinm:BTCUSD_PERP"

    with pytest.raises(UnsupportedMarketError, match="币本位"):
        instrument.require_supported()


def test_parse_official_coinm_perp_symbol() -> None:
    instrument = parse_alias("BTCUSD_PERP")

    assert instrument.market is Market.COINM
    assert instrument.symbol == "BTCUSD_PERP"


def test_parse_delivery_symbol_is_rejected() -> None:
    with pytest.raises(UnsupportedMarketError, match="交割"):
        parse_alias("BTCUSDT_261225")


def test_parse_empty_or_malformed_symbol_is_rejected() -> None:
    with pytest.raises(InstrumentParseError):
        parse_alias("")

    with pytest.raises(InstrumentParseError):
        parse_alias("BTC-USD")

    with pytest.raises(InstrumentParseError):
        parse_alias("BTCUSDT.P.P")


def test_usdm_delivery_symbol_is_rejected() -> None:
    with pytest.raises(UnsupportedMarketError, match="永续"):
        Instrument(Market.USDM, "BTCUSDT_261225")


def test_instrument_is_hashable_and_normalizes_case() -> None:
    first = Instrument(Market.USDM, "btcusdt")
    second = Instrument(Market.USDM, "BTCUSDT")

    assert first == second
    assert len({first, second}) == 1


def test_kline_cache_path_includes_market() -> None:
    spot = Instrument(Market.SPOT, "BTCUSDT")
    usdm = Instrument(Market.USDM, "BTCUSDT")

    assert kline_cache_path(Path(".data/klines"), spot, "1h") == Path(
        ".data/klines/spot/BTCUSDT_1h.parquet"
    )
    assert kline_cache_path(Path(".data/klines"), usdm, "1h") == Path(
        ".data/klines/usdm/BTCUSDT_1h.parquet"
    )
