"""MTF 执行层报告：mode × reward 汇总、广度与分年。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from chart_pattern_recognition.analysis.barriers import BarrierKind
from chart_pattern_recognition.analysis.mtf_spring import (
    HtfContext,
    MtfEntry,
    MtfTrade,
    SweepEvent,
)
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.evaluation.mtf_spring_report import (
    summarize_trades,
)


def _pivot(
    index: int,
    price: float,
    kind: PivotKind,
    confirm: int,
) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm,
    )


def _entry(trigger: str = "choch", *, entry_time: int = 0) -> MtfEntry:
    context = HtfContext(
        symbol="ETHUSDT",
        p0_high=_pivot(10, 200.0, PivotKind.HIGH, 15),
        p1_low=_pivot(20, 100.0, PivotKind.LOW, 25),
        p2_high=_pivot(30, 150.0, PivotKind.HIGH, 35),
        arm_index=35,
        arm_time=35 * 3600,
    )
    sweep = SweepEvent(
        context=context,
        sweep_index=36,
        sweep_time=36 * 3600,
        sweep_close=99.0,
        ready_time=37 * 3600,
    )
    return MtfEntry(
        sweep=sweep,
        trigger=trigger,
        entry_index=40,
        entry_time=entry_time,
        entry_price=100.0,
        stop_price=90.0,
        risk=10.0,
        risk_atr=1.0,
        level=110.0,
        ltf_low=90.0,
    )


def _trade(
    *,
    trigger: str = "choch",
    reward_r: float = 2.0,
    outcome: BarrierKind,
    r_net: float | None,
    entry_time: int = 0,
    cost_r: float = 0.1,
) -> MtfTrade:
    return MtfTrade(
        symbol="ETHUSDT",
        context_arm_time=35 * 3600,
        sweep_time=36 * 3600,
        entry=_entry(trigger, entry_time=entry_time),
        reward_r=reward_r,
        outcome=outcome,
        exit_index=41,
        exit_time=entry_time + 300,
        exit_price=100.0,
        r_gross=None if r_net is None else r_net + cost_r,
        r_net=r_net,
        cost_r=cost_r,
        bars_held=1,
    )


def _ts(year: int) -> int:
    return int(datetime(year, 6, 1, tzinfo=UTC).timestamp())


def test_summarize_filters_mode_and_reward() -> None:
    trades = (
        _trade(outcome=BarrierKind.TARGET, r_net=1.5, entry_time=_ts(2025)),
        _trade(outcome=BarrierKind.STOP, r_net=-1.2, entry_time=_ts(2026)),
        _trade(
            trigger="hl",
            outcome=BarrierKind.TARGET,
            r_net=1.5,
            entry_time=_ts(2025),
        ),
        _trade(
            reward_r=1.0,
            outcome=BarrierKind.TARGET,
            r_net=0.9,
            entry_time=_ts(2025),
        ),
    )

    summary = summarize_trades(
        trades,
        mode="choch",
        reward_r=2.0,
        breadth_min_n=1,
    )

    assert summary.n == 2
    assert summary.wins == 1
    assert summary.win_rate == pytest.approx(0.5)
    assert summary.mean_r_net == pytest.approx(0.15)
    assert summary.mean_cost_r == pytest.approx(0.1)
    assert summary.breadth == 1
    assert summary.y2025_n == 1
    assert summary.y2025_win_rate == pytest.approx(1.0)
    assert summary.y2026_n == 1
    assert summary.y2026_win_rate == pytest.approx(0.0)


def test_summarize_hl_mode() -> None:
    trades = (
        _trade(trigger="hl", outcome=BarrierKind.TARGET, r_net=1.5),
        _trade(trigger="choch", outcome=BarrierKind.STOP, r_net=-1.1),
    )

    summary = summarize_trades(trades, mode="hl", reward_r=2.0)

    assert summary.n == 1
    assert summary.win_rate == pytest.approx(1.0)


def test_summarize_post_choch_mode() -> None:
    trades = (
        _trade(
            trigger="post_choch",
            outcome=BarrierKind.TARGET,
            r_net=1.5,
        ),
        _trade(trigger="choch", outcome=BarrierKind.STOP, r_net=-1.1),
    )

    summary = summarize_trades(trades, mode="post_choch", reward_r=2.0)

    assert summary.n == 1
    assert summary.win_rate == pytest.approx(1.0)


def test_summarize_empty() -> None:
    summary = summarize_trades((), mode="choch", reward_r=2.0)

    assert summary.n == 0
    assert summary.win_rate is None
    assert summary.mean_r_net is None
    assert summary.breadth == 0
