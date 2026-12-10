"""候选 Beta 归因的单元测试：基准对齐、方向符号、OLS 与块重采样。"""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.evaluation.candidate_beta_audit import (
    Trade,
    attach_benchmark,
    basket_market_return,
    benchmark_r,
    bootstrap_ols,
    fit_ols,
    flip_r_trades,
    summarize_group,
    verdict,
    window_return,
)

_DAY = 86_400


def _arr(values: list[float]) -> NDArray[np.float64]:
    return np.asarray(values, dtype=np.float64)


def _times(values: list[int]) -> NDArray[np.int64]:
    return np.asarray(values, dtype=np.int64)


def _trade(
    *, entry_time: int = 0, exit_time: int = _DAY, direction: int = 1, r_net: float = 0.0
) -> Trade:
    return Trade(
        candidate="test",
        symbol="BTCUSDT",
        direction=direction,
        entry_time=entry_time,
        exit_time=exit_time,
        risk_frac=0.01,
        r_net=r_net,
    )


def test_fit_ols_recovers_exact_line() -> None:
    x = _arr([-2.0, -1.0, 0.0, 1.0, 2.0])
    y = 3.0 + x

    ols = fit_ols(x, y)

    assert ols.alpha == pytest.approx(3.0), "截距应等于 3"
    assert ols.beta == pytest.approx(1.0), "斜率应等于 1"
    assert ols.r2 == pytest.approx(1.0), "完全线性时 R² 应为 1"


def test_fit_ols_constant_x_has_zero_beta_and_mean_alpha() -> None:
    x = _arr([5.0, 5.0, 5.0])
    y = _arr([1.0, 2.0, 3.0])

    ols = fit_ols(x, y)

    assert ols.alpha == pytest.approx(2.0), "x 无波动时截距退化为 y 均值"
    assert ols.beta == pytest.approx(0.0), "x 无波动时斜率必须为 0"
    assert ols.r2 == pytest.approx(0.0), "x 无波动时 R² 记为 0"


def test_window_return_requires_exact_entry_and_exit_timestamps() -> None:
    times = _times([0, 3_600, 7_200])
    close = _arr([100.0, 110.0, 121.0])

    assert window_return(times, close, 0, 7_200) == pytest.approx(0.21)
    assert window_return(times, close, 1_800, 7_200) is None, "入场时间不在 K 线上必须丢弃"
    assert window_return(times, close, 0, 9_999) is None, "出场时间不在 K 线上必须丢弃"


def test_window_return_ignores_intermediate_prices() -> None:
    times = _times([0, 3_600, 7_200])
    first = _arr([100.0, 100.0, 121.0])
    second = _arr([100.0, 500.0, 121.0])

    assert window_return(times, first, 0, 7_200) == pytest.approx(
        window_return(times, second, 0, 7_200)
    ), "基准窗口只由入场与出场两根收盘价决定"


def test_benchmark_r_signs_short_and_normalizes_by_risk() -> None:
    assert benchmark_r(-1, 0.05, 0.01) == pytest.approx(-5.0), "空头遇到 +5% 市场应记 -5R"
    assert benchmark_r(1, -0.02, 0.02) == pytest.approx(-1.0), "多头遇到 -2% 市场应记 -1R"
    assert benchmark_r(1, 0.04, 0.02) == pytest.approx(2.0), "风险 2% 时 +4% 应记 +2R"


def test_basket_market_return_averages_symbols_and_keeps_btc() -> None:
    times = _times([0, 3_600])
    benchmark = {
        "BTCUSDT": (times, _arr([100.0, 110.0])),
        "ETHUSDT": (times, _arr([100.0, 120.0])),
        "SOLUSDT": (times, _arr([100.0, 130.0])),
    }

    result = basket_market_return(benchmark, 0, 3_600)

    assert result is not None
    basket, btc = result
    assert basket == pytest.approx((0.10 + 0.20 + 0.30) / 3.0), "篮子应等权平均"
    assert btc == pytest.approx(0.10), "BTC 基准单独返回"


def test_basket_market_return_none_when_btc_missing() -> None:
    times = _times([0, 3_600])
    benchmark = {"ETHUSDT": (times, _arr([100.0, 110.0]))}

    assert basket_market_return(benchmark, 0, 3_600) is None, "缺少 BTC 时无法定义基准"


def test_basket_market_return_uses_available_symbols_when_some_missing() -> None:
    times = _times([0, 3_600])
    benchmark = {
        "BTCUSDT": (times, _arr([100.0, 110.0])),
        "ETHUSDT": (_times([0, 7_200]), _arr([100.0, 120.0])),
        "SOLUSDT": (times, _arr([100.0, 130.0])),
    }

    result = basket_market_return(benchmark, 0, 3_600)

    assert result is not None
    basket, _ = result
    assert basket == pytest.approx((0.10 + 0.30) / 2.0), "缺失品种不参与平均，而不是按 0 计"


def test_verdict_thresholds_are_frozen() -> None:
    assert verdict(100, 0.05, 0.90) == "RESIDUAL_ALPHA", "α 下界 > 0 且 β 上界 < 1 才算残差"
    assert verdict(100, -0.01, 0.90) == "BETA", "α 下界不显著为正时只能算 BETA"
    assert verdict(100, 0.05, 1.10) == "BETA", "β 与 1 不可区分时只能算 BETA"
    assert verdict(10, 0.05, 0.50) == "INSUFFICIENT", "样本不足时不给结论"


def test_bootstrap_ols_single_block_returns_none() -> None:
    times = _times([0, 100, 200, 300])
    x = _arr([-1.0, 1.0, -1.0, 1.0])
    y = x

    assert bootstrap_ols(times, x, y, block_seconds=_DAY, n_boot=50, seed=0) is None, (
        "只有一个时间块时不能假装有置信区间"
    )


def test_bootstrap_ols_covers_exact_line() -> None:
    blocks = 6
    times: list[int] = []
    x_values: list[float] = []
    for block in range(blocks):
        for offset in range(4):
            times.append(block * 30 * _DAY + offset * _DAY)
            x_values.append(-2.0 + offset)
    x = _arr(x_values)
    y = 1.0 + 2.0 * x

    result = bootstrap_ols(_times(times), x, y, block_seconds=30 * _DAY, n_boot=100, seed=0)

    assert result is not None
    (alpha_low, alpha_high), (beta_low, beta_high) = result
    assert alpha_low == pytest.approx(1.0) and alpha_high == pytest.approx(1.0)
    assert beta_low == pytest.approx(2.0) and beta_high == pytest.approx(2.0)


def test_flip_r_trades_uses_atr_risk_and_round_trip_cost() -> None:
    times = _times([0, 3_600, 7_200, 10_800])
    close = _arr([100.0, 110.0, 120.0, 130.0])
    atr = _arr([2.0, 2.0, 2.0, 2.0])
    breakout = np.asarray([True, True, False, True], dtype=np.bool_)
    trend = np.asarray([1, 1, 1, -1], dtype=np.int64)

    trades = flip_r_trades(
        "BTCUSDT",
        times,
        close,
        atr,
        breakout,
        trend,
        cost=0.0014,
        min_index=0,
        candidate="alpha_flip_4h",
    )

    assert len(trades) == 2, "突破点为 0/1/3，应配成两笔"
    first = trades[0]
    assert first.direction == 1 and first.exit_time == 3_600
    assert first.r_net == pytest.approx(10.0 / 2.0 - 0.0014 * 100.0 / 2.0), (
        "r_net 应为价格距离/ATR 再扣成比例的往返成本"
    )
    second = trades[1]
    assert second.entry_time == 3_600 and second.exit_time == 10_800
    assert second.r_net == pytest.approx(20.0 / 2.0 - 0.0014 * 110.0 / 2.0)


def test_flip_r_trades_skips_entries_before_min_index() -> None:
    times = _times([0, 3_600, 7_200, 10_800])
    close = _arr([100.0, 110.0, 120.0, 130.0])
    atr = _arr([2.0, 2.0, 2.0, 2.0])
    breakout = np.asarray([True, True, False, True], dtype=np.bool_)
    trend = np.asarray([1, 1, 1, -1], dtype=np.int64)

    trades = flip_r_trades(
        "BTCUSDT",
        times,
        close,
        atr,
        breakout,
        trend,
        cost=0.0014,
        min_index=1,
        candidate="alpha_flip_4h",
    )

    assert [trade.entry_time for trade in trades] == [3_600], "下标小于阈值的入场必须丢弃"


def test_attach_benchmark_skips_trades_missing_btc_window() -> None:
    times = _times([0, 3_600, 7_200])
    benchmark = {
        "BTCUSDT": (times, _arr([100.0, 110.0, 120.0])),
        "ETHUSDT": (times, _arr([100.0, 120.0, 140.0])),
    }
    good = _trade(entry_time=0, exit_time=3_600)
    bad = _trade(entry_time=0, exit_time=9_999)

    observations, missing = attach_benchmark([good, bad], benchmark)

    assert len(observations) == 1 and missing == 1, "时间不齐的交易应计入 missing"
    trade, basket, btc = observations[0]
    assert trade is good
    assert basket == pytest.approx(15.0), "篮子 +15% 在 1% 风险下应折算为 +15R"
    assert btc == pytest.approx(10.0), "BTC +10% 在 1% 风险下应折算为 +10R"


def test_summarize_group_marks_pure_market_beta() -> None:
    observations: list[tuple[Trade, float, float]] = []
    for block in range(12):
        for offset in range(4):
            entry = block * 30 * _DAY + offset * _DAY
            bench = -1.0 + 0.5 * offset
            trade = _trade(entry_time=entry, exit_time=entry + _DAY, r_net=bench)
            observations.append((trade, bench, bench))

    row = summarize_group("alpha_flip_4h", "合计", observations, n_boot=100, seed=0)

    assert row.n == 48 and row.missing == 0
    assert row.beta == pytest.approx(1.0), "策略 R 完全跟随基准时 β 应为 1"
    assert row.alpha == pytest.approx(0.0)
    assert row.r2 == pytest.approx(1.0)
    assert row.verdict == "BETA", "β=1 且 α=0 只能算 Beta"


def test_summarize_group_marks_residual_alpha() -> None:
    observations: list[tuple[Trade, float, float]] = []
    for block in range(12):
        for offset in range(4):
            entry = block * 30 * _DAY + offset * _DAY
            bench = -1.0 + 0.5 * offset
            trade = _trade(
                entry_time=entry, exit_time=entry + _DAY, r_net=2.0 + 0.1 * bench
            )
            observations.append((trade, bench, bench))

    row = summarize_group("synthetic", "合计", observations, n_boot=100, seed=0)

    assert row.beta == pytest.approx(0.1)
    assert row.alpha == pytest.approx(2.0)
    assert row.verdict == "RESIDUAL_ALPHA", "α 下界 > 0 且 β 上界 < 1 才算残差 alpha"


def test_summarize_group_empty_is_insufficient() -> None:
    row = summarize_group("empty", "合计", [], n_boot=50, seed=0)

    assert row.n == 0
    assert row.verdict == "INSUFFICIENT"
    assert row.alpha == 0.0 and row.beta == 0.0
