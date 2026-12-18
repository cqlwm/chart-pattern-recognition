"""竞技场服务：排名、首页聚合、选手详情、打工进度与边界。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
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
from chart_pattern_recognition.arena.errors import ArenaNotFound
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
from chart_pattern_recognition.arena.service import ArenaService
from chart_pattern_recognition.arena.store import ArenaStore
from chart_pattern_recognition.trading.enums import OrderSide, OrderType, PositionSide

_NOW = 1_800_000_000


def _agent(
    agent_id: str,
    *,
    name: str,
    status: AgentStatus,
    equity: float,
    balance: float | None = None,
    streak: int = 0,
) -> Agent:
    return Agent(
        id=agent_id,
        name=name,
        initials=name[0],
        color="#38bdf8",
        model=f"model-{agent_id}",
        persona="趋势",
        tagline=f"tag-{agent_id}",
        status=status,
        initial_balance=10_000.0,
        balance=equity if balance is None else balance,
        equity=equity,
        streak=streak,
        created_at=_NOW - 86_400,
    )


def _stat(
    agent_id: str,
    period: LeaderboardPeriod,
    *,
    pnl: float,
    pnl_pct: float,
    previous_rank: int,
    max_drawdown_pct: float = 5.0,
    win_rate: float = 0.5,
    profit_factor: float = 1.0,
    trades_count: int = 5,
) -> PeriodStat:
    return PeriodStat(
        agent_id=agent_id,
        period=period,
        pnl=pnl,
        pnl_pct=pnl_pct,
        max_drawdown_pct=max_drawdown_pct,
        win_rate=win_rate,
        profit_factor=profit_factor,
        trades_count=trades_count,
        previous_rank=previous_rank,
    )


def _dataset() -> ArenaDataset:
    return ArenaDataset(
        season=Season(
            id="season_01",
            name="Season 01",
            day=12,
            started_at=_NOW - 11 * 86_400,
            tick_seconds=60,
        ),
        agents=(
            _agent("a1", name="Alpha", status=AgentStatus.HOLDING, equity=11_800.0, balance=11_400.0, streak=3),
            _agent("a2", name="Beta", status=AgentStatus.WORKING, equity=120.0, streak=-2),
            _agent("a3", name="Gamma", status=AgentStatus.TRADING, equity=9_500.0),
            _agent("a4", name="Delta", status=AgentStatus.BANKRUPT, equity=0.0),
        ),
        period_stats=(
            _stat("a1", LeaderboardPeriod.SEASON, pnl=1_800.0, pnl_pct=18.0, previous_rank=2, max_drawdown_pct=6.0, win_rate=0.6, profit_factor=2.0, trades_count=10),
            _stat("a2", LeaderboardPeriod.SEASON, pnl=-9_880.0, pnl_pct=-98.8, previous_rank=3, max_drawdown_pct=99.0, win_rate=0.2, profit_factor=0.2, trades_count=3),
            _stat("a3", LeaderboardPeriod.SEASON, pnl=-500.0, pnl_pct=-5.0, previous_rank=1, max_drawdown_pct=4.0, win_rate=0.5, profit_factor=1.2, trades_count=5),
            _stat("a4", LeaderboardPeriod.SEASON, pnl=-10_000.0, pnl_pct=-100.0, previous_rank=4, max_drawdown_pct=100.0, win_rate=0.0, profit_factor=0.0, trades_count=1),
            _stat("a1", LeaderboardPeriod.DAY, pnl=300.0, pnl_pct=3.0, previous_rank=3, max_drawdown_pct=2.0, win_rate=0.55, profit_factor=1.5, trades_count=3),
            _stat("a2", LeaderboardPeriod.DAY, pnl=-9_880.0, pnl_pct=-98.8, previous_rank=2, max_drawdown_pct=99.0, win_rate=0.2, profit_factor=0.2, trades_count=2),
            _stat("a3", LeaderboardPeriod.DAY, pnl=500.0, pnl_pct=5.0, previous_rank=1, max_drawdown_pct=1.0, win_rate=0.6, profit_factor=2.2, trades_count=4),
            _stat("a4", LeaderboardPeriod.DAY, pnl=-10_000.0, pnl_pct=-100.0, previous_rank=4, max_drawdown_pct=100.0, win_rate=0.0, profit_factor=0.0, trades_count=1),
            _stat("a1", LeaderboardPeriod.WEEK, pnl=900.0, pnl_pct=9.0, previous_rank=1, max_drawdown_pct=4.0, win_rate=0.58, profit_factor=1.8, trades_count=6),
            _stat("a2", LeaderboardPeriod.WEEK, pnl=-9_880.0, pnl_pct=-98.8, previous_rank=2, max_drawdown_pct=99.0, win_rate=0.2, profit_factor=0.2, trades_count=3),
            _stat("a3", LeaderboardPeriod.WEEK, pnl=200.0, pnl_pct=2.0, previous_rank=3, max_drawdown_pct=2.0, win_rate=0.52, profit_factor=1.3, trades_count=5),
            _stat("a4", LeaderboardPeriod.WEEK, pnl=-10_000.0, pnl_pct=-100.0, previous_rank=4, max_drawdown_pct=100.0, win_rate=0.0, profit_factor=0.0, trades_count=1),
        ),
        equity={
            "a1": (EquityPoint(ts=_NOW - 3_600, equity=11_000.0), EquityPoint(ts=_NOW, equity=11_800.0)),
            "a2": (EquityPoint(ts=_NOW - 3_600, equity=10_000.0), EquityPoint(ts=_NOW, equity=120.0)),
            "a3": (EquityPoint(ts=_NOW - 3_600, equity=9_600.0), EquityPoint(ts=_NOW, equity=9_500.0)),
            "a4": (EquityPoint(ts=_NOW - 3_600, equity=100.0), EquityPoint(ts=_NOW, equity=0.0)),
        },
        benchmark=(EquityPoint(ts=_NOW - 3_600, equity=10_000.0), EquityPoint(ts=_NOW, equity=10_420.0)),
        positions=(
            Position(
                id="pos_1",
                agent_id="a1",
                symbol="BTCUSDT",
                side=PositionSide.LONG,
                leverage=5.0,
                quantity=0.1,
                entry_price=90_000.0,
                mark_price=94_000.0,
                liquidation_price=72_000.0,
                unrealized_pnl=400.0,
                opened_at=_NOW - 7_200,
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
                agent_id="a1",
                symbol="ETHUSDT",
                side=OrderSide.SELL,
                position_side=PositionSide.LONG,
                order_type=OrderType.LIMIT,
                price=3_500.0,
                quantity=0.5,
                status=ArenaOrderStatus.FILLED,
                reduce_only=True,
                created_at=_NOW - 3_600,
                filled_at=_NOW - 3_000,
            ),
        ),
        trades=(
            Trade(
                id="trade_1",
                agent_id="a1",
                symbol="BTCUSDT",
                side=PositionSide.LONG,
                leverage=5.0,
                quantity=0.1,
                entry_price=88_000.0,
                exit_price=90_000.0,
                pnl=200.0,
                pnl_pct=11.36,
                opened_at=_NOW - 7_200,
                closed_at=_NOW - 3_600,
                exit_reason=ArenaExitReason.TARGET,
            ),
            Trade(
                id="trade_2",
                agent_id="a2",
                symbol="ETHUSDT",
                side=PositionSide.LONG,
                leverage=10.0,
                quantity=1.0,
                entry_price=3_000.0,
                exit_price=2_700.0,
                pnl=-300.0,
                pnl_pct=-100.0,
                opened_at=_NOW - 3_600,
                closed_at=_NOW - 1_800,
                exit_reason=ArenaExitReason.LIQUIDATION,
            ),
        ),
        decisions=(
            Decision(
                id="dec_1",
                agent_id="a1",
                ts=_NOW - 300,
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
                agent_id="a3",
                ts=_NOW - 200,
                action=DecisionAction.NO_TRADE,
                symbol=None,
                summary="观望",
                reason="波动率不足",
                snapshot_hash="def456",
                tool_calls=("get_snapshot",),
                no_trade_reason="等待 4h 收盘确认",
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
                result_pct=3.0,
            ),
            Review(
                id="rev_2",
                agent_id="a1",
                ts=_NOW - 86_400,
                period=ReviewPeriod.WEEK,
                title="周度复盘：控制回撤",
                content="本周回撤可控。",
                tags=("周度", "回撤"),
                result_pct=9.0,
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
            Event(ts=_NOW - 100, kind=EventKind.WORK_START, agent_id="a2", symbol=None, message="Beta 开始送外卖"),
            Event(ts=_NOW - 50, kind=EventKind.LIQUIDATION, agent_id="a4", symbol="BTCUSDT", message="Delta 爆仓归零"),
            Event(ts=_NOW - 10, kind=EventKind.TRADE_OPEN, agent_id="a1", symbol="BTCUSDT", message="Alpha 开多 BTCUSDT"),
            Event(ts=_NOW - 20_000, kind=EventKind.WORK_END, agent_id="a2", symbol=None, message="打工结束，重返市场"),
            Event(ts=_NOW - 30, kind=EventKind.REVIEW, agent_id="a1", symbol=None, message="Alpha 发布复盘"),
        ),
    )


def _service(
    tmp_path: Path,
    dataset: ArenaDataset | None = None,
    now_fn: Callable[[], int] | None = None,
) -> ArenaService:
    store = ArenaStore(tmp_path / "arena.db")
    store.replace_dataset(_dataset() if dataset is None else dataset)
    return ArenaService(store, now_fn=now_fn or (lambda: _NOW))


def test_leaderboard_season_ranks_and_rank_change(tmp_path: Path) -> None:
    view = _service(tmp_path).leaderboard(LeaderboardPeriod.SEASON)

    assert view.period is LeaderboardPeriod.SEASON
    assert [entry.id for entry in view.entries] == ["a1", "a3", "a2", "a4"]
    assert [entry.rank for entry in view.entries] == [1, 2, 3, 4]
    assert [entry.previous_rank for entry in view.entries] == [2, 1, 3, 4]
    assert [entry.rank_change for entry in view.entries] == [1, -1, 0, 0]
    assert [entry.pnl_pct for entry in view.entries] == [18.0, -5.0, -98.8, -100.0]


def test_leaderboard_period_uses_its_own_stats(tmp_path: Path) -> None:
    service = _service(tmp_path)

    day = service.leaderboard(LeaderboardPeriod.DAY)
    assert [entry.id for entry in day.entries] == ["a3", "a1", "a2", "a4"]
    assert [entry.rank_change for entry in day.entries] == [0, 1, -1, 0]

    week = service.leaderboard(LeaderboardPeriod.WEEK)
    assert [entry.id for entry in week.entries] == ["a1", "a3", "a2", "a4"]
    assert [entry.rank_change for entry in week.entries] == [0, 1, -1, 0]


def test_leaderboard_tie_breaks_by_equity_then_id(tmp_path: Path) -> None:
    dataset = _dataset()
    tied_stats = tuple(
        replace(stat, pnl=1_800.0, pnl_pct=18.0)
        if stat.agent_id == "a3" and stat.period is LeaderboardPeriod.SEASON
        else stat
        for stat in dataset.period_stats
    )
    dataset = replace(dataset, period_stats=tied_stats)

    service = _service(tmp_path / "equity", dataset)
    assert [entry.id for entry in service.leaderboard(LeaderboardPeriod.SEASON).entries][:2] == [
        "a1",
        "a3",
    ]

    higher_equity = tuple(
        replace(agent, equity=12_000.0) if agent.id == "a3" else agent
        for agent in dataset.agents
    )
    service2 = _service(tmp_path / "id", replace(dataset, agents=higher_equity))
    assert [entry.id for entry in service2.leaderboard(LeaderboardPeriod.SEASON).entries][:2] == [
        "a3",
        "a1",
    ]

    same_equity = tuple(
        replace(agent, equity=11_800.0) if agent.id == "a3" else agent
        for agent in dataset.agents
    )
    service3 = _service(tmp_path / "tie", replace(dataset, agents=same_equity))
    assert [entry.id for entry in service3.leaderboard(LeaderboardPeriod.SEASON).entries][:2] == [
        "a1",
        "a3",
    ]


def test_overview_summary_and_ranked_cards(tmp_path: Path) -> None:
    view = _service(tmp_path).overview()

    assert view.season.name == "Season 01"
    assert view.season.day == 12
    assert view.season.tick_seconds == 60
    assert view.server_time == _NOW
    assert view.next_tick_at == _NOW + 60
    assert view.summary.total_agents == 4
    assert view.summary.trading_count == 1
    assert view.summary.holding_count == 1
    assert view.summary.reviewing_count == 0
    assert view.summary.working_count == 1
    assert view.summary.bankrupt_count == 1
    assert view.summary.total_equity == pytest.approx(21_420.0)
    assert view.summary.total_initial == pytest.approx(40_000.0)
    assert view.summary.avg_pnl_pct == pytest.approx(-46.45)
    assert [card.id for card in view.top_agents] == ["a1", "a3", "a2", "a4"]
    assert [card.id for card in view.cards] == ["a1", "a3", "a2", "a4"]


def test_overview_agent_card_fields_and_work_progress(tmp_path: Path) -> None:
    view = _service(tmp_path).overview()
    alpha = view.cards[0]
    beta = view.cards[2]

    assert alpha.rank == 1
    assert alpha.rank_change == 1
    assert alpha.pnl == pytest.approx(1_800.0)
    assert alpha.pnl_pct == pytest.approx(18.0)
    assert alpha.daily_pnl_pct == pytest.approx(3.0)
    assert alpha.max_drawdown_pct == pytest.approx(6.0)
    assert alpha.win_rate == pytest.approx(0.6)
    assert alpha.profit_factor == pytest.approx(2.0)
    assert alpha.trades_count == 10
    assert alpha.streak == 3
    assert alpha.position_summary == "BTCUSDT 多 5x"
    assert alpha.liquidation_distance_pct == pytest.approx(23.404255, rel=1e-5)
    assert alpha.work is None

    assert beta.rank == 3
    assert beta.position_summary is None
    assert beta.liquidation_distance_pct is None
    assert beta.work is not None
    assert beta.work.job is WorkJob.DELIVERY
    assert beta.work.progress_pct == pytest.approx(25.0)
    assert beta.work.earned == pytest.approx(200.0)
    assert beta.work.total_wage == pytest.approx(800.0)
    assert beta.work.remaining_seconds == 10_800


def test_overview_race_series_aligns_timestamps(tmp_path: Path) -> None:
    view = _service(tmp_path).overview()

    assert view.race.timestamps == (_NOW - 3_600, _NOW)
    assert [series.agent_id for series in view.race.series] == ["a1", "a3", "a2", "a4"]
    assert view.race.series[0].values == (11_000.0, 11_800.0)
    assert view.race.series[1].values == (9_600.0, 9_500.0)
    assert view.race.series[2].values == (10_000.0, 120.0)
    assert view.race.series[3].values == (100.0, 0.0)


def test_overview_events_and_highlights(tmp_path: Path) -> None:
    view = _service(tmp_path).overview()

    assert [event.message for event in view.events] == [
        "Alpha 开多 BTCUSDT",
        "Alpha 发布复盘",
        "Delta 爆仓归零",
        "Beta 开始送外卖",
        "打工结束，重返市场",
    ]
    assert view.events[0].agent_name == "Alpha"
    assert view.events[0].agent_color == "#38bdf8"

    highlights = {item.kind: item for item in view.highlights}
    assert [item.kind for item in view.highlights] == ["best", "worst", "drawdown", "comeback"]
    assert highlights["best"].label == "今日最赚"
    assert highlights["best"].agent_id == "a3"
    assert highlights["best"].value == "+5.00%"
    assert highlights["worst"].label == "今日最惨"
    assert highlights["worst"].agent_id == "a4"
    assert highlights["worst"].value == "-100.00%"
    assert highlights["drawdown"].label == "最大回撤"
    assert highlights["drawdown"].agent_id == "a4"
    assert highlights["drawdown"].value == "100.00%"
    assert highlights["comeback"].label == "逆袭回本"
    assert highlights["comeback"].agent_id == "a2"
    assert highlights["comeback"].value == "已复工"
    assert highlights["comeback"].detail == "打工结束，重返市场"


def test_overview_top_agents_capped_at_eight(tmp_path: Path) -> None:
    dataset = build_demo_dataset(_NOW)
    view = _service(tmp_path, dataset).overview()

    assert len(view.top_agents) == 8
    assert len(view.cards) == len(dataset.agents)
    assert view.cards[0].rank == 1


def test_agent_detail_profile_positions_orders_trades_reviews(tmp_path: Path) -> None:
    view = _service(tmp_path).agent_detail("a1")

    profile = view.profile
    assert profile.id == "a1"
    assert profile.name == "Alpha"
    assert profile.rank == 1
    assert profile.rank_change == 1
    assert profile.equity == pytest.approx(11_800.0)
    assert profile.balance == pytest.approx(11_400.0)
    assert profile.initial_balance == pytest.approx(10_000.0)
    assert profile.pnl == pytest.approx(1_800.0)
    assert profile.pnl_pct == pytest.approx(18.0)
    assert profile.daily_pnl_pct == pytest.approx(3.0)
    assert profile.weekly_pnl_pct == pytest.approx(9.0)
    assert profile.max_drawdown_pct == pytest.approx(6.0)
    assert profile.win_rate == pytest.approx(0.6)
    assert profile.profit_factor == pytest.approx(2.0)
    assert profile.trades_count == 10
    assert profile.streak == 3

    assert [(point.ts, point.equity) for point in view.equity_curve] == [
        (_NOW - 3_600, 11_000.0),
        (_NOW, 11_800.0),
    ]
    assert [(point.ts, point.equity) for point in view.benchmark_curve] == [
        (_NOW - 3_600, 10_000.0),
        (_NOW, 10_420.0),
    ]

    assert len(view.positions) == 1
    position = view.positions[0]
    assert position.symbol == "BTCUSDT"
    assert position.side is PositionSide.LONG
    assert position.leverage == pytest.approx(5.0)
    assert position.notional == pytest.approx(9_000.0)
    assert position.margin == pytest.approx(1_800.0)
    assert position.unrealized_pnl == pytest.approx(400.0)
    assert position.unrealized_pct == pytest.approx(22.222222, rel=1e-5)
    assert position.liquidation_distance_pct == pytest.approx(23.404255, rel=1e-5)

    assert [order.id for order in view.orders] == ["ord_1", "ord_2"]
    assert view.orders[0].status is ArenaOrderStatus.OPEN
    assert view.orders[0].notional == pytest.approx(1_850.0)
    assert view.orders[1].notional == pytest.approx(1_750.0)
    assert view.orders[1].status is ArenaOrderStatus.FILLED

    assert [trade.id for trade in view.trades] == ["trade_1"]
    assert view.trades[0].pnl == pytest.approx(200.0)
    assert view.trades[0].exit_reason is ArenaExitReason.TARGET

    assert [decision.id for decision in view.decisions] == ["dec_1"]
    assert view.decisions[0].tool_calls == ("get_snapshot", "place_order")

    assert [review.id for review in view.reviews] == ["rev_1", "rev_2"]
    assert view.reviews[0].period is ReviewPeriod.DAY
    assert view.reviews[0].tags == ("趋势", "持仓")
    assert view.work is None
    assert [event.message for event in view.events] == [
        "Alpha 开多 BTCUSDT",
        "Alpha 发布复盘",
    ]


def test_agent_detail_no_trade_decision_and_empty_records(tmp_path: Path) -> None:
    service = _service(tmp_path)

    gamma = service.agent_detail("a3")
    assert gamma.profile.rank == 2
    assert gamma.positions == ()
    assert gamma.orders == ()
    assert gamma.trades == ()
    assert gamma.reviews == ()
    assert len(gamma.decisions) == 1
    assert gamma.decisions[0].action is DecisionAction.NO_TRADE
    assert gamma.decisions[0].no_trade_reason == "等待 4h 收盘确认"
    assert gamma.work is None

    delta = service.agent_detail("a4")
    assert delta.profile.status is AgentStatus.BANKRUPT
    assert delta.positions == ()
    assert delta.orders == ()
    assert delta.trades == ()
    assert delta.decisions == ()
    assert delta.reviews == ()
    assert delta.work is None


def test_agent_detail_work_progress_clamps_before_and_after_shift(tmp_path: Path) -> None:
    before = _service(tmp_path / "before", now_fn=lambda: _NOW - 7_200).agent_detail("a2")
    assert before.work is not None
    assert before.work.progress_pct == 0.0
    assert before.work.earned == 0.0
    assert before.work.remaining_seconds == 18_000

    after = _service(tmp_path / "after", now_fn=lambda: _NOW + 20_000).agent_detail("a2")
    assert after.work is not None
    assert after.work.progress_pct == 100.0
    assert after.work.earned == pytest.approx(800.0)
    assert after.work.total_wage == pytest.approx(800.0)
    assert after.work.remaining_seconds == 0


def test_agent_detail_missing_agent_raises(tmp_path: Path) -> None:
    service = _service(tmp_path)

    with pytest.raises(ArenaNotFound) as exc_info:
        service.agent_detail("missing")

    assert "选手不存在" in exc_info.value.message
    assert "missing" in exc_info.value.message


def test_next_tick_alignment(tmp_path: Path) -> None:
    assert _service(tmp_path / "a", now_fn=lambda: _NOW).overview().next_tick_at == _NOW + 60
    assert (
        _service(tmp_path / "b", now_fn=lambda: _NOW + 59).overview().next_tick_at
        == _NOW + 60
    )
    assert (
        _service(tmp_path / "c", now_fn=lambda: _NOW + 60).overview().next_tick_at
        == _NOW + 120
    )


def test_agent_card_without_positions_or_work_is_null_safe(tmp_path: Path) -> None:
    view = _service(tmp_path).overview()
    gamma = next(card for card in view.cards if card.id == "a3")

    assert gamma.position_summary is None
    assert gamma.liquidation_distance_pct is None
    assert gamma.work is None
    assert gamma.status is AgentStatus.TRADING
