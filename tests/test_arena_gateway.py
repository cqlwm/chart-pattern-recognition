"""工具网关：快照、K 线聚合、下单、撤单、平仓、决策、复盘与打工申请。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from chart_pattern_recognition.arena.bootstrap import initialize_live
from chart_pattern_recognition.arena.config import ArenaConfig
from chart_pattern_recognition.arena.demo import build_demo_dataset
from chart_pattern_recognition.arena.engine import ArenaEngine
from chart_pattern_recognition.arena.enums import (
    AgentStatus,
    EventKind,
    WorkRequestStatus,
)
from chart_pattern_recognition.arena.errors import (
    ArenaConflict,
    ArenaNotFound,
    ArenaValidationError,
)
from chart_pattern_recognition.arena.gateway import ArenaToolGateway
from chart_pattern_recognition.arena.models import MarketBar
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.market.market_cap import MarketCap, MarketCapSource

_T0 = 1_800_000_000


def _dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _config() -> ArenaConfig:
    return ArenaConfig(
        symbols=("BTCUSDT", "ETHUSDT"),
        initial_balance=10_000.0,
        taker_fee=0.0005,
        maker_fee=0.0002,
        slippage=0.0002,
        max_leverage=5.0,
        maintenance_margin_rate=0.005,
        funding_interval_seconds=28_800,
        default_funding_rate=0.0001,
        wage_per_hour=200.0,
        tick_seconds=60,
        history_bars=20,
        max_equity_points=100,
    )


def _bar(
    symbol: str,
    ts: int,
    open_price: float,
    high: float,
    low: float,
    close: float,
    volume: float = 1.0,
) -> MarketBar:
    return MarketBar(
        symbol=symbol,
        ts=ts,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


def _history() -> dict[str, tuple[MarketBar, ...]]:
    btc = tuple(
        _bar(
            "BTCUSDT",
            _T0 - 600 + index * 60,
            100.0 + index,
            101.0 + index,
            99.0 + index,
            100.5 + index,
            float(index + 1),
        )
        for index in range(10)
    )
    eth = (
        _bar("ETHUSDT", _T0 - 60, 10.0, 10.5, 9.5, 10.2, 20.0),
    )
    return {"BTCUSDT": btc, "ETHUSDT": eth}


@pytest.fixture()
def setup(tmp_path: Path) -> tuple[ArenaStore, ArenaConfig, ArenaToolGateway]:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    initialize_live(store, config, now=_T0, history=_history())
    gateway = ArenaToolGateway(store, config)
    return store, config, gateway


def test_snapshot_returns_world_time_account_market_and_state(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    _, _, gateway = setup

    snapshot = gateway.snapshot("agent_01")

    assert snapshot["world_time"] == _T0
    assert snapshot["tick_seconds"] == 60
    agent = snapshot["agent"]
    assert isinstance(agent, dict)
    assert agent["id"] == "agent_01"
    assert agent["status"] == "trading"
    assert agent["equity"] == pytest.approx(10_000.0)
    assert snapshot["positions"] == []
    assert snapshot["orders"] == []
    assert snapshot["work"] is None
    symbols = _list(snapshot["symbols"])
    by_symbol = {str(_dict(item)["symbol"]): _dict(item) for item in symbols}
    btc = by_symbol["BTCUSDT"]
    eth = by_symbol["ETHUSDT"]
    assert btc["mark_price"] == pytest.approx(109.5)
    assert eth["mark_price"] == pytest.approx(10.2)
    assert _dict(btc["bar"])["close"] == pytest.approx(109.5)
    assert btc["market_cap_usd"] is None
    assert btc["circulating_supply"] is None
    assert eth["market_cap_usd"] is None
    assert isinstance(snapshot["snapshot_hash"], str)
    assert len(snapshot["snapshot_hash"]) == 16


def test_snapshot_includes_market_cap_context(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, config, _ = setup
    cap = MarketCap(
        symbol="BTCUSDT",
        market_cap_usd=2_100_000_000_000.0,
        price_usd=105_000.0,
        circulating_supply=20_000_000.0,
        source=MarketCapSource.BINANCE,
        as_of=_T0,
    )
    gateway = ArenaToolGateway(
        store,
        config,
        market_cap_provider=lambda symbol: cap if symbol == "BTCUSDT" else None,
    )

    snapshot = gateway.snapshot("agent_01")

    by_symbol = {
        str(_dict(item)["symbol"]): _dict(item)
        for item in _list(snapshot["symbols"])
    }
    btc = by_symbol["BTCUSDT"]
    eth = by_symbol["ETHUSDT"]
    assert btc["market_cap_usd"] == pytest.approx(2_100_000_000_000.0)
    assert btc["circulating_supply"] == pytest.approx(20_000_000.0)
    assert eth["market_cap_usd"] is None
    assert eth["circulating_supply"] is None


def test_snapshot_market_cap_present_when_symbol_has_no_bars(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, config, _ = setup
    extended = replace(config, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"))
    cap = MarketCap(
        symbol="SOLUSDT",
        market_cap_usd=100_000_000_000.0,
        price_usd=200.0,
        circulating_supply=500_000_000.0,
        source=MarketCapSource.BINANCE,
        as_of=_T0,
    )
    gateway = ArenaToolGateway(
        store,
        extended,
        market_cap_provider=lambda symbol: cap if symbol == "SOLUSDT" else None,
    )

    snapshot = gateway.snapshot("agent_01")

    by_symbol = {
        str(_dict(item)["symbol"]): _dict(item)
        for item in _list(snapshot["symbols"])
    }
    sol = by_symbol["SOLUSDT"]
    assert sol["mark_price"] is None
    assert sol["market_cap_usd"] == pytest.approx(100_000_000_000.0)
    assert sol["circulating_supply"] == pytest.approx(500_000_000.0)


def test_klines_aggregates_closed_bars_only(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    _, _, gateway = setup

    result = gateway.klines("BTCUSDT", interval="5m", limit=10)

    assert result["symbol"] == "BTCUSDT"
    assert result["interval"] == "5m"
    assert result["world_time"] == _T0
    bars = _list(result["bars"])
    assert len(bars) == 2
    first = _dict(bars[0])
    second = _dict(bars[1])
    assert first["time"] == _T0 - 600
    assert first["open"] == pytest.approx(100.0)
    assert first["high"] == pytest.approx(105.0)
    assert first["low"] == pytest.approx(99.0)
    assert first["close"] == pytest.approx(104.5)
    assert first["volume"] == pytest.approx(15.0)
    assert second["time"] == _T0 - 300
    assert second["open"] == pytest.approx(105.0)
    assert second["high"] == pytest.approx(110.0)
    assert second["low"] == pytest.approx(104.0)
    assert second["close"] == pytest.approx(109.5)
    assert second["volume"] == pytest.approx(40.0)

    limited = gateway.klines("BTCUSDT", interval="5m", limit=1)
    limited_bars = _list(limited["bars"])
    assert len(limited_bars) == 1
    assert _dict(limited_bars[0])["time"] == _T0 - 300

    with pytest.raises(ArenaValidationError):
        gateway.klines("BTCUSDT", interval="1w", limit=10)
    with pytest.raises(ArenaValidationError):
        gateway.klines("SOLUSDT", interval="1m", limit=10)


def test_place_market_order_creates_pending_order(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, _, gateway = setup

    order = gateway.place_order(
        "agent_01",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=1.0,
        leverage=2.0,
        stop_loss=95.0,
        take_profit=120.0,
    )

    assert order["status"] == "open"
    assert order["order_type"] == "market"
    assert order["side"] == "buy"
    assert order["position_side"] == "long"
    assert order["price"] == pytest.approx(109.5)
    assert order["quantity"] == pytest.approx(1.0)
    assert order["leverage"] == pytest.approx(2.0)
    assert order["stop_loss"] == pytest.approx(95.0)
    assert order["take_profit"] == pytest.approx(120.0)
    stored = store.get_order(str(order["id"]))
    assert stored is not None
    assert stored.status.value == "open"

    by_notional = gateway.place_order(
        "agent_01",
        symbol="ETHUSDT",
        side="sell",
        order_type="market",
        notional=204.0,
        leverage=1.0,
    )
    assert by_notional["position_side"] == "short"
    assert by_notional["quantity"] == pytest.approx(20.0)


def test_place_order_validation_errors(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, _, gateway = setup

    with pytest.raises(ArenaValidationError):
        gateway.place_order(
            "agent_01", symbol="SOLUSDT", side="buy", order_type="market", quantity=1.0
        )
    with pytest.raises(ArenaValidationError):
        gateway.place_order(
            "agent_01",
            symbol="BTCUSDT",
            side="buy",
            order_type="market",
            quantity=1.0,
            leverage=6.0,
        )
    with pytest.raises(ArenaValidationError):
        gateway.place_order(
            "agent_01", symbol="BTCUSDT", side="buy", order_type="limit", quantity=1.0
        )
    with pytest.raises(ArenaValidationError):
        gateway.place_order(
            "agent_01",
            symbol="BTCUSDT",
            side="buy",
            order_type="market",
            quantity=1.0,
            stop_loss=120.0,
        )
    with pytest.raises(ArenaNotFound):
        gateway.place_order(
            "missing", symbol="BTCUSDT", side="buy", order_type="market", quantity=1.0
        )

    agent = store.get_agent("agent_02")
    assert agent is not None
    store.update_agent(replace(agent, status=AgentStatus.WORKING))
    with pytest.raises(ArenaConflict):
        gateway.place_order(
            "agent_02", symbol="BTCUSDT", side="buy", order_type="market", quantity=1.0
        )


def test_limit_order_and_cancel_lifecycle(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, _, gateway = setup

    order = gateway.place_order(
        "agent_01",
        symbol="BTCUSDT",
        side="buy",
        order_type="limit",
        price=99.0,
        quantity=0.5,
        leverage=2.0,
    )
    assert order["price"] == pytest.approx(99.0)
    assert order["status"] == "open"

    canceled = gateway.cancel_order("agent_01", str(order["id"]))
    assert canceled["status"] == "canceled"
    assert canceled["reason"] != ""
    stored = store.get_order(str(order["id"]))
    assert stored is not None
    assert stored.status.value == "canceled"

    with pytest.raises(ArenaConflict):
        gateway.cancel_order("agent_01", str(order["id"]))
    with pytest.raises(ArenaNotFound):
        gateway.cancel_order("agent_02", str(order["id"]))
    with pytest.raises(ArenaNotFound):
        gateway.cancel_order("agent_01", "ord_missing")


def test_close_position_creates_reduce_only_order(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, config, gateway = setup
    gateway.place_order(
        "agent_01",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=1.0,
        leverage=2.0,
    )
    engine = ArenaEngine(store, config)
    engine.process_tick(
        {
            "BTCUSDT": _bar("BTCUSDT", _T0, 110.0, 111.0, 109.0, 110.5),
            "ETHUSDT": _bar("ETHUSDT", _T0, 10.2, 10.4, 10.0, 10.3),
        }
    )

    order = gateway.close_position("agent_01", symbol="BTCUSDT", quantity=0.5)
    assert order["side"] == "sell"
    assert order["position_side"] == "long"
    assert order["order_type"] == "market"
    assert order["reduce_only"] is True
    assert order["quantity"] == pytest.approx(0.5)
    assert order["leverage"] == pytest.approx(2.0)
    assert order["price"] == pytest.approx(110.5)

    full = gateway.close_position("agent_01", symbol="BTCUSDT")
    assert full["quantity"] == pytest.approx(1.0)
    with pytest.raises(ArenaNotFound):
        gateway.close_position("agent_02", symbol="BTCUSDT")
    with pytest.raises(ArenaValidationError):
        gateway.close_position("agent_01", symbol="BTCUSDT", quantity=2.0)


def test_record_decision_computes_snapshot_hash(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, _, gateway = setup

    first = gateway.record_decision(
        "agent_01",
        action="no_trade",
        summary="观望",
        reason="波动率不足",
        no_trade_reason="等待收盘确认",
        tool_calls=("get_snapshot", "get_klines"),
    )
    second = gateway.record_decision(
        "agent_01",
        action="hold",
        summary="保持空仓",
        reason="无信号",
    )

    assert first["action"] == "no_trade"
    assert first["ts"] == _T0
    assert first["no_trade_reason"] == "等待收盘确认"
    assert first["tool_calls"] == ["get_snapshot", "get_klines"]
    assert first["snapshot_hash"] == second["snapshot_hash"]
    assert len(str(first["snapshot_hash"])) == 16
    decisions = store.list_decisions("agent_01")
    assert len(decisions) == 2

    with pytest.raises(ArenaValidationError):
        gateway.record_decision(
            "agent_01", action="buy", summary="x", reason="y"
        )
    with pytest.raises(ArenaNotFound):
        gateway.record_decision(
            "missing", action="no_trade", summary="x", reason="y"
        )


def test_write_review_uses_period_result_and_emits_event(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, _, gateway = setup

    review = gateway.write_review(
        "agent_01",
        period="day",
        title="复盘：耐心等待",
        content="今天没有信号，保持空仓是正确的。",
        tags=("纪律", "空仓"),
    )

    assert review["period"] == "day"
    assert review["result_pct"] == pytest.approx(0.0)
    assert review["tags"] == ["纪律", "空仓"]
    assert review["ts"] == _T0
    reviews = store.list_reviews("agent_01")
    assert len(reviews) == 1
    events = store.list_events()
    assert events[0].kind is EventKind.REVIEW
    assert "复盘" in events[0].message

    with pytest.raises(ArenaValidationError):
        gateway.write_review(
            "agent_01", period="month", title="x", content="y"
        )
    with pytest.raises(ArenaValidationError):
        gateway.write_review(
            "agent_01", period="day", title="", content="y"
        )


def test_request_work_only_when_bankrupt(
    setup: tuple[ArenaStore, ArenaConfig, ArenaToolGateway],
) -> None:
    store, _, gateway = setup

    with pytest.raises(ArenaConflict):
        gateway.request_work(
            "agent_01", job="delivery", duration_seconds=3_600
        )

    agent = store.get_agent("agent_01")
    assert agent is not None
    store.update_agent(replace(agent, status=AgentStatus.BANKRUPT))
    request = gateway.request_work(
        "agent_01", job="delivery", duration_seconds=3_600
    )
    assert request["status"] == "pending"
    assert request["job"] == "delivery"
    assert request["duration_seconds"] == 3_600
    assert request["requested_at"] == _T0
    pending = store.list_pending_work_requests()
    assert len(pending) == 1
    assert pending[0].status is WorkRequestStatus.PENDING

    with pytest.raises(ArenaValidationError):
        gateway.request_work("agent_01", job="unknown", duration_seconds=60)
    with pytest.raises(ArenaValidationError):
        gateway.request_work("agent_01", job="delivery", duration_seconds=10)
    with pytest.raises(ArenaValidationError):
        gateway.request_work(
            "agent_01", job="delivery", duration_seconds=999_999
        )


def test_gateway_requires_live_state(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "demo.db")
    store.replace_dataset(build_demo_dataset(_T0))
    gateway = ArenaToolGateway(store, _config())

    with pytest.raises(ArenaConflict):
        gateway.snapshot("agent_01")
    with pytest.raises(ArenaConflict):
        gateway.place_order(
            "agent_01", symbol="BTCUSDT", side="buy", order_type="market", quantity=1.0
        )
    store.close()
