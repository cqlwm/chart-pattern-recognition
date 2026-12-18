"""行情 feed 与 runner：初始化、补跑 tick、自动清演示数据与网关联动。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pandas as pd
import pytest

from chart_pattern_recognition.arena.bootstrap import initialize_live
from chart_pattern_recognition.arena.config import ArenaConfig
from chart_pattern_recognition.arena.demo import build_demo_dataset
from chart_pattern_recognition.arena.engine import TickReport
from chart_pattern_recognition.arena.enums import AgentStatus, ArenaDataMode, EventKind
from chart_pattern_recognition.arena.feed import bars_from_frame
from chart_pattern_recognition.arena.gateway import ArenaToolGateway
from chart_pattern_recognition.arena.models import MarketBar
from chart_pattern_recognition.arena.runner import ArenaRunner
from chart_pattern_recognition.arena.store import ArenaStore

_T0 = 1_800_000_000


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
        history_bars=10,
        max_equity_points=100,
    )


def _bar(
    symbol: str,
    ts: int,
    open_price: float,
    close: float,
) -> MarketBar:
    high = max(open_price, close) * 1.001
    low = min(open_price, close) * 0.999
    return MarketBar(
        symbol=symbol,
        ts=ts,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=10.0,
    )


class FakeFeed:
    def __init__(self, bars: Mapping[str, Sequence[MarketBar]]) -> None:
        self._bars: dict[str, list[MarketBar]] = {
            symbol: list(items) for symbol, items in bars.items()
        }
        self.funding_calls = 0

    def add(self, bar: MarketBar) -> None:
        self._bars.setdefault(bar.symbol, []).append(bar)
        self._bars[bar.symbol].sort(key=lambda item: item.ts)

    def closed_bars(self, symbol: str, limit: int) -> list[MarketBar]:
        return self._bars.get(symbol, [])[-limit:]

    def funding_rates(self, symbols: Sequence[str]) -> Mapping[str, float]:
        del symbols
        self.funding_calls += 1
        return {"BTCUSDT": 0.0001, "ETHUSDT": 0.0001}


def _history() -> dict[str, list[MarketBar]]:
    return {
        "BTCUSDT": [_bar("BTCUSDT", _T0 - 120, 100.0, 100.0)],
        "ETHUSDT": [_bar("ETHUSDT", _T0 - 120, 10.0, 10.0)],
    }


def test_runner_initializes_live_from_history(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    store.replace_dataset(build_demo_dataset(_T0))
    feed = FakeFeed(_history())
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0)

    reports = runner.run_once()

    assert reports == []
    state = store.state()
    assert state is not None
    assert state.data_mode is ArenaDataMode.LIVE
    assert state.world_time == _T0 - 60
    assert state.last_bar_time == _T0 - 120
    assert store.list_agents()[0].status is AgentStatus.TRADING
    assert store.list_orders("agent_01") == []
    assert store.list_events() == []
    assert len(store.list_bars("BTCUSDT")) == 1
    assert feed.funding_calls == 0
    store.close()


def test_runner_processes_new_tick_and_fills_gateway_order(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    feed = FakeFeed(_history())
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0)
    runner.run_once()
    gateway = ArenaToolGateway(store, config)
    gateway.place_order(
        "agent_01",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=1.0,
        leverage=2.0,
    )
    feed.add(_bar("BTCUSDT", _T0 - 60, 100.0, 101.0))
    feed.add(_bar("ETHUSDT", _T0 - 60, 10.0, 10.2))

    reports = runner.run_once()

    assert len(reports) == 1
    report = reports[0]
    assert isinstance(report, TickReport)
    assert report.tick_time == _T0
    assert report.filled_orders == 1
    positions = store.list_positions("agent_01")
    assert len(positions) == 1
    assert positions[0].entry_price == pytest.approx(100.02)
    state = store.state()
    assert state is not None
    assert state.world_time == _T0
    assert state.last_bar_time == _T0 - 60
    snapshot = gateway.snapshot("agent_01")
    assert snapshot["world_time"] == _T0
    positions = snapshot["positions"]
    assert isinstance(positions, list)
    assert len(cast(list[object], positions)) == 1
    store.close()


def test_runner_catches_up_missed_ticks_in_order(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    feed = FakeFeed(_history())
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0 + 180)
    runner.run_once()
    for offset in (-60, 0, 60):
        feed.add(_bar("BTCUSDT", _T0 + offset, 100.0 + offset / 60.0, 101.0))
        feed.add(_bar("ETHUSDT", _T0 + offset, 10.0, 10.1))

    reports = runner.run_once()

    assert [report.tick_time for report in reports] == [
        _T0,
        _T0 + 60,
        _T0 + 120,
    ]
    state = store.state()
    assert state is not None
    assert state.last_bar_time == _T0 + 60
    assert state.world_time == _T0 + 120
    points = store.list_equity("agent_01")
    assert len(points) == 4
    store.close()


def test_runner_skips_when_no_new_bar(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    feed = FakeFeed(_history())
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0)
    runner.run_once()

    assert runner.run_once() == []
    assert runner.run_once() == []
    store.close()


def test_runner_fetches_funding_rates_on_boundary(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    # 初始化到 07:58，随后补 07:59 与 08:00 两个 tick；08:00 是资金费边界。
    feed = FakeFeed(
        {
            "BTCUSDT": [_bar("BTCUSDT", _T0 - 180, 100.0, 100.0)],
            "ETHUSDT": [_bar("ETHUSDT", _T0 - 180, 10.0, 10.0)],
        }
    )
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0)
    runner.run_once()
    for offset in (-120, -60):
        feed.add(_bar("BTCUSDT", _T0 + offset, 100.0, 100.0))
        feed.add(_bar("ETHUSDT", _T0 + offset, 10.0, 10.0))

    reports = runner.run_once()

    assert [report.tick_time for report in reports] == [_T0 - 60, _T0]
    assert feed.funding_calls == 1
    store.close()


def test_runner_reset_rebuilds_live_state(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    feed = FakeFeed(_history())
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0)
    runner.run_once()
    ArenaToolGateway(store, config).place_order(
        "agent_01",
        symbol="BTCUSDT",
        side="buy",
        order_type="market",
        quantity=1.0,
        leverage=2.0,
    )
    feed.add(_bar("BTCUSDT", _T0 - 60, 100.0, 101.0))
    feed.add(_bar("ETHUSDT", _T0 - 60, 10.0, 10.2))
    runner.run_once()
    assert store.list_events()

    runner.reset()

    state = store.state()
    assert state is not None
    assert state.world_time == _T0
    assert state.last_bar_time == _T0 - 60
    assert store.list_events() == []
    assert store.list_equity("agent_01")[0].equity == pytest.approx(10_000.0)
    store.close()


def test_initialize_live_helper_keeps_gateway_usable(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    initialize_live(store, config, now=_T0, history=_history())
    gateway = ArenaToolGateway(store, config)
    snapshot = gateway.snapshot("agent_01")
    assert snapshot["world_time"] == _T0 - 60
    store.close()


def test_bars_from_frame_converts_and_filters_forming_bar() -> None:
    frame = pd.DataFrame(
        {
            "time": [_T0 - 120, _T0 - 60, _T0],
            "open": [100.0, 101.0, 102.0],
            "high": [101.0, 102.0, 103.0],
            "low": [99.0, 100.0, 101.0],
            "close": [100.5, 101.5, 102.5],
            "volume": [10.0, 20.0, 30.0],
        }
    )

    bars = bars_from_frame(frame, "BTCUSDT", now=_T0)

    assert [bar.ts for bar in bars] == [_T0 - 120, _T0 - 60]
    assert bars[0].symbol == "BTCUSDT"
    assert bars[0].close == pytest.approx(100.5)
    assert bars[1].volume == pytest.approx(20.0)


def test_runner_rejects_demo_db_without_live_state(tmp_path: Path) -> None:
    store = ArenaStore(tmp_path / "arena.db")
    config = _config()
    store.replace_dataset(build_demo_dataset(_T0))
    feed = FakeFeed(_history())
    runner = ArenaRunner(store, feed, config, clock=lambda: _T0)

    runner.run_once()

    state = store.state()
    assert state is not None
    assert state.data_mode is ArenaDataMode.LIVE
    agent = store.get_agent("agent_01")
    assert agent is not None
    assert agent.equity == pytest.approx(10_000.0)
    assert not any(
        event.kind is EventKind.LIQUIDATION for event in store.list_events()
    )
    store.close()
