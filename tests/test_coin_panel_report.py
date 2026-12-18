"""COIN 面板：选样、宽表对齐、as-of 资格与落盘。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.derivatives.universe import (
    ContractInfo,
    ContractStatus,
    ContractType,
    Ticker24h,
    UnderlyingType,
)
from chart_pattern_recognition.evaluation.coin_panel_report import (
    Panel,
    download_frames,
    eligibility,
    render_markdown,
    select_symbols,
    summarize,
    watch_panel,
    wide_panel,
    write_panel,
    write_report,
)
from chart_pattern_recognition.market.binance import BinanceError

_DAY = 86_400
_HOUR = 3_600


def _contract(
    symbol: str,
    *,
    onboard_s: int,
    underlying: UnderlyingType = UnderlyingType.COIN,
    status: ContractStatus = ContractStatus.TRADING,
    quote: str = "USDT",
    contract_type: ContractType = ContractType.PERPETUAL,
) -> ContractInfo:
    return ContractInfo(
        symbol=symbol,
        base_asset=symbol.removesuffix("USDT"),
        quote_asset=quote,
        margin_asset=quote,
        underlying_type=underlying,
        underlying_sub_type="",
        contract_type=contract_type,
        status=status,
        onboard_ms=onboard_s * 1000,
        delivery_ms=None,
        tick_size=0.01,
        step_size=0.001,
        min_notional=5.0,
    )


def _ticker(symbol: str, volume: float) -> Ticker24h:
    return Ticker24h(
        symbol=symbol,
        last_price=1.0,
        change_pct=0.0,
        quote_volume=volume,
        count=1,
        high=1.0,
        low=1.0,
    )


def _frame(times: list[int], *, volume: float = 2_000_000.0) -> pd.DataFrame:
    count = len(times)
    return pd.DataFrame(
        {
            "time": times,
            "open": [1.0] * count,
            "high": [1.0] * count,
            "low": [1.0] * count,
            "close": [1.0] * count,
            "volume": [volume] * count,
        }
    )


def _panel(symbols: tuple[str, ...], bars: int = 200) -> Panel:
    start = 1_700_000_000
    times = [start + index * 4 * _HOUR for index in range(bars)]
    frames = {symbol: _frame(times) for symbol in symbols}
    contracts = [_contract(symbol, onboard_s=start) for symbol in symbols]
    return wide_panel(frames, contracts)


def test_select_symbols_filters_and_sorts() -> None:
    contracts = (
        _contract("AUSDT", onboard_s=0),
        _contract("BUSDT", onboard_s=0),
        _contract("CUSDT", onboard_s=0),
        _contract(
            "DUSDT", onboard_s=0, underlying=UnderlyingType.EQUITY
        ),
        _contract("FUSDT", onboard_s=0, quote="U"),
        _contract(
            "GUSDT_270326",
            onboard_s=0,
            contract_type=ContractType.CURRENT_QUARTER,
        ),
        _contract(
            "EUSDT", onboard_s=0, status=ContractStatus.SETTLING
        ),
    )
    tickers = (
        _ticker("AUSDT", 50_000_000.0),
        _ticker("BUSDT", 2_000_000.0),
        _ticker("CUSDT", 200_000.0),
        _ticker("DUSDT", 90_000_000.0),
        _ticker("EUSDT", 80_000_000.0),
        _ticker("FUSDT", 70_000_000.0),
        _ticker("GUSDT_270326", 60_000_000.0),
    )

    selected = select_symbols(contracts, tickers, top_n=10)

    assert [item.symbol for item in selected] == ["AUSDT", "BUSDT"]


def test_wide_panel_aligns_times_and_quote_volume() -> None:
    start = 1_700_000_000
    frames = {
        "AUSDT": _frame([start, start + 4 * _HOUR], volume=2.0),
        "BUSDT": _frame([start + 4 * _HOUR, start + 8 * _HOUR], volume=3.0),
    }
    contracts = [
        _contract("AUSDT", onboard_s=start),
        _contract("BUSDT", onboard_s=start),
    ]

    panel = wide_panel(frames, contracts)

    assert panel.symbols == ("AUSDT", "BUSDT")
    assert panel.times.tolist() == [
        start,
        start + 4 * _HOUR,
        start + 8 * _HOUR,
    ]
    assert np.isnan(panel.close[2, 0])
    assert panel.quote_volume[1, 1] == pytest.approx(3.0)


def test_eligibility_requires_history_and_liquidity() -> None:
    start = 1_700_000_000
    times = [start + index * 4 * _HOUR for index in range(200)]
    frames = {
        "AUSDT": _frame(times, volume=2_000_000.0),
        "BUSDT": _frame(times, volume=500_000.0),
    }
    contracts = [
        _contract("AUSDT", onboard_s=start),
        _contract("BUSDT", onboard_s=start),
    ]
    panel = wide_panel(frames, contracts)

    mask = eligibility(panel, min_history_days=30, min_quote_volume=1_000_000.0)

    assert not mask[179, 0], "第 180 根之前历史不足 30 天"
    assert mask[180, 0]
    assert not mask[180, 1], "成交额不足 1M"


def test_eligibility_respects_onboard_time() -> None:
    start = 1_700_000_000
    times = [start + index * 4 * _HOUR for index in range(400)]
    frames = {"AUSDT": _frame(times, volume=2_000_000.0)}
    late = start + 200 * 4 * _HOUR
    panel = wide_panel(
        frames, [_contract("AUSDT", onboard_s=late)]
    )

    mask = eligibility(panel, min_history_days=30, min_quote_volume=1_000_000.0)

    assert not mask[200, 0]
    assert mask[380, 0]


def test_download_frames_isolates_symbol_failure() -> None:
    contracts = (
        _contract("AUSDT", onboard_s=0),
        _contract("BUSDT", onboard_s=0),
    )

    def loader(
        contract: ContractInfo, interval: str, start: int, end: int
    ) -> pd.DataFrame:
        if contract.symbol == "BUSDT":
            raise BinanceError("no data")
        return _frame([1_700_000_000])

    frames, errors = download_frames(
        contracts,
        interval="4h",
        end_s=1_800_000_000,
        loader=loader,
    )

    assert set(frames) == {"AUSDT"}
    assert set(errors) == {"BUSDT"}


def test_summarize_reports_eligible_breadth() -> None:
    panel = _panel(("AUSDT", "BUSDT"))
    mask = eligibility(panel, min_history_days=30, min_quote_volume=1_000_000.0)

    summary = summarize(panel, mask)

    assert summary.n_symbols == 2
    assert summary.n_bars == 200
    assert summary.eligible_min == 0
    assert summary.eligible_max == 2
    assert summary.coverage[0].symbol == "AUSDT"


def test_watch_panel_keeps_only_eligible_history() -> None:
    panel = _panel(("AUSDT", "BUSDT"))
    mask = eligibility(panel, min_history_days=30, min_quote_volume=1_000_000.0)
    panel.close[:, 1] = np.nan  # BUSDT 永远无效

    watched = watch_panel(panel, mask)

    assert watched.symbols == ("AUSDT",)
    assert watched.close.shape == (200, 1)


def test_render_markdown_states_scope_and_survivor_bias() -> None:
    panel = _panel(("AUSDT", "BUSDT"))
    mask = eligibility(panel, min_history_days=30, min_quote_volume=1_000_000.0)
    text = render_markdown(summarize(panel, mask))

    assert "COIN 面板" in text
    assert "as-of" in text
    assert "survivor-conditional" in text
    assert "不报收益" in text


def test_write_panel_and_report(tmp_path: Path) -> None:
    panel = _panel(("AUSDT", "BUSDT"))
    mask = eligibility(panel, min_history_days=30, min_quote_volume=1_000_000.0)
    summary = summarize(panel, mask)

    directory = write_panel(panel, tmp_path)
    path = write_report(summary, tmp_path)

    assert (directory / "coin_4h_close.parquet").exists()
    assert (directory / "coin_4h_quote_volume.parquet").exists()
    payload = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert payload["schema"] == "coin-panel-v1"
    assert payload["summary"]["symbols"] == 2
