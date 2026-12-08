"""滚仓实验核心机制的单元测试。

用显式构造的 OHLC 序列验证状态机，不依赖真实行情：
加仓间距、风险恒定止损、跳空成交、成本与资金费方向、单仓位并发规则、首达概率。
"""

from __future__ import annotations

import numpy as np
import pytest

from chart_pattern_recognition.evaluation.roll_pyramid import (
    SPEC_FINGERPRINT,
    Arm,
    Campaign,
    Frame,
    Spec,
    bootstrap_frontier,
    run_symbol,
    simulate_account,
    taken_campaigns,
)

SPEC = Spec()


def test_frozen_spec_matches_preregistration() -> None:
    """默认参数必须与 49 号预注册的指纹一致；改默认值会在这里变红。"""
    assert SPEC.fingerprint() == SPEC_FINGERPRINT


def frame(
    closes: list[float],
    *,
    atr: float = 1.0,
    ema: float | list[float] = 0.0,
    prev_high: float | list[float] = 1e9,
    prev_low: float | list[float] = -1e9,
    funding: list[float] | None = None,
    opens: list[float] | None = None,
) -> Frame:
    n = len(closes)
    close = np.asarray(closes, dtype=np.float64)
    open_ = np.asarray(opens if opens is not None else closes, dtype=np.float64)
    high = np.maximum(open_, close)
    low = np.minimum(open_, close)
    ema_arr = (
        np.full(n, float(ema))
        if isinstance(ema, (int, float))
        else np.asarray(ema, dtype=np.float64)
    )
    high_arr = (
        np.full(n, float(prev_high))
        if isinstance(prev_high, (int, float))
        else np.asarray(prev_high, dtype=np.float64)
    )
    low_arr = (
        np.full(n, float(prev_low))
        if isinstance(prev_low, (int, float))
        else np.asarray(prev_low, dtype=np.float64)
    )
    return Frame(
        symbol="TESTUSDT",
        times=np.arange(n, dtype=np.int64) * 14_400,
        open=open_,
        high=high,
        low=low,
        close=close,
        atr=np.full(n, atr),
        ema=ema_arr,
        prev_high=high_arr,
        prev_low=low_arr,
        funding=np.zeros(n) if funding is None else np.asarray(funding, dtype=np.float64),
    )


def camp(entry: int, exit_: int, r_net: float) -> Campaign:
    return Campaign(
        symbol="TESTUSDT",
        direction=1,
        entry_index=0,
        entry_time=entry,
        exit_index=1,
        exit_time=exit_,
        layers=1,
        r_gross=r_net,
        cost_r=0.0,
        funding_r=0.0,
        r_net=r_net,
        exit_reason="end",
        entry_price=100.0,
        exit_price=100.0,
        stop_price=98.0,
    )


def test_capped_moves_stop_to_average_entry() -> None:
    """第二层加在 +1R 后，止损抬到均价 101；回落到 101 时毛利打平。"""
    data = frame(
        [100.0, 102.0, 101.0],
        ema=90.0,
        prev_high=[99.0, 1e9, 1e9],
    )
    campaigns = run_symbol(data, SPEC, Arm.CAPPED)
    assert len(campaigns) == 1
    got = campaigns[0]
    assert got.layers == 2, f"应该在 +1R 处加第二层，实际 {got.layers} 层"
    assert got.exit_reason == "stop"
    assert got.exit_price == pytest.approx(101.0)
    assert got.r_gross == pytest.approx(0.0, abs=1e-12)
    assert got.r_net < 0.0, "打平出场仍要付双边成本"


def test_additive_keeps_initial_stop_and_loses_all_layers() -> None:
    """同样的路径，止损不动：两层一起被打掉，亏 3R（首层 -1、次层 -2）。"""
    data = frame(
        [100.0, 102.0, 98.0],
        ema=90.0,
        prev_high=[99.0, 1e9, 1e9],
    )
    campaigns = run_symbol(data, SPEC, Arm.ADDITIVE)
    assert len(campaigns) == 1
    got = campaigns[0]
    assert got.layers == 2
    assert got.exit_reason == "stop"
    assert got.exit_price == pytest.approx(98.0)
    assert got.r_gross == pytest.approx(-3.0, abs=1e-12)


def test_add_requires_full_r_step() -> None:
    """只走到 +0.95R 不加仓，回落只亏首层 1R。"""
    data = frame(
        [100.0, 101.9, 98.0],
        ema=90.0,
        prev_high=[99.0, 1e9, 1e9],
    )
    got = run_symbol(data, SPEC, Arm.CAPPED)[0]
    assert got.layers == 1
    assert got.r_gross == pytest.approx(-1.0, abs=1e-12)


def test_gap_through_stop_fills_at_open() -> None:
    """跳空越过止损按开盘价成交，亏损大于 1R。"""
    data = frame(
        [100.0, 95.0],
        ema=90.0,
        prev_high=[99.0, 1e9],
        opens=[100.0, 96.0],
    )
    got = run_symbol(data, SPEC, Arm.SINGLE)[0]
    assert got.exit_reason == "gap"
    assert got.exit_price == pytest.approx(96.0)
    assert got.r_gross == pytest.approx(-2.0, abs=1e-12)


def test_cost_is_round_trip_per_layer() -> None:
    """单层 100 → 110、风险 2：毛利 5R，双边成本 0.0735R。"""
    data = frame([100.0, 110.0], ema=90.0, prev_high=[99.0, 1e9])
    got = run_symbol(data, SPEC, Arm.SINGLE)[0]
    assert got.r_gross == pytest.approx(5.0)
    assert got.cost_r == pytest.approx(0.0735)
    assert got.r_net == pytest.approx(4.9265)


def test_funding_long_pays_positive_rate() -> None:
    """多头在正费率下付费；同样的行情空头收费。"""
    long_data = frame(
        [100.0, 100.0, 100.0],
        ema=90.0,
        prev_high=[99.0, 1e9, 1e9],
        funding=[0.0, 0.001, 0.001],
    )
    long_campaign = run_symbol(long_data, SPEC, Arm.SINGLE)[0]
    assert long_campaign.funding_r == pytest.approx(-0.1)

    short_data = frame(
        [100.0, 100.0, 100.0],
        ema=110.0,
        prev_low=[101.0, -1e9, -1e9],
        funding=[0.0, 0.001, 0.001],
    )
    short_campaign = run_symbol(short_data, SPEC, Arm.SINGLE)[0]
    assert short_campaign.direction == -1
    assert short_campaign.funding_r == pytest.approx(0.1)


def test_trend_exit_when_ema_rises_above_stop() -> None:
    """EMA 抬到止损之上后，收盘跌破 EMA 按收盘出场，而不是打到止损。"""
    data = frame(
        [100.0, 105.0, 99.0],
        ema=[90.0, 99.5, 99.5],
        prev_high=[99.0, 1e9, 1e9],
    )
    got = run_symbol(data, SPEC, Arm.SINGLE)[0]
    assert got.exit_reason == "trend"
    assert got.exit_price == pytest.approx(99.0)


def test_entry_requires_trend_and_breakout() -> None:
    below_ema = frame([100.0, 100.0], ema=101.0, prev_high=[99.0, 99.0])
    assert run_symbol(below_ema, SPEC, Arm.SINGLE) == []

    no_breakout = frame([100.0, 100.0], ema=90.0, prev_high=[101.0, 101.0])
    assert run_symbol(no_breakout, SPEC, Arm.SINGLE) == []


def test_max_layers_is_four() -> None:
    """连续 +1R 只加三次，总层数封顶 4。"""
    data = frame(
        [100.0, 102.0, 104.0, 106.0, 108.0, 110.0],
        ema=90.0,
        prev_high=[99.0] + [1e9] * 5,
    )
    got = run_symbol(data, SPEC, Arm.CAPPED)[0]
    assert got.layers == 4
    assert got.r_gross == pytest.approx(14.0, abs=1e-12)


def test_account_skips_overlapping_campaigns() -> None:
    """单仓位：A 持仓期间 B 的信号被跳过，C 在 A 平仓后接上。"""
    campaigns = [camp(0, 10, 1.0), camp(5, 6, 10.0), camp(10, 20, -1.0)]
    path = simulate_account(campaigns, risk=0.1)
    assert path.taken == 2
    assert path.skipped == 1
    assert path.terminal == pytest.approx(1.1 * 0.9)


def test_taken_campaigns_matches_account_counts() -> None:
    """首达概率用的样本必须与真实路径的开仓数一致，否则两套口径会分叉。"""
    campaigns = [camp(0, 10, 1.0), camp(5, 6, 10.0), camp(10, 20, -1.0)]
    taken = taken_campaigns(campaigns)
    path = simulate_account(campaigns, risk=0.01)
    assert len(taken) == path.taken
    assert [c.entry_time for c in taken] == [0, 10]


def test_frontier_counts_first_passage() -> None:
    """全 +1R、风险 50%：两轮到 2x；全 -1R：一轮打到 -50%。"""
    up = bootstrap_frontier(
        np.array([1.0] * 40),
        SPEC,
        risk=0.5,
        target=2.0,
        rng=np.random.default_rng(0),
        paths=20,
    )
    assert up.hit_rate == pytest.approx(1.0)
    assert up.median_steps == pytest.approx(2.0)

    down = bootstrap_frontier(
        np.array([-1.0] * 40),
        SPEC,
        risk=0.5,
        target=2.0,
        rng=np.random.default_rng(0),
        paths=20,
    )
    assert down.hit_rate == pytest.approx(0.0)
    assert down.ruin_rate == pytest.approx(1.0)
