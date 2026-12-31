"""逐笔筹码探索探针：特征构造、分位 lift、时间块 bootstrap 与文本渲染。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.chip_distribution import ChipBin
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.evaluation.leg_chip_probe import (
    LegFeatureRow,
    SpreadCi,
    chips_above_price,
    cluster_bootstrap_spread,
    controlled_difference,
    feature_summary,
    probe_symbol,
    quantile_lift,
    render_focus_text,
    render_text,
    subgroup_spreads,
    threshold_lift,
)

_JAN_2024 = 1_704_067_200
_ONE_DAY = 86_400


def _frame(bars: int = 600) -> pd.DataFrame:
    if bars == 0:
        empty = np.asarray([], dtype=np.float64)
        return pd.DataFrame(
            {
                "time": np.asarray([], dtype=np.int64),
                "open": empty,
                "high": empty,
                "low": empty,
                "close": empty,
                "volume": empty,
            }
        )
    rng = np.random.default_rng(7)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.6, bars))
    open_ = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame(
        {
            "time": np.arange(bars, dtype=np.int64) * 14_400 + 1_700_000_000,
            "open": open_,
            "high": np.maximum(open_, close) + 0.2,
            "low": np.minimum(open_, close) - 0.2,
            "close": close,
            "volume": rng.uniform(100.0, 1000.0, bars),
        }
    )


def _row(
    poc_pos: float,
    *,
    label_atr: float,
    r_net: float,
    confirm_time: int = _JAN_2024,
    segment_bars: int = 20,
) -> LegFeatureRow:
    return LegFeatureRow(
        symbol="TESTUSDT",
        episode_id=f"TESTUSDT:4h:{confirm_time}",
        confirm_time=confirm_time,
        direction=1,
        regime="vol_mid/above",
        label_atr=label_atr,
        label_sign=1 if label_atr > 0 else (-1 if label_atr < 0 else None),
        r_net=r_net,
        poc_pos=poc_pos,
        avg_cost_pos=0.5,
        poc_share=0.1,
        top_peak_share=0.4,
        placebo_peak_share=0.3,
        peak_count=2,
        entry_vs_poc_atr=0.2,
        chips_above_entry=0.3,
        poc_shift_atr=None,
        poc_in_prev_peak=None,
        top_peak_overlap=None,
        random_level_pos=0.4,
        entry_vs_random_atr=0.1,
        entry_vs_mid_atr=0.0,
        segment_bars=segment_bars,
        atr_pct=0.01,
    )


def _two_bucket_rows() -> list[LegFeatureRow]:
    rows: list[LegFeatureRow] = []
    for i in range(10):
        low = i < 5
        month_offset = 0 if low else 31
        rows.append(
            _row(
                float(i),
                label_atr=-1.0 if low else 1.0,
                r_net=-0.1 if low else 0.1,
                confirm_time=_JAN_2024 + (month_offset + i) * _ONE_DAY,
            )
        )
    return rows


def test_chips_above_price_interpolates_within_bin() -> None:
    bins = (
        ChipBin(low=10.0, high=20.0, center=15.0, weight=0.5),
        ChipBin(low=20.0, high=30.0, center=25.0, weight=0.5),
    )

    assert chips_above_price(bins, 10.0) == pytest.approx(1.0)
    assert chips_above_price(bins, 15.0) == pytest.approx(0.75)
    assert chips_above_price(bins, 30.0) == pytest.approx(0.0)
    assert chips_above_price((), 15.0) == pytest.approx(0.0)


def test_quantile_lift_separates_buckets_and_baseline() -> None:
    lift = quantile_lift(_two_bucket_rows(), "poc_pos", quantiles=2)

    assert lift.n == 10
    assert [bucket.n for bucket in lift.buckets] == [5, 5]
    assert lift.buckets[0].mean_label_atr == pytest.approx(-1.0)
    assert lift.buckets[1].mean_label_atr == pytest.approx(1.0)
    assert lift.buckets[0].hit_rate == pytest.approx(0.0)
    assert lift.buckets[1].hit_rate == pytest.approx(1.0)
    assert lift.baseline_label_atr == pytest.approx(0.0)
    assert lift.baseline_hit_rate == pytest.approx(0.5)
    assert lift.baseline_r_net == pytest.approx(0.0)
    assert lift.baseline_win_rate == pytest.approx(0.5)
    assert lift.spread_label_atr == pytest.approx(2.0)
    assert lift.spread_r_net == pytest.approx(0.2)


def test_quantile_lift_handles_missing_and_small_samples() -> None:
    empty = quantile_lift(_two_bucket_rows(), "poc_shift_atr", quantiles=2)
    assert empty.n == 0
    assert empty.buckets == ()
    assert empty.spread_label_atr is None
    assert empty.spread_r_net is None

    single = quantile_lift(
        [_row(0.5, label_atr=1.0, r_net=0.2)],
        "poc_pos",
        quantiles=5,
    )
    assert single.n == 1
    assert len(single.buckets) == 1
    assert single.buckets[0].n == 1
    assert single.spread_label_atr is None


def test_quantile_lift_rejects_bad_quantiles() -> None:
    with pytest.raises(ValueError):
        quantile_lift(_two_bucket_rows(), "poc_pos", quantiles=1)


def test_feature_summary_reports_distribution_and_confounder_correlation() -> None:
    rows = [
        _row(float(i), label_atr=0.0, r_net=0.0, segment_bars=i + 1)
        for i in range(6)
    ]

    summary = feature_summary(rows, "poc_pos")

    assert summary.n == 6
    assert summary.mean == pytest.approx(2.5)
    assert summary.minimum == pytest.approx(0.0)
    assert summary.median == pytest.approx(2.5)
    assert summary.maximum == pytest.approx(5.0)
    assert summary.corr_segment_bars == pytest.approx(1.0)
    assert summary.corr_atr_pct is None


def test_cluster_bootstrap_spread_is_deterministic_and_handles_disabled() -> None:
    rows = _two_bucket_rows()

    first = cluster_bootstrap_spread(
        rows, "poc_pos", quantiles=2, draws=40, seed=3
    )
    second = cluster_bootstrap_spread(
        rows, "poc_pos", quantiles=2, draws=40, seed=3
    )
    assert first == second
    assert isinstance(first, SpreadCi)
    assert first.label_low == pytest.approx(2.0)
    assert first.label_high == pytest.approx(2.0)
    assert first.r_low == pytest.approx(0.2)
    assert first.r_high == pytest.approx(0.2)

    disabled = cluster_bootstrap_spread(
        rows, "poc_pos", quantiles=2, draws=0, seed=3
    )
    assert disabled == SpreadCi(None, None, None, None)


def test_probe_symbol_aligns_features_with_episodes_and_is_deterministic() -> None:
    frame = _frame(600)

    probe = probe_symbol("TESTUSDT", frame, interval="4h", seed=5)

    assert probe.rows == 600
    assert probe.first_time == int(frame["time"].iloc[0])
    assert probe.last_time == int(frame["time"].iloc[-1])
    assert probe.resolved > 0
    assert probe.features, "夹具必须产生至少一笔带筹码的已确认 Episode"
    assert len(probe.features) <= probe.resolved
    for row in probe.features:
        assert row.symbol == "TESTUSDT"
        assert 0.0 <= row.poc_pos <= 1.0
        assert 0.0 <= row.avg_cost_pos <= 1.0
        assert 0.0 <= row.chips_above_entry <= 1.0
        assert 0.0 <= row.random_level_pos <= 1.0
        assert row.atr_pct > 0.0
        assert row.segment_bars > 0

    again = probe_symbol("TESTUSDT", frame, interval="4h", seed=5)
    assert [
        (row.episode_id, row.confirm_time, row.random_level_pos)
        for row in probe.features
    ] == [
        (row.episode_id, row.confirm_time, row.random_level_pos)
        for row in again.features
    ]


def test_probe_symbol_empty_frame_returns_empty_probe() -> None:
    probe = probe_symbol("TESTUSDT", _frame(0), interval="4h")

    assert probe.rows == 0
    assert probe.episodes == 0
    assert probe.resolved == 0
    assert probe.features == ()


def test_render_text_contains_distribution_lift_and_placebo_sections() -> None:
    probe = probe_symbol("TESTUSDT", _frame(600), interval="4h", seed=5)

    text = render_text(
        [probe],
        market=Market.USDM,
        interval="4h",
        quantiles=3,
        bootstrap_draws=20,
        seed=1,
    )

    for token in (
        "探索性",
        "TESTUSDT",
        "基线",
        "特征分布",
        "分位 lift",
        "PLACEBO",
        "POC位置",
        "同笔",
        "不写 evidence",
    ):
        assert token in text


def test_probe_symbol_computes_permuted_peak_share_deterministically() -> None:
    frame = _frame(600)

    probe = probe_symbol("TESTUSDT", frame, interval="4h", seed=5)
    again = probe_symbol("TESTUSDT", frame, interval="4h", seed=5)

    assert probe.features, "夹具必须产生带筹码特征的 Episode"
    for row in probe.features:
        assert 0.0 <= row.placebo_peak_share <= 1.0
    assert [
        (row.episode_id, row.placebo_peak_share) for row in probe.features
    ] == [
        (row.episode_id, row.placebo_peak_share) for row in again.features
    ]
    assert any(
        row.placebo_peak_share != row.top_peak_share
        for row in probe.features
    )


def _focus_rows() -> list[LegFeatureRow]:
    rows: list[LegFeatureRow] = []
    for month in range(2):
        for i in range(2):
            day = month * 31 + i
            low_time = _JAN_2024 + day * _ONE_DAY
            high_time = low_time + 2 * _ONE_DAY
            rows.append(
                replace(
                    _row(0.2, label_atr=-1.0, r_net=-0.1, confirm_time=low_time),
                    top_peak_share=0.2,
                    peak_count=1,
                )
            )
            rows.append(
                replace(
                    _row(0.8, label_atr=1.0, r_net=0.1, confirm_time=high_time),
                    top_peak_share=0.9,
                    peak_count=2,
                )
            )
    return rows


def test_threshold_lift_compares_high_and_low_with_bootstrap() -> None:
    rows = _focus_rows()

    high = threshold_lift(
        rows, "top_peak_share", 0.7, draws=40, seed=2
    )

    assert high.n_high == 4
    assert high.n_low == 4
    assert high.high_label_atr == pytest.approx(1.0)
    assert high.low_label_atr == pytest.approx(-1.0)
    assert high.label_diff == pytest.approx(2.0)
    assert high.label_low == pytest.approx(2.0)
    assert high.label_high == pytest.approx(2.0)
    assert high.r_diff == pytest.approx(0.2)
    assert high.r_low == pytest.approx(0.2)
    assert high.r_high == pytest.approx(0.2)

    empty = threshold_lift(rows, "top_peak_share", 0.99, draws=10, seed=2)
    assert empty.n_high == 0
    assert empty.n_low == 8
    assert empty.label_diff is None
    assert empty.label_low is None
    assert empty.r_high is None


def test_subgroup_spreads_splits_by_dimension_and_rejects_unknown() -> None:
    rows: list[LegFeatureRow] = []
    setups = (
        ("AAA", 1, "vol_low/above", _JAN_2024),
        ("BBB", -1, "vol_high/below", _JAN_2024 + 366 * _ONE_DAY),
    )
    for symbol, direction, regime, start in setups:
        for i in range(4):
            is_high = i >= 2
            base = _row(
                0.8 if is_high else 0.2,
                label_atr=1.0 if is_high else -1.0,
                r_net=0.1 if is_high else -0.1,
                confirm_time=start + i * _ONE_DAY,
            )
            rows.append(
                replace(
                    base,
                    symbol=symbol,
                    direction=direction,
                    regime=regime,
                    top_peak_share=0.9 if is_high else 0.2,
                )
            )

    by_direction = subgroup_spreads(
        rows, "top_peak_share", group_by="direction", quantiles=2
    )
    assert [item.group for item in by_direction] == ["做多", "做空"]
    assert [item.n for item in by_direction] == [4, 4]
    for item in by_direction:
        assert item.spread_label_atr == pytest.approx(2.0)
        assert item.spread_r_net == pytest.approx(0.2)

    by_year = subgroup_spreads(
        rows, "top_peak_share", group_by="year", quantiles=2
    )
    assert [item.group for item in by_year] == ["2024", "2025"]

    by_symbol = subgroup_spreads(
        rows, "top_peak_share", group_by="symbol", quantiles=2
    )
    assert [item.group for item in by_symbol] == ["AAA", "BBB"]

    by_regime = subgroup_spreads(
        rows, "top_peak_share", group_by="regime", quantiles=2
    )
    assert [item.group for item in by_regime] == [
        "vol_high/below",
        "vol_low/above",
    ]

    with pytest.raises(ValueError):
        subgroup_spreads(rows, "top_peak_share", group_by="unknown")


def test_controlled_difference_adjusts_for_peak_count_confounding() -> None:
    rows: list[LegFeatureRow] = []
    for month in range(2):
        for i in range(40):
            jitter = (month * 31 + i % 20) * _ONE_DAY
            high = i >= 30
            rows.append(
                replace(
                    _row(
                        0.5,
                        label_atr=0.0,
                        r_net=0.0,
                        confirm_time=_JAN_2024 + jitter,
                    ),
                    top_peak_share=0.8 if high else 0.2,
                    peak_count=1,
                )
            )
        for i in range(40):
            jitter = (month * 31 + i % 20) * _ONE_DAY
            high = i >= 10
            rows.append(
                replace(
                    _row(
                        0.5,
                        label_atr=1.0,
                        r_net=0.1,
                        confirm_time=_JAN_2024 + jitter,
                    ),
                    top_peak_share=0.8 if high else 0.2,
                    peak_count=3,
                )
            )

    result = controlled_difference(
        rows,
        "top_peak_share",
        0.7,
        draws=20,
        seed=3,
    )

    assert result.n == 160
    assert result.n_high == 80
    assert result.n_low == 80
    assert result.raw_label_diff == pytest.approx(0.5)
    assert result.raw_r_diff == pytest.approx(0.05)
    assert result.adj_label_diff is not None
    assert result.adj_label_diff == pytest.approx(0.0, abs=1e-6)
    assert result.adj_r_diff is not None
    assert result.adj_r_diff == pytest.approx(0.0, abs=1e-6)
    assert result.adj_label_low == pytest.approx(0.0, abs=1e-6)
    assert result.adj_label_high == pytest.approx(0.0, abs=1e-6)


def test_render_focus_text_contains_robustness_sections() -> None:
    probe = probe_symbol("TESTUSDT", _frame(600), interval="4h", seed=5)

    text = render_focus_text(
        [probe],
        market=Market.USDM,
        interval="4h",
        quantiles=3,
        bootstrap_draws=20,
        seed=1,
    )

    for token in (
        "探索性",
        "定向稳健性",
        "主峰占比",
        "分样本稳健性",
        "阈值化复核",
        "控制混淆量",
        "PLACEBO-置换峰占比",
        "POC位置",
        "POC位置复核",
        "不写 evidence",
    ):
        assert token in text

    empty = render_focus_text(
        [],
        market=Market.USDM,
        interval="4h",
        quantiles=3,
        bootstrap_draws=10,
        seed=1,
    )
    assert "n=0" in empty