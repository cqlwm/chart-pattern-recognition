"""tick 引擎：撮合、费用、强平、资金费、打工、破产与统计。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from chart_pattern_recognition.arena.bootstrap import initialize_live
from chart_pattern_recognition.arena.config import ArenaConfig
from chart_pattern_recognition.arena.demo import build_demo_dataset
from chart_pattern_recognition.arena.engine import ArenaEngine
from chart_pattern_recognition.arena.enums import (
    AgentStatus,
    ArenaDataMode,
    ArenaExitReason,
    ArenaOrderStatus,
    EventKind,
    LeaderboardPeriod,
    WorkJob,
    WorkRequestStatus,
)
from chart_pattern_recognition.arena.errors import ArenaEngineError
from chart_pattern_recognition.arena.models import (
    MarketBar,
    Order,
    Position,
    WorkRequest,
)
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.trading.enums import OrderSide, OrderType, PositionSide

_T0 = 1_800_000_000  # 2027-01-15 08:00:00 UTC，恰好是资金费结算点
_TICK1 = _T0 + 60


def _config(**overrides: object) -> ArenaConfig:
    base = ArenaConfig(
        symbols=("BTCUSDT",),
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
    return replace(base, **overrides)


def _bar(
    ts: int,
    open_price: float,
    high: float,
    low: float,
    close: float,
    *,
    symbol: str = "BTCUSDT",
) -> MarketBar:
    return MarketBar(
        symbol=symbol,
        ts=ts,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=100.0,
    )


def _store(tmp_path: Path) -> ArenaStore:
    return ArenaStore(tmp_path / "arena.db")


def _order(
    *,
    order_id: str = "ord_test_1",
    agent_id: str = "agent_01",
    symbol: str = "BTCUSDT",
    side: OrderSide = OrderSide.BUY,
    position_side: PositionSide = PositionSide.LONG,
    order_type: OrderType = OrderType.MARKET,
    price: float = 0.0,
    quantity: float = 1.0,
    reduce_only: bool = False,
    created_at: int = _T0,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    reason: str = "",
    leverage: float = 2.0,
) -> Order:
    return Order(
        id=order_id,
        agent_id=agent_id,
        symbol=symbol,
        side=side,
        position_side=position_side,
        order_type=order_type,
        price=price,
        quantity=quantity,
        status=ArenaOrderStatus.OPEN,
        reduce_only=reduce_only,
        created_at=created_at,
        filled_at=None,
        stop_loss=stop_loss,
        take_profit=take_profit,
        reason=reason,
        leverage=leverage,
    )


def _agent_balance(store: ArenaStore, agent_id: str = "agent_01") -> float:
    agent = store.get_agent(agent_id)
    assert agent is not None
    return agent.balance


def test_initialize_live_clears_demo_and_creates_clean_state(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.replace_dataset(build_demo_dataset(_T0))
    config = _config()

    initialize_live(store, config, now=_T0)

    state = store.state()
    assert state is not None
    assert state.data_mode is ArenaDataMode.LIVE
    assert state.world_time == _T0
    assert state.last_bar_time is None
    assert state.benchmark_start is None
    assert store.season() is not None
    assert store.season().day == 1  # type: ignore[union-attr]
    assert store.list_orders("agent_01") == []
    assert store.list_positions("agent_01") == []
    assert store.list_trades("agent_01") == []
    assert store.list_decisions("agent_01") == []
    assert store.list_reviews("agent_01") == []
    assert store.list_events() == []

    agents = store.list_agents()
    assert len(agents) == 10
    assert all(agent.equity == pytest.approx(10_000.0) for agent in agents)
    assert all(agent.status is AgentStatus.TRADING for agent in agents)
    assert len(store.list_agent_configs()) == 10
    for period in LeaderboardPeriod:
        stats = store.list_period_stats(period)
        assert len(stats) == 10
        assert all(stat.pnl_pct == 0.0 for stat in stats)
    for agent in agents:
        points = store.list_equity(agent.id)
        assert len(points) == 1
        assert points[0].ts == _T0
        assert points[0].equity == pytest.approx(10_000.0)
    benchmark = store.list_benchmark()
    assert len(benchmark) == 1
    assert benchmark[0].ts == _T0
    store.close()


def test_initialize_live_seeds_history_and_world_time(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    history = {
        "BTCUSDT": (
            _bar(_T0 - 120, 99.0, 100.0, 98.0, 99.5),
            _bar(_T0 - 60, 99.5, 101.0, 99.0, 100.0),
        )
    }

    initialize_live(store, config, now=_T0, history=history)

    state = store.state()
    assert state is not None
    assert state.world_time == _T0
    assert state.last_bar_time == _T0 - 60
    assert state.benchmark_start == pytest.approx(100.0)
    bars = store.list_bars("BTCUSDT")
    assert [bar.ts for bar in bars] == [_T0 - 120, _T0 - 60]
    store.close()


def test_market_order_fills_next_tick_at_open_with_slippage_and_fee(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1.0))
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 102.0, 99.0, 101.0)}
    )

    assert report.tick_time == _TICK1
    assert report.filled_orders == 1
    assert report.rejected_orders == 0

    order = store.get_order("ord_test_1")
    assert order is not None
    assert order.status is ArenaOrderStatus.FILLED
    assert order.filled_price == pytest.approx(100.02)
    assert order.fee == pytest.approx(100.02 * 0.0005)
    assert order.slippage_cost == pytest.approx(0.02)
    assert order.filled_at == _TICK1

    positions = store.list_positions("agent_01")
    assert len(positions) == 1
    position = positions[0]
    assert position.symbol == "BTCUSDT"
    assert position.side is PositionSide.LONG
    assert position.quantity == pytest.approx(1.0)
    assert position.entry_price == pytest.approx(100.02)
    assert position.leverage == pytest.approx(2.0)
    assert position.mark_price == pytest.approx(101.0)
    assert position.unrealized_pnl == pytest.approx(0.98)
    assert position.entry_fee == pytest.approx(100.02 * 0.0005)
    assert position.liquidation_price == pytest.approx(100.02 * 0.5025)

    agent = store.get_agent("agent_01")
    assert agent is not None
    assert agent.balance == pytest.approx(10_000.0 - 100.02 * 0.0005)
    assert agent.equity == pytest.approx(agent.balance + 0.98)
    assert agent.status is AgentStatus.HOLDING

    events = store.list_events()
    assert events[0].kind is EventKind.TRADE_OPEN
    assert "开多 BTCUSDT" in events[0].message

    points = store.list_equity("agent_01")
    assert len(points) == 2
    assert points[-1].ts == _TICK1
    assert points[-1].equity == pytest.approx(agent.equity)
    benchmark = store.list_benchmark()
    assert benchmark[-1].ts == _TICK1
    assert benchmark[-1].equity == pytest.approx(10_000.0)
    state = store.state()
    assert state is not None
    assert state.world_time == _TICK1
    assert state.last_bar_time == _T0
    assert state.benchmark_start == pytest.approx(101.0)
    store.close()


def test_limit_order_fills_on_touch_with_maker_fee(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(
        _order(
            order_type=OrderType.LIMIT,
            price=99.5,
            quantity=1.0,
        )
    )
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.5)}
    )

    assert report.filled_orders == 1
    order = store.get_order("ord_test_1")
    assert order is not None
    assert order.status is ArenaOrderStatus.FILLED
    assert order.filled_price == pytest.approx(99.5)
    assert order.fee == pytest.approx(99.5 * 0.0002)
    assert order.slippage_cost == 0.0
    position = store.list_positions("agent_01")[0]
    assert position.entry_price == pytest.approx(99.5)
    assert position.mark_price == pytest.approx(100.5)
    assert position.unrealized_pnl == pytest.approx(1.0)
    store.close()


def test_limit_order_gap_fills_at_better_open_price(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(
        _order(
            order_type=OrderType.LIMIT,
            price=101.0,
            quantity=0.5,
        )
    )
    engine = ArenaEngine(store, config)

    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 100.5, 99.5, 100.2)})

    order = store.get_order("ord_test_1")
    assert order is not None
    assert order.status is ArenaOrderStatus.FILLED
    assert order.filled_price == pytest.approx(100.0)
    assert order.fee == pytest.approx(100.0 * 0.5 * 0.0002)
    store.close()


def test_limit_order_not_touched_stays_open(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(
        _order(order_type=OrderType.LIMIT, price=95.0, quantity=1.0)
    )
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.5)}
    )

    assert report.filled_orders == 0
    order = store.get_order("ord_test_1")
    assert order is not None
    assert order.status is ArenaOrderStatus.OPEN
    assert store.list_positions("agent_01") == []
    store.close()


def test_reduce_only_close_realizes_net_pnl_and_balance(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1.0))
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 101.0)})

    store.insert_order(
        _order(
            order_id="ord_close",
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            quantity=1.0,
            reduce_only=True,
            created_at=_TICK1,
            reason="manual",
        )
    )
    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 60, 110.0, 111.0, 109.0, 110.5)}
    )

    assert report.filled_orders == 1
    assert report.closed_trades == 1
    assert store.list_positions("agent_01") == []
    trades = store.list_trades("agent_01")
    assert len(trades) == 1
    trade = trades[0]
    entry_price = 100.02
    exit_price = 110.0 * (1.0 - 0.0002)
    entry_fee = entry_price * 0.0005
    exit_fee = exit_price * 0.0005
    gross = exit_price - entry_price
    expected_pnl = gross - exit_fee - entry_fee
    assert trade.entry_price == pytest.approx(entry_price)
    assert trade.exit_price == pytest.approx(exit_price)
    assert trade.pnl == pytest.approx(expected_pnl)
    assert trade.pnl_pct == pytest.approx(
        expected_pnl / (entry_price / 2.0) * 100.0
    )
    assert trade.exit_reason is ArenaExitReason.MANUAL
    assert trade.fee == pytest.approx(entry_fee + exit_fee)
    expected_balance = 10_000.0 - entry_fee + gross - exit_fee
    assert _agent_balance(store) == pytest.approx(expected_balance)
    agent = store.get_agent("agent_01")
    assert agent is not None
    assert agent.equity == pytest.approx(expected_balance)
    assert agent.status is AgentStatus.TRADING

    events = store.list_events()
    assert any(event.kind is EventKind.TRADE_CLOSE for event in events)
    store.close()


def test_stop_loss_priority_and_gap_fill_before_take_profit(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1.0, stop_loss=95.0, take_profit=110.0))
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)})

    engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 60, 90.0, 111.0, 89.0, 100.0)}
    )

    assert store.list_positions("agent_01") == []
    trade = store.list_trades("agent_01")[0]
    assert trade.exit_reason is ArenaExitReason.STOP
    assert trade.exit_price == pytest.approx(90.0)
    assert trade.exit_price != pytest.approx(110.0)
    store.close()


def test_take_profit_fills_with_maker_fee_when_no_adverse(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1.0, stop_loss=95.0, take_profit=110.0))
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)})

    engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 60, 100.0, 111.0, 99.0, 105.0)}
    )

    trade = store.list_trades("agent_01")[0]
    assert trade.exit_reason is ArenaExitReason.TARGET
    assert trade.exit_price == pytest.approx(110.0)
    assert trade.fee == pytest.approx(
        100.02 * 0.0005 + 110.0 * 0.0002
    )
    store.close()


def test_liquidation_triggers_at_liquidation_price(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1.0, leverage=5.0))
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)})
    entry = 100.0 * (1.0 + 0.0002)
    liq = entry * (1.0 - (1.0 - 0.005) / 5.0)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 60, 100.0, 100.0, 79.0, 80.0)}
    )

    assert report.liquidations == 1
    assert report.closed_trades == 1
    assert store.list_positions("agent_01") == []
    trade = store.list_trades("agent_01")[0]
    assert trade.exit_reason is ArenaExitReason.LIQUIDATION
    assert trade.exit_price == pytest.approx(liq)
    exit_fee = liq * 0.0005
    expected_balance = 10_000.0 - entry * 0.0005 + (liq - entry) - exit_fee
    assert _agent_balance(store) == pytest.approx(expected_balance)
    assert any(
        event.kind is EventKind.LIQUIDATION for event in store.list_events()
    )
    store.close()


def test_insufficient_margin_order_is_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1_000.0, leverage=5.0))
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)}
    )

    assert report.rejected_orders == 1
    assert report.filled_orders == 0
    order = store.get_order("ord_test_1")
    assert order is not None
    assert order.status is ArenaOrderStatus.REJECTED
    assert "保证金" in order.reason
    assert store.list_positions("agent_01") == []
    assert _agent_balance(store) == pytest.approx(10_000.0)
    store.close()


def test_working_or_bankrupt_agent_order_is_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    agent = store.get_agent("agent_01")
    assert agent is not None
    store.update_agent(replace(agent, status=AgentStatus.WORKING))
    store.insert_order(_order(quantity=1.0))
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)}
    )

    assert report.rejected_orders == 1
    order = store.get_order("ord_test_1")
    assert order is not None
    assert order.status is ArenaOrderStatus.REJECTED
    assert "打工" in order.reason or "破产" in order.reason
    assert store.list_positions("agent_01") == []
    store.close()


def test_funding_applied_at_8h_boundary(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0 - 120)
    store.insert_order(_order(order_id="ord_long", quantity=1.0))
    store.insert_order(
        _order(
            order_id="ord_short",
            agent_id="agent_02",
            side=OrderSide.SELL,
            position_side=PositionSide.SHORT,
            quantity=1.0,
            created_at=_T0 - 120,
        )
    )
    engine = ArenaEngine(store, config)
    engine.process_tick(
        {"BTCUSDT": _bar(_T0 - 120, 100.0, 101.0, 99.0, 100.0)}
    )
    long_balance_before = _agent_balance(store, "agent_01")
    short_balance_before = _agent_balance(store, "agent_02")

    engine.process_tick(
        {
            "BTCUSDT": _bar(_T0 - 60, 100.0, 101.0, 99.0, 100.0)
        },
        funding_rates={"BTCUSDT": 0.001},
    )

    assert _agent_balance(store, "agent_01") == pytest.approx(
        long_balance_before - 0.1
    )
    assert _agent_balance(store, "agent_02") == pytest.approx(
        short_balance_before + 0.1
    )
    store.close()


def test_non_boundary_tick_does_not_apply_funding(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_order(_order(quantity=1.0))
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)})
    balance_before = _agent_balance(store)

    engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 60, 100.0, 101.0, 99.0, 100.0)},
        funding_rates={"BTCUSDT": 0.001},
    )

    assert _agent_balance(store) == pytest.approx(balance_before)
    store.close()


def test_bankrupt_agent_starts_work_and_earns_wage(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    agent = store.get_agent("agent_01")
    assert agent is not None
    store.update_agent(replace(agent, balance=0.0, equity=0.0))
    engine = ArenaEngine(store, config)

    report1 = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)}
    )
    assert report1.bankruptcies == 1
    bankrupt = store.get_agent("agent_01")
    assert bankrupt is not None
    assert bankrupt.status is AgentStatus.BANKRUPT

    store.insert_work_request(
        WorkRequest(
            id="work_1",
            agent_id="agent_01",
            job=WorkJob.DELIVERY,
            duration_seconds=3_600,
            requested_at=_TICK1,
            status=WorkRequestStatus.PENDING,
        )
    )
    report2 = engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 60, 100.0, 101.0, 99.0, 100.0)}
    )
    assert report2.work_started == 1
    working = store.get_agent("agent_01")
    assert working is not None
    assert working.status is AgentStatus.WORKING
    work = store.get_work("agent_01")
    assert work is not None
    assert work.job is WorkJob.DELIVERY
    assert work.started_at == _T0 + 120
    assert work.ends_at == _T0 + 3_720
    assert work.last_paid_at == _T0 + 120
    assert store.list_pending_work_requests() == []

    engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 1_860, 100.0, 101.0, 99.0, 100.0)}
    )
    assert _agent_balance(store) == pytest.approx(100.0)
    work_mid = store.get_work("agent_01")
    assert work_mid is not None
    assert work_mid.last_paid_at == _T0 + 1_920

    report4 = engine.process_tick(
        {"BTCUSDT": _bar(_T0 + 3_660, 100.0, 101.0, 99.0, 100.0)}
    )
    assert report4.work_ended == 1
    recovered = store.get_agent("agent_01")
    assert recovered is not None
    assert recovered.status is AgentStatus.TRADING
    assert recovered.balance == pytest.approx(200.0)
    assert recovered.equity == pytest.approx(200.0)
    assert store.get_work("agent_01") is None
    assert any(
        event.kind is EventKind.WORK_END for event in store.list_events()
    )
    store.close()


def test_work_request_rejected_when_not_bankrupt(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    store.insert_work_request(
        WorkRequest(
            id="work_bad",
            agent_id="agent_02",
            job=WorkJob.CODING,
            duration_seconds=600,
            requested_at=_T0,
            status=WorkRequestStatus.PENDING,
        )
    )
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)}
    )

    assert report.work_started == 0
    assert store.list_pending_work_requests() == []
    assert store.get_work("agent_02") is None
    agent = store.get_agent("agent_02")
    assert agent is not None
    assert agent.status is AgentStatus.TRADING
    store.close()


def test_bankruptcy_closes_positions_and_cancels_orders(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    agent = store.get_agent("agent_01")
    assert agent is not None
    store.update_agent(replace(agent, balance=0.0, equity=0.0))
    store.upsert_position(
        Position(
            id="pos_agent_01_BTCUSDT",
            agent_id="agent_01",
            symbol="BTCUSDT",
            side=PositionSide.LONG,
            leverage=5.0,
            quantity=5.0,
            entry_price=100.0,
            mark_price=100.0,
            liquidation_price=80.1,
            unrealized_pnl=0.0,
            opened_at=_T0 - 60,
            entry_fee=0.25,
        )
    )
    store.insert_order(
        _order(
            order_id="ord_pending",
            order_type=OrderType.LIMIT,
            price=90.0,
            quantity=1.0,
        )
    )
    engine = ArenaEngine(store, config)

    report = engine.process_tick(
        {"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)}
    )

    assert report.bankruptcies == 1
    bankrupt = store.get_agent("agent_01")
    assert bankrupt is not None
    assert bankrupt.status is AgentStatus.BANKRUPT
    assert bankrupt.balance == 0.0
    assert bankrupt.equity == 0.0
    assert store.list_positions("agent_01") == []
    pending = store.get_order("ord_pending")
    assert pending is not None
    assert pending.status is ArenaOrderStatus.CANCELED
    assert "破产" in pending.reason
    store.close()


def test_period_stats_rank_and_curves_update(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(
        store,
        config,
        now=_T0,
        history={
            "BTCUSDT": (_bar(_T0 - 60, 100.0, 100.0, 100.0, 100.0),)
        },
    )
    store.insert_order(_order(order_id="ord_long", quantity=1.0))
    store.insert_order(
        _order(
            order_id="ord_short",
            agent_id="agent_02",
            side=OrderSide.SELL,
            position_side=PositionSide.SHORT,
            quantity=1.0,
        )
    )
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.5)})
    engine.process_tick({"BTCUSDT": _bar(_T0 + 60, 100.5, 100.5, 97.0, 98.0)})

    stats = {
        stat.agent_id: stat for stat in store.list_period_stats(LeaderboardPeriod.SEASON)
    }
    long_stat = stats["agent_01"]
    short_stat = stats["agent_02"]
    assert short_stat.pnl_pct > long_stat.pnl_pct
    assert short_stat.previous_rank == 10
    assert long_stat.previous_rank == 1

    long_agent = store.get_agent("agent_01")
    short_agent = store.get_agent("agent_02")
    assert long_agent is not None and short_agent is not None
    assert long_stat.pnl == pytest.approx(long_agent.equity - 10_000.0)
    assert short_stat.pnl == pytest.approx(short_agent.equity - 10_000.0)
    assert long_stat.pnl_pct == pytest.approx((long_agent.equity - 10_000.0) / 100.0)
    assert long_stat.max_drawdown_pct > 0.0

    benchmark = store.list_benchmark()
    assert len(benchmark) == 3
    assert benchmark[-1].equity == pytest.approx(9_800.0)
    points = store.list_equity("agent_01")
    assert len(points) == 3
    assert points[-1].equity == pytest.approx(long_agent.equity)
    store.close()


def test_duplicate_and_invalid_ticks_are_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    config = _config()
    initialize_live(store, config, now=_T0)
    engine = ArenaEngine(store, config)
    engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)})

    with pytest.raises(ArenaEngineError):
        engine.process_tick({"BTCUSDT": _bar(_T0, 100.0, 101.0, 99.0, 100.0)})
    with pytest.raises(ArenaEngineError):
        engine.process_tick({"ETHUSDT": _bar(_T0 + 60, 100.0, 101.0, 99.0, 100.0)})
    with pytest.raises(ArenaEngineError):
        engine.process_tick({"BTCUSDT": _bar(_T0 + 60, 100.0, 90.0, 110.0, 100.0)})
    store.close()
