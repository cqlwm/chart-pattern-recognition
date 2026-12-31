"""路径分布聚合：R / 百分比两种单位、正热度、capture、giveback 与形态计数。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    PathShape,
    PathUnit,
    StrategyTrade,
)
from chart_pattern_recognition.strategy.stats import summarize_trades


def _trade(
    *,
    net: float,
    mfe: float = 0.0,
    mae: float = 0.0,
    mfe_pct: float = 0.0,
    mae_pct: float = 0.0,
    r_net: float | None = None,
    mfe_r: float | None = None,
    mae_r: float | None = None,
    bars_to_mfe: int | None = None,
    bars_to_mae: int | None = None,
    path_shape: PathShape = PathShape.FLAT,
) -> StrategyTrade:
    return StrategyTrade(
        symbol="BTCUSDT",
        market=Market.SPOT,
        direction=1,
        entry_index=0,
        exit_index=1,
        entry_time=0,
        exit_time=300,
        entry_price=100.0,
        exit_price=100.0 * (1.0 + net),
        bars=1,
        gross=net,
        net=net,
        notional=1.0,
        mfe=mfe,
        mae=mae,
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        risk=10.0 if r_net is not None else None,
        r_gross=r_net,
        r_net=r_net,
        exit_kind=ExitKind.SIGNAL,
        mfe_r=mfe_r,
        mae_r=mae_r,
        bars_to_mfe=bars_to_mfe,
        bars_to_mae=bars_to_mae,
        path_shape=path_shape,
    )


def _three_r_trades() -> tuple[StrategyTrade, ...]:
    return (
        _trade(
            net=0.05,
            mfe=0.10,
            mae=-0.03,
            mfe_pct=0.10,
            mae_pct=-0.03,
            r_net=2.0,
            mfe_r=3.0,
            mae_r=-1.0,
            bars_to_mfe=3,
            bars_to_mae=1,
            path_shape=PathShape.ADVERSE_FIRST,
        ),
        _trade(
            net=-0.02,
            mfe=0.04,
            mae=-0.06,
            mfe_pct=0.04,
            mae_pct=-0.06,
            r_net=-1.0,
            mfe_r=1.0,
            mae_r=-2.0,
            bars_to_mfe=2,
            bars_to_mae=1,
            path_shape=PathShape.ADVERSE_FIRST,
        ),
        _trade(
            net=-0.01,
            mfe=0.0,
            mae=-0.02,
            mfe_pct=0.0,
            mae_pct=-0.02,
            r_net=-0.5,
            mfe_r=0.0,
            mae_r=-0.5,
            bars_to_mfe=0,
            bars_to_mae=2,
            path_shape=PathShape.ADVERSE_ONLY,
        ),
    )


def _three_pct_trades() -> tuple[StrategyTrade, ...]:
    return (
        _trade(
            net=0.05,
            mfe=0.10,
            mae=-0.04,
            mfe_pct=0.10,
            mae_pct=-0.04,
            bars_to_mfe=3,
            bars_to_mae=1,
            path_shape=PathShape.ADVERSE_FIRST,
        ),
        _trade(
            net=-0.02,
            mfe=0.03,
            mae=-0.06,
            mfe_pct=0.03,
            mae_pct=-0.06,
            bars_to_mfe=2,
            bars_to_mae=1,
            path_shape=PathShape.ADVERSE_FIRST,
        ),
        _trade(
            net=-0.01,
            mfe=0.0,
            mae=-0.02,
            mfe_pct=0.0,
            mae_pct=-0.02,
            bars_to_mfe=0,
            bars_to_mae=2,
            path_shape=PathShape.ADVERSE_ONLY,
        ),
    )


def test_r_unit_is_used_when_every_trade_has_a_stop() -> None:
    stats = summarize_trades(_three_r_trades())

    assert stats.path_unit is PathUnit.R
    assert stats.n_path == 3
    assert stats.mean_mae == pytest.approx((1.0 + 2.0 + 0.5) / 3.0)
    assert stats.median_mae == pytest.approx(1.0)
    assert stats.p90_mae == pytest.approx(1.8), "90 分位热度，不是负值分位"
    assert stats.mean_mfe == pytest.approx((3.0 + 1.0 + 0.0) / 3.0)
    assert stats.median_mfe == pytest.approx(1.0)
    assert stats.p90_mfe == pytest.approx(2.6)
    assert stats.mean_capture == pytest.approx((2.0 / 3.0 - 1.0) / 2.0), "mfe=0 不参与 capture"
    assert stats.median_capture == pytest.approx((2.0 / 3.0 - 1.0) / 2.0)
    assert stats.mean_giveback == pytest.approx((1.0 + 2.0 + 0.5) / 3.0)
    assert stats.median_giveback == pytest.approx(1.0)
    assert stats.winner_mean_mae == pytest.approx(1.0)
    assert stats.winner_p90_mae == pytest.approx(1.0)
    assert stats.loser_mean_mae == pytest.approx((2.0 + 0.5) / 2.0)
    assert stats.loser_p90_mae == pytest.approx(1.85)
    assert stats.mean_bars_to_mfe == pytest.approx((3 + 2 + 0) / 3.0)
    assert stats.mean_bars_to_mae == pytest.approx((1 + 1 + 2) / 3.0)
    assert stats.n_adverse_first == 2
    assert stats.n_adverse_only == 1
    assert stats.n_favorable_first == 0
    assert stats.n_favorable_only == 0
    assert stats.n_same_bar == 0
    assert stats.n_flat_path == 0


def test_percentage_unit_is_used_when_no_trade_has_a_stop() -> None:
    stats = summarize_trades(_three_pct_trades())

    assert stats.path_unit is PathUnit.PCT
    assert stats.n_path == 3, "没有止损也必须统计全部成交"
    assert stats.mean_mae == pytest.approx(0.04)
    assert stats.median_mae == pytest.approx(0.04)
    assert stats.p90_mae == pytest.approx(0.056)
    assert stats.mean_mfe == pytest.approx(0.13 / 3.0)
    assert stats.median_mfe == pytest.approx(0.03)
    assert stats.p90_mfe == pytest.approx(0.086)
    assert stats.mean_capture == pytest.approx((0.5 - 0.02 / 0.03) / 2.0)
    assert stats.median_capture == pytest.approx((0.5 - 0.02 / 0.03) / 2.0)
    assert stats.mean_giveback == pytest.approx((0.05 + 0.05 + 0.01) / 3.0)
    assert stats.median_giveback == pytest.approx(0.05)
    assert stats.winner_mean_mae == pytest.approx(0.04)
    assert stats.loser_mean_mae == pytest.approx((0.06 + 0.02) / 2.0)
    assert stats.mean_bars_to_mfe == pytest.approx((3 + 2 + 0) / 3.0)
    assert stats.mean_bars_to_mae == pytest.approx((1 + 1 + 2) / 3.0)
    assert stats.n_adverse_first == 2
    assert stats.n_adverse_only == 1


def test_mixed_sample_falls_back_to_percentage_for_all_trades() -> None:
    r_trade = _trade(
        net=0.05,
        mfe=0.10,
        mae=-0.03,
        mfe_pct=0.10,
        mae_pct=-0.03,
        r_net=2.0,
        mfe_r=3.0,
        mae_r=-1.0,
        bars_to_mfe=3,
        bars_to_mae=1,
        path_shape=PathShape.ADVERSE_FIRST,
    )
    pct_trade = _trade(
        net=-0.01,
        mfe=0.02,
        mae=-0.01,
        mfe_pct=0.02,
        mae_pct=-0.01,
        bars_to_mfe=1,
        bars_to_mae=2,
        path_shape=PathShape.ADVERSE_ONLY,
    )

    stats = summarize_trades((r_trade, pct_trade))

    assert stats.path_unit is PathUnit.PCT, "混合样本不能混用两种单位"
    assert stats.n_path == 2
    assert stats.mean_mae == pytest.approx(0.02), "两笔都按百分比：0.03 与 0.01"
    assert stats.mean_mfe == pytest.approx(0.06)
    assert stats.mean_capture == pytest.approx(0.0)
    assert stats.mean_giveback == pytest.approx(0.04)


def test_empty_sample_reports_empty_path_summary() -> None:
    stats = summarize_trades(())

    assert stats.path_unit is PathUnit.PCT
    assert stats.n_path == 0
    assert stats.mean_mae is None
    assert stats.median_mae is None
    assert stats.p90_mae is None
    assert stats.mean_mfe is None
    assert stats.mean_capture is None
    assert stats.mean_giveback is None
    assert stats.winner_mean_mae is None
    assert stats.loser_mean_mae is None
    assert stats.mean_bars_to_mfe is None
    assert stats.n_favorable_only == 0


def test_zero_mfe_trade_does_not_produce_capture() -> None:
    stats = summarize_trades(
        (
            _trade(
                net=-0.01,
                mfe=0.0,
                mae=-0.02,
                r_net=-0.5,
                mfe_r=0.0,
                mae_r=-0.5,
                bars_to_mfe=0,
                bars_to_mae=2,
                path_shape=PathShape.ADVERSE_ONLY,
            ),
        )
    )

    assert stats.n_path == 1
    assert stats.mean_capture is None
    assert stats.mean_giveback == pytest.approx(0.5)


def test_single_path_trade_reports_same_mean_median_and_p90() -> None:
    stats = summarize_trades(
        (
            _trade(
                net=0.02,
                mfe=0.03,
                mae=-0.01,
                r_net=1.5,
                mfe_r=2.0,
                mae_r=-0.75,
                bars_to_mfe=4,
                bars_to_mae=2,
                path_shape=PathShape.FAVORABLE_FIRST,
            ),
        )
    )

    assert stats.mean_mae == pytest.approx(0.75)
    assert stats.median_mae == pytest.approx(0.75)
    assert stats.p90_mae == pytest.approx(0.75)
    assert stats.mean_capture == pytest.approx(0.75)
    assert stats.median_capture == pytest.approx(0.75)
    assert stats.mean_bars_to_mfe == pytest.approx(4.0)
    assert stats.mean_bars_to_mae == pytest.approx(2.0)
    assert stats.n_favorable_first == 1


def test_path_stats_do_not_change_result_metrics() -> None:
    trades = _three_r_trades()
    stats = summarize_trades(trades)

    assert stats.n == 3
    assert stats.wins == 1
    assert stats.losses == 2
    assert stats.total_net == pytest.approx(0.05 - 0.02 - 0.01)
    assert stats.win_rate == pytest.approx(1.0 / 3.0)


def test_trade_capture_and_giveback_properties() -> None:
    trade = _trade(
        net=0.02,
        mfe=0.03,
        mae=-0.01,
        r_net=1.5,
        mfe_r=2.0,
        mae_r=-0.75,
        bars_to_mfe=4,
        bars_to_mae=2,
        path_shape=PathShape.FAVORABLE_FIRST,
    )

    assert trade.capture == pytest.approx(0.75)
    assert trade.giveback_r == pytest.approx(0.5)

    no_mfe = _trade(
        net=-0.01,
        mfe=0.0,
        mae=-0.02,
        r_net=-1.0,
        mfe_r=0.0,
        mae_r=-0.5,
        bars_to_mfe=0,
        bars_to_mae=2,
        path_shape=PathShape.ADVERSE_ONLY,
    )

    assert no_mfe.capture is None, "MFE 为零时捕获率无定义"
    assert no_mfe.giveback_r == pytest.approx(1.0)
