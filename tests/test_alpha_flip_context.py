from __future__ import annotations

import itertools
import math
from dataclasses import asdict
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.divergence import (
    DivergenceEvent,
    DivergenceKind,
    DivergenceRole,
)
from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.evaluation.alpha_breakout_structure import (
    StructureSpec,
)
from chart_pattern_recognition.evaluation.alpha_flip_context import (
    CATEGORICAL_FEATURES,
    DEFAULT_CONTEXT_SPEC,
    NUMERIC_FEATURES,
    Bin,
    ContextSpec,
    DivergenceIndex,
    FlipFeatures,
    FlipSample,
    analyze,
    auc,
    auc_p_value,
    best_bin_holdout,
    bh_fdr,
    build_samples,
    categorical_bins,
    flip_r,
    macd_series,
    obv_series,
    quintile_bins,
    year_bins,
)

_TEST_SPEC = ContextSpec(
    atr_period=8,
    macd_fast=4,
    macd_slow=8,
    macd_signal=4,
    mfi_period=8,
    ema_trend=20,
    short_window=5,
    long_window=10,
    volatility_window=20,
    divergence_lookback=10,
    structure=StructureSpec(
        lookback=5, atr_period=8, short_window=3, long_window=6
    ),
)


def _sine_frame(bars: int = 800, period: float = 40.0) -> pd.DataFrame:
    """可产生多次 AlphaTrend 翻转的正弦行情。"""
    index = np.arange(bars, dtype=np.float64)
    close = 100.0 + 5.0 * np.sin(2.0 * math.pi * index / period)
    return pd.DataFrame(
        {
            "time": (index.astype(np.int64) + 1) * 300,
            "open": close,
            "high": close + 0.6,
            "low": close - 0.6,
            "close": close,
            "volume": 100.0 + 30.0 * np.cos(2.0 * math.pi * index / period),
        }
    )


def _features(
    *,
    macd_line_atr: float = 0.0,
    macd_hist_atr: float = 0.0,
    macd_divergence: str = "none",
    mfi_divergence: str = "none",
) -> FlipFeatures:
    return FlipFeatures(
        macd_line_atr=macd_line_atr,
        macd_hist_atr=macd_hist_atr,
        macd_hist_slope_atr=0.0,
        macd_cross_age=1.0,
        trend_align=1.0,
        macd_line_align=1.0,
        macd_hist_align=1.0,
        mfi_signed=0.0,
        mfi_align=1.0,
        vol_ratio=1.0,
        vol_z=0.0,
        obv_slope=0.0,
        atr_pct_rank=0.5,
        breakout_margin_atr=0.0,
        range_pos=0.5,
        range_width_atr=2.0,
        compression=0.5,
        structure_align=0.0,
        mfi_divergence=mfi_divergence,
        macd_divergence=macd_divergence,
    )


def _sample(
    net: float,
    *,
    macd_line_atr: float = 0.0,
    mfi_divergence: str = "none",
    entry_time: int = 0,
) -> FlipSample:
    return FlipSample(
        symbol="BTCUSDT",
        entry_index=600,
        exit_index=620,
        entry_time=entry_time,
        direction=1,
        bars=20,
        entry_price=100.0,
        atr=1.0,
        r_gross=net + 0.0014,
        r_net=net,
        features=_features(
            macd_line_atr=macd_line_atr, mfi_divergence=mfi_divergence
        ),
    )


def _divergence_event(
    *,
    kind: DivergenceKind,
    direction: int,
    confirm_index: int,
) -> DivergenceEvent:
    return DivergenceEvent(
        kind=kind,
        role=DivergenceRole.PRIMARY,
        direction=direction,
        pivot_kind=PivotKind.LOW,
        price_label=PivotLabel.HL,
        first_index=confirm_index - 10,
        first_price=100.0,
        first_osc=20.0,
        second_index=confirm_index - 2,
        second_price=101.0,
        second_osc=30.0,
        confirm_index=confirm_index,
        atr=1.0,
    )


# ---------------------------------------------------------------- 指标算术


def test_macd_flat_price_has_zero_line_and_histogram() -> None:
    close = np.full(80, 100.0)

    line, signal, histogram = macd_series(close, fast=4, slow=8, signal=4)

    valid = np.isfinite(histogram)
    assert valid.sum() > 0
    assert np.allclose(line[valid], 0.0), "横盘价格 MACD 线应为 0"
    assert np.allclose(signal[valid], 0.0), "横盘价格信号线应为 0"
    assert np.allclose(histogram[valid], 0.0), "横盘价格柱状图应为 0"


def test_macd_histogram_positive_when_price_accelerates_up() -> None:
    close = np.concatenate([np.full(40, 100.0), np.linspace(101.0, 130.0, 40)])

    _, _, histogram = macd_series(close, fast=4, slow=8, signal=4)

    assert np.isfinite(histogram[-1])
    assert histogram[-1] > 0.0, "上涨加速时柱状图应为正"


def test_obv_accumulates_signed_volume() -> None:
    close = np.array([10.0, 11.0, 10.0, 11.0, 11.0])
    volume = np.array([10.0, 10.0, 10.0, 10.0, 10.0])

    values = obv_series(close, volume)

    assert values.tolist() == pytest.approx([0.0, 10.0, 0.0, 10.0, 10.0])


def test_flip_r_subtracts_round_trip_cost_in_atr_units() -> None:
    gross, net = flip_r(direction=1, entry_price=100.0, exit_price=110.0, atr=10.0, cost=0.0014)

    assert gross == pytest.approx(1.0)
    assert net == pytest.approx(1.0 - 0.014), "成本按入场价 / ATR 折算"


def test_flip_r_short_direction_is_mirrored() -> None:
    gross, net = flip_r(direction=-1, entry_price=100.0, exit_price=90.0, atr=10.0, cost=0.0)

    assert gross == pytest.approx(1.0), "做空价格下跌应获得正 R"
    assert net == pytest.approx(1.0)


# ---------------------------------------------------------------- 背离取用


def test_divergence_index_returns_last_confirmed_event_within_lookback() -> None:
    index = DivergenceIndex.from_events(
        (
            _divergence_event(
                kind=DivergenceKind.REGULAR, direction=1, confirm_index=100
            ),
            _divergence_event(
                kind=DivergenceKind.HIDDEN, direction=-1, confirm_index=120
            ),
        )
    )

    assert index.label(110, direction=1, lookback=50) == "regular_aligned"
    assert index.label(125, direction=1, lookback=50) == "hidden_opposite"
    assert index.label(125, direction=-1, lookback=50) == "hidden_aligned"
    assert index.label(200, direction=1, lookback=50) == "none", "超出回看窗口应视为无背离"
    assert index.label(90, direction=1, lookback=50) == "none", "确认前不可见"


def test_divergence_index_empty_returns_none_label() -> None:
    assert DivergenceIndex.from_events(()).label(500, direction=1, lookback=100) == "none"


# ---------------------------------------------------------------- 因果特征


def test_build_samples_produces_non_overlapping_flip_trades() -> None:
    frame = _sine_frame()

    samples = build_samples(frame, "BTCUSDT", _TEST_SPEC)

    assert len(samples) > 10, "正弦行情应产生多次翻转"
    assert {sample.direction for sample in samples} == {1, -1}
    for left, right in itertools.pairwise(samples):
        assert left.exit_index == right.entry_index, "翻转策略平仓与下一次入场必须同一根"
        assert left.entry_index < left.exit_index
    for sample in samples:
        expected_net = sample.r_gross - _TEST_SPEC.cost * sample.entry_price / sample.atr
        assert sample.r_net == pytest.approx(expected_net)


def test_flip_features_are_not_contaminated_by_future_bars() -> None:
    frame = _sine_frame()
    samples = build_samples(frame, "BTCUSDT", _TEST_SPEC)
    target = samples[0]

    mutated = frame.copy()
    cutoff = target.entry_index + 10
    mutated.loc[cutoff:, ["open", "high", "low", "close"]] *= 3.0
    mutated.loc[cutoff:, "volume"] *= 5.0
    rebuilt = build_samples(mutated, "BTCUSDT", _TEST_SPEC)
    same = [sample for sample in rebuilt if sample.entry_index == target.entry_index]

    assert same, "同一入场根应仍存在"
    before = asdict(target.features)
    after = asdict(same[0].features)
    for name, value in before.items():
        other = after[name]
        if isinstance(value, float) and isinstance(other, float):
            assert (value == other) or (math.isnan(value) and math.isnan(other)), (
                f"{name} 被未来数据污染"
            )
        else:
            assert value == other, f"{name} 被未来数据污染"


def test_insufficient_history_returns_no_samples() -> None:
    frame = _sine_frame(bars=40)

    assert build_samples(frame, "BTCUSDT", _TEST_SPEC) == []


def test_default_spec_requires_long_warmup() -> None:
    assert DEFAULT_CONTEXT_SPEC.min_index >= 501, "ATR 分位窗口 500 根必须走完"
    assert "mfi_divergence" in CATEGORICAL_FEATURES
    assert "macd_line_atr" in NUMERIC_FEATURES


# ---------------------------------------------------------------- 分层统计


def test_quintile_bins_cover_all_samples_once() -> None:
    samples = [_sample(net=float(value), macd_line_atr=float(value)) for value in range(10)]

    bins = quintile_bins(samples, "macd_line_atr")

    assert len(bins) == 5
    assert sum(item.n for item in bins) == 10, "每笔样本必须恰好落入一个分箱"
    assert bins[0].mean_net < bins[-1].mean_net, "特征值越大净收益越高"


def test_quintile_bins_place_nan_in_separate_bucket() -> None:
    samples = [
        _sample(net=0.1, macd_line_atr=float(value)) for value in range(10)
    ] + [_sample(net=-0.2, macd_line_atr=float("nan"))]

    bins = quintile_bins(samples, "macd_line_atr")

    assert bins[-1].label == "缺失"
    assert bins[-1].n == 1
    assert sum(item.n for item in bins) == 11


def test_categorical_bins_group_by_label() -> None:
    samples = [
        _sample(net=1.0, mfi_divergence="regular_aligned"),
        _sample(net=0.5, mfi_divergence="regular_aligned"),
        _sample(net=-0.5, mfi_divergence="none"),
    ]

    bins = categorical_bins(samples, "mfi_divergence")
    by_label = {item.label: item for item in bins}

    assert by_label["regular_aligned"].n == 2
    assert by_label["regular_aligned"].mean_net == pytest.approx(0.75)
    assert by_label["none"].win_rate == pytest.approx(0.0)


def test_auc_perfect_and_reversed_separation() -> None:
    winners = np.array([3.0, 4.0, 5.0])
    losers = np.array([0.0, 1.0, 2.0])

    assert auc(winners, losers) == pytest.approx(1.0)
    assert auc(losers, winners) == pytest.approx(0.0)
    assert auc(np.array([1.0, 1.0]), np.array([1.0, 1.0])) == pytest.approx(0.5)


def test_auc_p_value_is_small_for_strong_separation() -> None:
    winners = np.arange(100.0, 200.0)
    losers = np.arange(0.0, 100.0)

    assert auc_p_value(auc(winners, losers), len(winners), len(losers)) < 0.001
    assert auc_p_value(0.5, 100, 100) == pytest.approx(1.0)


def test_bh_fdr_preserves_order_and_is_monotone() -> None:
    adjusted = bh_fdr([0.01, 0.04, 0.03, 0.5])

    assert adjusted[0] == pytest.approx(0.04)
    assert adjusted[1] == pytest.approx(0.04 * 4 / 3), "BH 校正后应 ≤ 0.0533"
    assert adjusted[2] == pytest.approx(0.04 * 4 / 3)
    assert adjusted[3] == pytest.approx(0.5)


def test_best_bin_holdout_selects_training_winner_and_replays_on_holdout() -> None:
    train = [
        _sample(
            net=float(value),
            macd_line_atr=float(value),
            entry_time=value,
        )
        for value in range(10)
    ]
    holdout = [
        _sample(
            net=100.0 + float(value),
            macd_line_atr=10.0 + float(value),
            entry_time=100 + value,
        )
        for value in range(10)
    ]

    outcome = best_bin_holdout(
        train + holdout, "macd_line_atr", split_time=50, min_samples=5, min_bin=2
    )

    assert outcome is not None
    best, held = outcome
    assert best.n >= 2
    assert best.mean_net == pytest.approx(8.5), "训练段最优箱应为最高的两笔"
    assert held.n == 10, "训练上界之外的值仍归入最高箱"
    assert held.mean_net == pytest.approx(104.5)


def test_best_bin_holdout_returns_none_when_train_too_small() -> None:
    samples = [
        _sample(net=0.1, macd_line_atr=float(value), entry_time=value)
        for value in range(5)
    ]

    assert best_bin_holdout(samples, "macd_line_atr", split_time=3) is None


def test_bin_win_rate_uses_net_positive() -> None:
    bin_ = Bin(label="x", n=3, win_rate=2 / 3, mean_gross=0.0, mean_net=0.1, median_net=0.2)

    assert bin_.n == 3
    assert 0.0 <= bin_.win_rate <= 1.0


def test_analyze_splits_samples_by_year() -> None:
    def stamp(year: int) -> int:
        return int(datetime(year, 6, 1, tzinfo=UTC).timestamp())

    samples = [
        _sample(0.2, entry_time=stamp(2024)),
        _sample(-0.1, entry_time=stamp(2024) + 1),
        _sample(0.3, entry_time=stamp(2025)),
    ]

    report = analyze(samples, market="usdm", interval="4h")

    by_year = {item.label: item for item in report.by_year}
    assert set(by_year) == {"2024", "2025"}
    assert by_year["2024"].n == 2
    assert by_year["2024"].mean_net == pytest.approx(0.05)
    assert by_year["2025"].n == 1


def test_year_bins_split_numeric_feature_at_yearly_median() -> None:
    year_2024 = int(datetime(2024, 6, 1, tzinfo=UTC).timestamp())
    year_2025 = int(datetime(2025, 6, 1, tzinfo=UTC).timestamp())
    samples = [
        _sample(float(value), macd_line_atr=float(value), entry_time=year_2024 + value)
        for value in range(10)
    ] + [
        _sample(
            -float(value), macd_line_atr=float(value), entry_time=year_2025 + value
        )
        for value in range(10)
    ]

    rows = year_bins(samples, "macd_line_atr", numeric_median_split=True, min_bin=2)
    by_key = {(row.year, row.label): row for row in rows}

    assert by_key[(2024, "高")].mean_net > by_key[(2024, "低")].mean_net
    assert by_key[(2024, "高")].mean_net == pytest.approx(7.0)
    assert by_key[(2024, "低")].mean_net == pytest.approx(2.0)
    assert by_key[(2025, "高")].mean_net == pytest.approx(-7.0)


def test_year_bins_group_categorical_labels_per_year() -> None:
    samples = [
        _sample(1.0, mfi_divergence="regular_aligned", entry_time=1000),
        _sample(1.0, mfi_divergence="regular_aligned", entry_time=1001),
        _sample(-1.0, mfi_divergence="none", entry_time=1002),
        _sample(-1.0, mfi_divergence="none", entry_time=1003),
    ]

    rows = year_bins(samples, "mfi_divergence", min_bin=2)
    by_label = {row.label: row for row in rows}

    assert by_label["regular_aligned"].mean_net == pytest.approx(1.0)
    assert by_label["none"].mean_net == pytest.approx(-1.0)
