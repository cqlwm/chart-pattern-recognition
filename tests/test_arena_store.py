"""竞技场游戏库：独立 SQLite 存储的写入、读取与隔离。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from chart_pattern_recognition.arena.demo import build_demo_dataset
from chart_pattern_recognition.arena.enums import (
    AgentStatus,
    ArenaExitReason,
    ArenaOrderStatus,
    DecisionAction,
    EventKind,
    LeaderboardPeriod,
    ReviewPeriod,
    WorkJob,
)
from chart_pattern_recognition.arena.models import (
    Agent,
    ArenaDataset,
    Decision,
    EquityPoint,
    Event,
    Order,
    PeriodStat,
    Position,
    Review,
    Season,
    Trade,
    WorkState,
)
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.trading.enums import OrderSide, OrderType, PositionSide

_NOW = 1_800_000_000


def _tiny_dataset() -> ArenaDataset:
    return ArenaDataset(
        season=Season(
            id="season_01",
            name="Season 01",
            day=3,
            started_at=_NOW - 2 * 86_400,
            tick_seconds=60,
        ),
        agents=(
            Agent(
                id="a1",
                name="Alpha",
                initials="A",
                color="#38bdf8",
                model="model-a",
                persona="趋势",
                tagline="tag-a",
                status=AgentStatus.HOLDING,
                initial_balance=10_000.0,
                balance=9_800.0,
                equity=10_200.0,
                streak=2,
                created_at=_NOW - 86_400,
            ),
            Agent(
                id="a2",
                name="Beta",
                initials="B",
                color="#f472b6",
                model="model-b",
                persona="反转",
                tagline="tag-b",
                status=AgentStatus.TRADING,
                initial_balance=10_000.0,
                balance=9_000.0,
                equity=9_000.0,
                streak=-1,
                created_at=_NOW - 86_400,
            ),
        ),
        period_stats=(
            PeriodStat(
                agent_id="a1",
                period=LeaderboardPeriod.SEASON,
                pnl=200.0,
                pnl_pct=2.0,
                max_drawdown_pct=1.5,
                win_rate=0.6,
                profit_factor=1.8,
                trades_count=4,
                previous_rank=2,
            ),
            PeriodStat(
                agent_id="a2",
                period=LeaderboardPeriod.SEASON,
                pnl=-1000.0,
                pnl_pct=-10.0,
                max_drawdown_pct=12.0,
                win_rate=0.4,
                profit_factor=0.7,
                trades_count=5,
                previous_rank=1,
            ),
        ),
        equity={"a1": (EquityPoint(ts=_NOW - 60, equity=10_000.0), EquityPoint(ts=_NOW, equity=10_200.0))},
        benchmark=(EquityPoint(ts=_NOW - 60, equity=10_000.0), EquityPoint(ts=_NOW, equity=10_100.0)),
        positions=(
            Position(
                id="pos_1",
                agent_id="a1",
                symbol="BTCUSDT",
                side=PositionSide.LONG,
                leverage=5.0,
                quantity=0.01,
                entry_price=90_000.0,
                mark_price=94_000.0,
                liquidation_price=72_000.0,
                unrealized_pnl=40.0,
                opened_at=_NOW - 3_600,
            ),
        ),
        orders=(
            Order(
                id="ord_1",
                agent_id="a1",
                symbol="BTCUSDT",
                side=OrderSide.BUY,
                position_side=PositionSide.LONG,
                order_type=OrderType.LIMIT,
                price=92_500.0,
                quantity=0.02,
                status=ArenaOrderStatus.OPEN,
                reduce_only=False,
                created_at=_NOW - 600,
                filled_at=None,
            ),
            Order(
                id="ord_2",
                agent_id="a2",
                symbol="ETHUSDT",
                side=OrderSide.SELL,
                position_side=PositionSide.LONG,
                order_type=OrderType.MARKET,
                price=3_200.0,
                quantity=0.5,
                status=ArenaOrderStatus.FILLED,
                reduce_only=True,
                created_at=_NOW - 300,
                filled_at=_NOW - 300,
            ),
        ),
        trades=(
            Trade(
                id="trade_1",
                agent_id="a1",
                symbol="BTCUSDT",
                side=PositionSide.LONG,
                leverage=5.0,
                quantity=0.01,
                entry_price=88_000.0,
                exit_price=90_000.0,
                pnl=20.0,
                pnl_pct=11.36,
                opened_at=_NOW - 7_200,
                closed_at=_NOW - 3_600,
                exit_reason=ArenaExitReason.TARGET,
            ),
        ),
        decisions=(
            Decision(
                id="dec_1",
                agent_id="a1",
                ts=_NOW - 120,
                action=DecisionAction.OPEN_LONG,
                symbol="BTCUSDT",
                summary="开多 BTCUSDT",
                reason="突破前高",
                snapshot_hash="abc123",
                tool_calls=("get_snapshot", "place_order"),
                no_trade_reason=None,
            ),
            Decision(
                id="dec_2",
                agent_id="a2",
                ts=_NOW - 60,
                action=DecisionAction.NO_TRADE,
                symbol=None,
                summary="观望",
                reason="波动率不足",
                snapshot_hash="def456",
                tool_calls=("get_snapshot",),
                no_trade_reason="等待收盘确认",
            ),
        ),
        reviews=(
            Review(
                id="rev_1",
                agent_id="a1",
                ts=_NOW - 900,
                period=ReviewPeriod.DAY,
                title="复盘：持有趋势单",
                content="趋势未破，继续持有。",
                tags=("趋势", "持仓"),
                result_pct=2.0,
            ),
        ),
        work_states=(
            WorkState(
                agent_id="a2",
                job=WorkJob.DELIVERY,
                started_at=_NOW - 3_600,
                ends_at=_NOW + 10_800,
                wage_per_hour=200.0,
            ),
        ),
        events=(
            Event(
                ts=_NOW - 100,
                kind=EventKind.WORK_START,
                agent_id="a2",
                symbol=None,
                message="Beta 开始送外卖",
            ),
            Event(
                ts=_NOW - 10,
                kind=EventKind.TRADE_OPEN,
                agent_id="a1",
                symbol="BTCUSDT",
                message="Alpha 开多 BTCUSDT",
            ),
        ),
    )


@pytest.fixture()
def store(tmp_path: Path) -> Iterator[ArenaStore]:
    opened = ArenaStore(tmp_path / "arena.db")
    try:
        yield opened
    finally:
        opened.close()


def test_empty_store_returns_empty_reads(store: ArenaStore) -> None:
    assert store.is_empty() is True
    assert store.season() is None
    assert store.list_agents() == []
    assert store.list_events() == []
    assert store.get_agent("missing") is None


def test_replace_dataset_persists_every_table(store: ArenaStore) -> None:
    dataset = _tiny_dataset()
    store.replace_dataset(dataset)

    assert store.is_empty() is False
    assert store.season() == dataset.season
    assert store.list_agents() == list(dataset.agents)
    assert store.get_agent("a1") == dataset.agents[0]
    assert store.get_agent("a2") == dataset.agents[1]
    assert store.list_period_stats(LeaderboardPeriod.SEASON) == list(dataset.period_stats)
    assert store.list_equity("a1") == list(dataset.equity["a1"])
    assert store.list_benchmark() == list(dataset.benchmark)
    assert store.list_positions("a1") == list(dataset.positions)
    assert store.list_orders("a1") == [dataset.orders[0]]
    assert store.list_trades("a1") == list(dataset.trades)
    assert store.list_decisions("a1") == [dataset.decisions[0]]
    assert store.list_decisions("a2") == [dataset.decisions[1]]
    assert store.list_reviews("a1") == list(dataset.reviews)
    assert store.get_work("a2") == dataset.work_states[0]
    assert store.get_work("a1") is None


def test_events_are_enriched_sorted_and_limited(store: ArenaStore) -> None:
    store.replace_dataset(_tiny_dataset())

    events = store.list_events()
    assert [event.message for event in events] == [
        "Alpha 开多 BTCUSDT",
        "Beta 开始送外卖",
    ]
    assert events[0].agent_name == "Alpha"
    assert events[0].agent_color == "#38bdf8"
    assert events[0].id > events[1].id
    assert events[1].agent_name == "Beta"
    assert events[1].agent_color == "#f472b6"

    limited = store.list_events(limit=1)
    assert [event.message for event in limited] == ["Alpha 开多 BTCUSDT"]

    filtered = store.list_events(agent_id="a2")
    assert [event.message for event in filtered] == ["Beta 开始送外卖"]


def test_reads_are_scoped_by_agent(store: ArenaStore) -> None:
    store.replace_dataset(_tiny_dataset())

    assert store.list_positions("a2") == []
    assert store.list_orders("a2") == [_tiny_dataset().orders[1]]
    assert store.list_trades("a2") == []
    assert store.list_reviews("a2") == []
    assert store.list_equity("a2") == []
    assert store.list_decisions("a1") == [_tiny_dataset().decisions[0]]
    assert store.list_events(agent_id="a1")[0].agent_id == "a1"


def test_replace_dataset_clears_previous_rows(store: ArenaStore) -> None:
    store.replace_dataset(build_demo_dataset(_NOW))
    demo_agents = store.list_agents()
    assert len(demo_agents) >= 8

    tiny = _tiny_dataset()
    store.replace_dataset(tiny)

    assert store.list_agents() == list(tiny.agents)
    assert store.season() == tiny.season
    assert len(store.list_events()) == len(tiny.events)
    assert store.list_positions("agent_01") == []
    assert store.list_work_states() == list(tiny.work_states)


def test_period_stats_filter_by_period(store: ArenaStore) -> None:
    dataset = build_demo_dataset(_NOW)
    store.replace_dataset(dataset)

    for period in LeaderboardPeriod:
        stats = store.list_period_stats(period)
        assert len(stats) == len(dataset.agents)
        assert all(stat.period is period for stat in stats)


def test_work_state_reads_all_workers(store: ArenaStore) -> None:
    dataset = build_demo_dataset(_NOW)
    store.replace_dataset(dataset)

    workers = store.list_work_states()
    assert len(workers) == len(dataset.work_states)
    assert all(store.get_work(worker.agent_id) == worker for worker in workers)
