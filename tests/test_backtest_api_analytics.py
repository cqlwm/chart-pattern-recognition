"""回测账户派生层 API：默认参数、spec_hash 隔离、all_history 与空成交边界。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

import chart_pattern_recognition.server.app as api_module
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.market import quotes
from chart_pattern_recognition.market.klines_store import empty_frame
from chart_pattern_recognition.server import research_api, windows
from chart_pattern_recognition.server.strategy_schemas import BacktestRequest
from chart_pattern_recognition.strategy import BacktestQuery
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    SignalFrame,
)

_START_TIME = 1_700_000_000


def _frame() -> pd.DataFrame:
    index = np.arange(600, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    return pd.DataFrame(
        {
            "time": _START_TIME + index.astype(np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 10.0 + (index % 5),
        }
    )


@pytest.fixture()
def corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把行情层换成固定 600 根合成 K 线，避免测试触网。"""

    def fake_load(instrument: Instrument, request: object) -> pd.DataFrame:
        return _frame()

    monkeypatch.setattr(windows, "load_backtest_frame", fake_load)
    monkeypatch.setattr(research_api, "LEDGER_PATH", tmp_path / "trials.jsonl")
    return tmp_path


def _post(payload: Mapping[str, object]) -> Response:
    body = {"market": "spot", **payload}
    return TestClient(api_module.app).post("/api/backtest", json=body)


def _base_payload() -> dict[str, object]:
    return {
        "strategy_id": "alpha_breakout_flip",
        "symbol": "BTCUSDT",
        "interval": "5m",
    }


def test_default_account_analytics_uses_initial_capital(corpus: Path) -> None:
    response = _post(_base_payload())

    assert response.status_code == 200, response.text
    payload = response.json()
    metrics = payload["metrics"]
    account = payload["analytics"]["account"]
    assert account["initial_capital"] == pytest.approx(100_000.0)
    assert account["order_notional"] == pytest.approx(100_000.0)
    assert account["sizing"] == "fixed_notional"
    assert account["leverage_long"] == 1.0
    assert account["leverage_short"] == 1.0
    assert account["total_pnl"] == pytest.approx(100_000.0 * metrics["total_net"])
    assert account["final_equity"] == pytest.approx(100_000.0 + account["total_pnl"])
    assert account["total_return"] == pytest.approx(metrics["total_net"])
    assert account["max_drawdown"] == pytest.approx(100_000.0 * metrics["max_drawdown"])
    assert account["max_drawdown_pct"] == pytest.approx(metrics["max_drawdown"])
    assert account["total_liquidations"] == 0
    assert account["equity_curve"], "权益曲线必须非空"
    assert account["equity_curve"][-1]["value"] == pytest.approx(
        account["final_equity"]
    )


def test_default_analytics_contains_all_sections(corpus: Path) -> None:
    payload = _post(_base_payload()).json()
    analytics = payload["analytics"]
    metrics = payload["metrics"]

    assert set(analytics) == {
        "account",
        "benchmark",
        "periodical",
        "growth_decline",
        "trade_analysis",
    }
    frame = _frame()
    first_close = float(frame["close"].iloc[0])
    last_close = float(frame["close"].iloc[-1])
    assert analytics["benchmark"]["buy_hold_return"] == pytest.approx(
        last_close / first_close - 1
    )
    assert analytics["periodical"]["total_return"] == pytest.approx(
        analytics["account"]["total_return"]
    )
    assert analytics["periodical"]["cagr"] is not None
    assert set(analytics["periodical"]["periods"]) == {
        "daily",
        "weekly",
        "quarterly",
        "yearly",
    }
    daily = analytics["periodical"]["periods"]["daily"]
    assert daily, "有成交的日周期必须返回"
    assert "return" in daily[0] and "return_" not in daily[0]

    distribution = analytics["trade_analysis"]["distribution"]
    assert sum(bucket["all"] for bucket in distribution["bins"]) == metrics["n"]
    assert {"lower", "upper", "all", "long", "short"} <= set(
        distribution["bins"][0]
    )
    patterns = analytics["trade_analysis"]["time_patterns"]
    assert len(patterns["by_hour"]) == 24
    assert len(patterns["by_weekday"]) == 7
    assert len(patterns["by_month"]) == 12
    excursions = analytics["trade_analysis"]["excursions"]
    assert len(excursions["points"]) == metrics["n"]
    assert analytics["growth_decline"]["max_drawdown"] == pytest.approx(
        analytics["account"]["max_drawdown"]
    )


def test_analytics_uses_full_trades_when_trade_list_truncated(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "chart_pattern_recognition.strategy.service._MAX_TRADE_ROWS", 1
    )
    payload = _post(_base_payload()).json()

    assert payload["trades_truncated"] is True
    assert len(payload["trades"]) == 1
    n = payload["metrics"]["n"]
    assert n > 1
    distribution = payload["analytics"]["trade_analysis"]["distribution"]
    assert sum(bucket["all"] for bucket in distribution["bins"]) == n
    excursions = payload["analytics"]["trade_analysis"]["excursions"]
    assert len(excursions["points"]) == n
    returned = payload["trades"][0]
    assert returned["number"] == n, "截断后仍保留全量序号"
    assert returned["cumulative_net"] == pytest.approx(
        payload["metrics"]["total_net"]
    ), "最后一笔的累计净收益等于全量总净收益"


def test_custom_account_changes_amounts_but_not_spec_hash(corpus: Path) -> None:
    base = _post(_base_payload()).json()
    custom = _post(
        {
            **_base_payload(),
            "account": {
                "initial_capital": 50_000.0,
                "order_notional": 25_000.0,
                "leverage_long": 2.0,
                "leverage_short": 4.0,
            },
        }
    )

    assert custom.status_code == 200, custom.text
    payload = custom.json()
    assert payload["ledger"]["spec_hash"] == base["ledger"]["spec_hash"], (
        "账户参数是展示参数，不能改变研究口径的 spec 身份"
    )
    account = payload["analytics"]["account"]
    assert account["initial_capital"] == pytest.approx(50_000.0)
    assert account["order_notional"] == pytest.approx(25_000.0)
    assert account["leverage_long"] == 2.0
    assert account["leverage_short"] == 4.0
    assert account["final_equity"] == pytest.approx(
        50_000.0 + 25_000.0 * base["metrics"]["total_net"]
    )
    assert payload["analytics"]["trade_analysis"]["distribution"][
        "expectancy_u"
    ] == pytest.approx(25_000.0 * base["metrics"]["mean_net"])
    assert payload["trades"][0]["pnl_u"] == pytest.approx(
        25_000.0 * payload["trades"][0]["net"]
    )


def test_trade_dto_exposes_number_pnl_cumulative_and_duration(corpus: Path) -> None:
    payload = _post(_base_payload()).json()
    trades = payload["trades"]
    account = payload["analytics"]["account"]

    assert trades
    assert [trade["number"] for trade in trades] == list(
        range(1, len(trades) + 1)
    )
    running = 0.0
    for trade in trades:
        running += trade["net"]
        assert trade["pnl_u"] == pytest.approx(
            account["order_notional"] * trade["net"]
        )
        assert trade["cumulative_net"] == pytest.approx(running)
        assert trade["duration_seconds"] == trade["exit_time"] - trade["entry_time"]


def test_strategy_notional_uses_trade_layer_notional(corpus: Path) -> None:
    base = _post(_base_payload()).json()
    response = _post(
        {
            **_base_payload(),
            "account": {"sizing": "strategy_notional"},
        }
    )

    assert response.status_code == 200, response.text
    account = response.json()["analytics"]["account"]
    assert account["sizing"] == "strategy_notional"
    assert account["final_equity"] == pytest.approx(
        100_000.0 + base["metrics"]["total_net"]
    ), "普通策略 notional=1 时按 1 U/单位换算"


@pytest.mark.parametrize(
    "account",
    [
        {"leverage_long": 0.5},
        {"leverage_short": 101.0},
        {"initial_capital": 0.0},
        {"order_notional": -1.0},
    ],
)
def test_invalid_account_config_returns_422(
    corpus: Path, account: Mapping[str, object]
) -> None:
    response = _post({**_base_payload(), "account": dict(account)})

    assert response.status_code == 422


def test_all_history_and_range_are_mutually_exclusive(corpus: Path) -> None:
    response = _post(
        {
            **_base_payload(),
            "all_history": True,
            "start": "2026-01-01",
            "end": "2026-02-01",
        }
    )

    assert response.status_code == 422


def test_all_history_reads_cached_frame_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _frame()
    calls: dict[str, str] = {}

    def fake_cached(instrument: Instrument, interval: str) -> pd.DataFrame:
        calls["interval"] = interval
        return frame

    monkeypatch.setattr(quotes, "load_cached_ohlcv", fake_cached)
    monkeypatch.setattr(research_api, "LEDGER_PATH", tmp_path / "trials.jsonl")

    response = _post({**_base_payload(), "all_history": True})

    assert response.status_code == 200, response.text
    assert calls["interval"] == "5m"
    assert response.json()["metrics"]["n"] > 0


def test_all_history_empty_cache_returns_404(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_cached(instrument: Instrument, interval: str) -> pd.DataFrame:
        return empty_frame()

    monkeypatch.setattr(quotes, "load_cached_ohlcv", fake_cached)

    response = _post({**_base_payload(), "all_history": True})

    assert response.status_code == 404
    assert "缓存" in response.json()["detail"]


def test_load_backtest_frame_all_history_uses_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _frame()
    calls: dict[str, str] = {}

    def fake_cached(instrument: Instrument, interval: str) -> pd.DataFrame:
        calls["interval"] = interval
        return frame

    monkeypatch.setattr(quotes, "load_cached_ohlcv", fake_cached)
    request = BacktestRequest(
        strategy_id="alpha_breakout_flip",
        symbol="BTCUSDT",
        interval="5m",
        market=Market.SPOT,
        all_history=True,
    )

    result = windows.load_backtest_frame(Instrument(Market.SPOT, "BTCUSDT"), request)

    assert result is frame
    assert calls["interval"] == "5m"


def test_query_rejects_all_history_with_start() -> None:
    with pytest.raises(ValueError):
        BacktestQuery(
            strategy_id="alpha_breakout_flip",
            instrument=Instrument(Market.SPOT, "BTCUSDT"),
            interval="5m",
            start=datetime(2026, 1, 1, tzinfo=UTC),
            all_history=True,
        )


class _OpenAtFrameEndStrategy:
    """测试替身：最后一根才开多，确保帧末一定存在未平仓持仓。"""

    id = "test_open_at_frame_end"
    name = "帧末未平仓测试策略"
    description = ""
    version = "0.0.1"
    family = "test"
    hypothesis_id = "test:test_open_at_frame_end"
    lifecycle = Lifecycle.ACTIVE
    intervals = ("5m",)
    params: tuple[ParamSpec, ...] = ()
    requires_htf = False
    exit_mode = ExitMode.STATIC

    def signals(
        self,
        frame: pd.DataFrame,
        params: Mapping[str, float],
        *,
        htf: pd.DataFrame | None = None,
    ) -> SignalFrame:
        del params, htf
        n = len(frame)
        entry = np.zeros(n, dtype=np.bool_)
        entry[-1] = True
        empty = np.zeros(n, dtype=np.bool_)
        stop = np.full(n, np.nan, dtype=np.float64)
        stop[-1] = float(frame["close"].to_numpy(dtype=np.float64)[-1]) * 0.9
        return SignalFrame(
            entry_long=entry,
            entry_short=empty,
            exit_long=empty,
            exit_short=empty,
            barriers=Barriers(
                stop=stop,
                target=np.full(n, np.nan, dtype=np.float64),
                deadline=np.full(n, -1, dtype=np.int64),
            ),
            frame_end=FrameEnd.DROP,
        )


def test_drop_open_positions_do_not_enter_account_analytics(
    corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    strategy = _OpenAtFrameEndStrategy()
    frame = _frame()

    def fake_get_strategy(strategy_id: str) -> _OpenAtFrameEndStrategy:
        return strategy

    def fake_load(instrument: Instrument, request: object) -> pd.DataFrame:
        return frame

    monkeypatch.setattr(research_api, "get_strategy", fake_get_strategy)
    monkeypatch.setattr(
        "chart_pattern_recognition.strategy.service.get_strategy", fake_get_strategy
    )
    monkeypatch.setattr(windows, "load_backtest_frame", fake_load)

    response = _post(
        {"strategy_id": strategy.id, "symbol": "BTCUSDT", "interval": "5m"}
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["trades"] == []
    assert len(payload["open_positions"]) == 1
    account = payload["analytics"]["account"]
    assert account["total_pnl"] == 0.0
    assert account["final_equity"] == pytest.approx(100_000.0)
    assert all(
        point["value"] == pytest.approx(100_000.0)
        for point in account["equity_curve"]
    ), "帧末未平仓持仓不得进入账户权益曲线"
    analytics = payload["analytics"]
    assert analytics["trade_analysis"]["distribution"]["bins"] == []
    assert analytics["trade_analysis"]["streaks"]["runs"] == []
    assert analytics["trade_analysis"]["excursions"]["points"] == []
    assert analytics["growth_decline"]["segments"] == []
    assert analytics["periodical"]["periods"]["daily"] == []
    assert analytics["periodical"]["cagr"] == pytest.approx(0.0)
    assert analytics["periodical"]["sharpe"] is None
    assert analytics["periodical"]["sortino"] is None
    assert analytics["benchmark"]["buy_hold_return"] == pytest.approx(
        float(frame["close"].iloc[-1]) / float(frame["close"].iloc[0]) - 1
    )
