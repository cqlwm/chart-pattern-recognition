"""竞技场演示数据：确定性、完整性与口径一致性。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.arena.demo import build_demo_dataset
from chart_pattern_recognition.arena.enums import (
    AgentStatus,
    EventKind,
    LeaderboardPeriod,
)

_NOW = 1_800_000_000


def test_demo_dataset_is_deterministic() -> None:
    first = build_demo_dataset(_NOW)
    second = build_demo_dataset(_NOW)

    assert first == second


def test_demo_dataset_covers_all_statuses_and_periods() -> None:
    dataset = build_demo_dataset(_NOW)
    statuses = {agent.status for agent in dataset.agents}

    assert len(dataset.agents) >= 8
    assert statuses == {
        AgentStatus.TRADING,
        AgentStatus.HOLDING,
        AgentStatus.REVIEWING,
        AgentStatus.WORKING,
        AgentStatus.BANKRUPT,
    }
    for period in LeaderboardPeriod:
        assert sum(1 for stat in dataset.period_stats if stat.period is period) == len(
            dataset.agents
        )


def test_demo_work_states_match_working_agents() -> None:
    dataset = build_demo_dataset(_NOW)
    working_ids = {
        agent.id for agent in dataset.agents if agent.status is AgentStatus.WORKING
    }
    bankrupt_ids = {
        agent.id for agent in dataset.agents if agent.status is AgentStatus.BANKRUPT
    }
    work_ids = {work.agent_id for work in dataset.work_states}

    assert working_ids == work_ids
    assert bankrupt_ids.isdisjoint(work_ids)
    for work in dataset.work_states:
        assert work.ends_at > _NOW > work.started_at
        assert work.wage_per_hour > 0.0


def test_demo_equity_curves_align_and_end_at_agent_equity() -> None:
    dataset = build_demo_dataset(_NOW)
    timestamps = {tuple(point.ts for point in points) for points in dataset.equity.values()}

    assert len(timestamps) == 1
    for agent in dataset.agents:
        points = dataset.equity[agent.id]
        assert len(points) >= 10
        assert points[-1].equity == pytest.approx(agent.equity)
        assert all(point.equity >= 0.0 for point in points)
    assert dataset.benchmark
    assert dataset.benchmark[-1].equity > dataset.benchmark[0].equity


def test_demo_balance_plus_unrealized_equals_equity() -> None:
    dataset = build_demo_dataset(_NOW)
    for agent in dataset.agents:
        unrealized = sum(
            position.unrealized_pnl
            for position in dataset.positions
            if position.agent_id == agent.id
        )
        assert agent.balance + unrealized == pytest.approx(agent.equity)


def test_demo_has_trades_decisions_reviews_and_events() -> None:
    dataset = build_demo_dataset(_NOW)
    kinds = {event.kind for event in dataset.events}

    assert dataset.trades
    assert dataset.decisions
    assert dataset.reviews
    assert {
        EventKind.TRADE_OPEN,
        EventKind.TRADE_CLOSE,
        EventKind.LIQUIDATION,
        EventKind.WORK_START,
        EventKind.WORK_END,
        EventKind.REVIEW,
    }.issubset(kinds)
    assert any(order.status.value == "open" for order in dataset.orders)
