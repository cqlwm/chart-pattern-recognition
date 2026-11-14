"""资金管理模拟（`strategy/money_management.py`）的单元测试。

口径：1R = 该笔的风险金额，`pnl = risk × r_net`；阶梯计划「赢则把利润并入下一笔风险、
输则回到基础风险、累计盈利超阈值则重置」。
"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.strategy.money_management import (
    LadderPlan,
    ManagedTrade,
    select_concurrent,
    simulate_fixed,
    simulate_ladder,
    split_walk_forward,
)

# ---------------------------------------------------------------------------
# 固定风险
# ---------------------------------------------------------------------------


def test_fixed_risk_scales_each_trade_by_its_r() -> None:
    result = simulate_fixed([1.0, -1.0, 0.5], risk=10.0)

    assert result.total == pytest.approx(5.0), "10 − 10 + 5"
    assert result.worst_trade == pytest.approx(-10.0)
    assert result.max_risk == pytest.approx(10.0)
    assert result.avg_risk == pytest.approx(10.0)
    assert result.equity == pytest.approx((0.0, 10.0, 0.0, 5.0))


def test_fixed_risk_tracks_max_drawdown() -> None:
    result = simulate_fixed([1.0, -1.0, -1.0], risk=10.0)

    assert result.total == pytest.approx(-10.0)
    assert result.max_drawdown == pytest.approx(-20.0), "从 +10 回撤到 −10"


def test_fixed_risk_rejects_non_positive_risk() -> None:
    with pytest.raises(ValueError, match="risk"):
        simulate_fixed([1.0], risk=0.0)


# ---------------------------------------------------------------------------
# 连胜加码阶梯
# ---------------------------------------------------------------------------


def test_four_unit_wins_double_the_stake_and_close_one_cycle() -> None:
    result = simulate_ladder([1.0, 1.0, 1.0, 1.0], LadderPlan(base_risk=10.0, reset_at=100.0))

    assert result.max_risk == pytest.approx(80.0), "10 → 20 → 40 → 80"
    assert result.total == pytest.approx(150.0), "10+20+40+80"
    assert result.cycles == pytest.approx((150.0,)), "累计 150 超过阈值 100，只结算一轮"


def test_loss_resets_to_base_and_cycle_nets_minus_one_unit() -> None:
    result = simulate_ladder([1.0, -1.0], LadderPlan(base_risk=10.0, reset_at=100.0))

    assert result.total == pytest.approx(-10.0), "+10 后又亏掉 20"
    assert result.cycles == pytest.approx((-10.0,))
    assert result.max_risk == pytest.approx(20.0)


def test_reset_triggers_when_cycle_profit_exceeds_threshold() -> None:
    result = simulate_ladder(
        [1.0, 1.0, 1.0, 1.0], LadderPlan(base_risk=10.0, reset_at=120.0)
    )

    assert result.cycles == pytest.approx((150.0,)), "150 > 120，一轮结束"


def test_reset_keeps_cycle_open_below_threshold() -> None:
    result = simulate_ladder([1.0, 1.0], LadderPlan(base_risk=10.0, reset_at=100.0))

    assert result.cycles == pytest.approx((30.0,)), "累计 30 未过阈值，仍是一轮未平"
    assert result.max_risk == pytest.approx(20.0), "已用的最大风险是第二笔的 20（下一笔才 40）"


def test_max_risk_caps_next_stake() -> None:
    result = simulate_ladder(
        [1.0, 1.0, 1.0], LadderPlan(base_risk=10.0, reset_at=1000.0, max_risk=25.0)
    )

    assert result.max_risk == pytest.approx(25.0)
    assert result.total == pytest.approx(10.0 + 20.0 + 25.0)
    assert result.equity == pytest.approx((0.0, 10.0, 30.0, 55.0))


def test_partial_win_adds_profit_instead_of_doubling() -> None:
    result = simulate_ladder([0.5], LadderPlan(base_risk=10.0, reset_at=100.0))

    assert result.total == pytest.approx(5.0)
    assert result.cycles == pytest.approx((5.0,))


def test_empty_sequence_has_neutral_result() -> None:
    result = simulate_ladder((), LadderPlan())

    assert result.total == 0.0
    assert result.cycles == ()
    assert result.equity == (0.0,)
    assert result.max_risk == 0.0


def test_plan_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="base_risk"):
        LadderPlan(base_risk=0.0)
    with pytest.raises(ValueError, match="reset_at"):
        LadderPlan(reset_at=-1.0)
    with pytest.raises(ValueError, match="max_risk"):
        LadderPlan(base_risk=10.0, max_risk=5.0)


# ---------------------------------------------------------------------------
# 并发约束与 walk-forward
# ---------------------------------------------------------------------------


def _trade(entry: int, exit_at: int, r: float = 1.0) -> ManagedTrade:
    return ManagedTrade(entry_time=entry, exit_time=exit_at, r=r)


def test_concurrency_skips_trades_while_slots_are_full() -> None:
    trades = [_trade(0, 10), _trade(5, 15), _trade(20, 30)]

    kept = select_concurrent(trades, max_open=1)

    assert [t.entry_time for t in kept] == [0, 20], "第二笔与第一笔重叠，槽位已满"


def test_concurrency_allows_overlap_below_limit() -> None:
    trades = [_trade(0, 10), _trade(5, 15), _trade(8, 12)]

    kept = select_concurrent(trades, max_open=3)

    assert len(kept) == 3


def test_concurrency_reuses_slot_after_exit() -> None:
    trades = [_trade(0, 10), _trade(10, 20)]

    kept = select_concurrent(trades, max_open=1)

    assert [t.entry_time for t in kept] == [0, 10], "上一笔在同一根平仓，槽位释放"


def test_concurrency_rejects_zero_limit() -> None:
    with pytest.raises(ValueError, match="max_open"):
        select_concurrent([_trade(0, 1)], max_open=0)


def test_walk_forward_splits_in_time_order() -> None:
    trades = [_trade(i * 10, i * 10 + 5) for i in range(10)]

    train, holdout = split_walk_forward(trades, fraction=0.7)

    assert len(train) == 7 and len(holdout) == 3
    assert train[-1].entry_time == 60 and holdout[0].entry_time == 70


def test_walk_forward_rejects_bad_fraction() -> None:
    with pytest.raises(ValueError, match="fraction"):
        split_walk_forward([_trade(0, 1)], fraction=1.0)
