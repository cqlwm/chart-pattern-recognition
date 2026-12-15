"""SMC 订单块 v2 的账本与统计口径测试。"""

from __future__ import annotations

import numpy as np

from chart_pattern_recognition.evaluation.smc_ob_v2 import (
    V2_STOP_PCT,
    V2_TRAIL_ATR,
    FundingSeries,
    walk_forward,
)
from chart_pattern_recognition.evaluation.stats import block_bootstrap_ci


def _series(times: list[int], rates: list[float]) -> FundingSeries:
    return FundingSeries(
        symbol="TESTUSDT",
        times=np.asarray(times, dtype=np.int64),
        rates=np.asarray(rates, dtype=np.float64),
    )


def test_long_pays_positive_funding() -> None:
    series = _series([100, 200], [0.0001, 0.0001])
    cost = series.cost(entry_time=50, exit_time=250, direction=1, notional=10_000.0)
    assert cost == np.float64(0.0002) * 10_000.0, f"多头应支付正费率，实际 {cost}"


def test_short_receives_positive_funding() -> None:
    series = _series([100, 200], [0.0001, 0.0001])
    cost = series.cost(entry_time=50, exit_time=250, direction=-1, notional=10_000.0)
    assert cost < 0.0, "空头在正费率下应收到资金费（负成本）"
    assert cost == -np.float64(0.0002) * 10_000.0


def test_settlement_at_entry_excluded_and_at_exit_included() -> None:
    series = _series([100, 200, 300], [0.001, 0.002, 0.004])
    cost = series.cost(entry_time=200, exit_time=300, direction=1, notional=1000.0)
    assert cost == 0.004 * 1000.0, f"只应计入 (200, 300] 的结算，实际 {cost}"


def test_zero_length_window_has_no_cost() -> None:
    series = _series([100], [0.001])
    assert series.cost(entry_time=150, exit_time=150, direction=1, notional=1000.0) == 0.0


def test_no_settlement_in_window_has_no_cost() -> None:
    series = _series([100, 500], [0.001, 0.001])
    assert series.cost(entry_time=150, exit_time=400, direction=1, notional=1000.0) == 0.0


def test_block_bootstrap_is_deterministic_for_seed() -> None:
    samples = [(i * 3600, float(i % 7 - 3)) for i in range(200)]
    first = block_bootstrap_ci(samples, block_seconds=24 * 3600, n_boot=200, seed=7)
    second = block_bootstrap_ci(samples, block_seconds=24 * 3600, n_boot=200, seed=7)
    assert first == second, "同一 seed 必须得到同一区间"


def test_block_bootstrap_interval_covers_mean() -> None:
    rng = np.random.default_rng(0)
    samples = [(i * 3600, float(v)) for i, v in enumerate(rng.normal(1.0, 2.0, 500))]
    low, high = block_bootstrap_ci(samples, block_seconds=6 * 3600, n_boot=400, seed=0)
    mean = float(np.mean([v for _, v in samples]))
    assert low < mean < high, f"区间应覆盖样本均值 {mean}，实际 [{low}, {high}]"


def test_block_bootstrap_widens_when_blocks_move_together() -> None:
    """块内同向大幅波动时，块重采样必须比个体独立假设更宽。"""
    samples: list[tuple[int, float]] = []
    for block in range(40):
        shock = 10.0 if block % 2 == 0 else -8.0
        for k in range(5):
            samples.append((block * 6 * 3600 + k * 3600, shock))
    low, high = block_bootstrap_ci(samples, block_seconds=6 * 3600, n_boot=500, seed=1)
    analytic_se = float(np.std([v for _, v in samples], ddof=1) / np.sqrt(len(samples)))
    assert (high - low) / 2 > 1.96 * analytic_se, "块重采样半宽应大于个体独立假设"


def test_block_bootstrap_single_block_returns_degenerate_interval() -> None:
    low, high = block_bootstrap_ci(
        [(0, 1.0), (1, 3.0)], block_seconds=10**9, n_boot=50, seed=0
    )
    assert low == high == 2.0


def test_walk_forward_folds_are_chronological_and_cover_all_samples() -> None:
    samples = [(i * 3600, float(i)) for i in range(100)]
    folds = walk_forward(samples, folds=5)
    assert len(folds) == 5, f"应切成 5 段，实际 {len(folds)}"
    assert sum(fold.n for fold in folds) == 100
    starts = [fold.start for fold in folds]
    assert starts == sorted(starts), "分段必须按时间递增"
    assert all(fold.n > 0 for fold in folds)


def test_walk_forward_empty_input_returns_empty() -> None:
    assert walk_forward([], folds=5) == ()


def test_v2_spec_is_frozen() -> None:
    assert V2_STOP_PCT == 0.03
    assert V2_TRAIL_ATR == 6.0
