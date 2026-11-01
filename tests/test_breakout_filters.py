"""突破回抽过滤器扫描：分箱、PASS 门槛与输出。"""

from __future__ import annotations

from chart_pattern_recognition.evaluation.breakout_filters import (
    FilterSample,
    bucket_label,
    build_report,
    cell_for,
    render_markdown,
)
from chart_pattern_recognition.evaluation.trend_breakout_retest import BreakoutEvent


def _sample(
    value: float,
    *,
    r_net: float = 1.0,
    cost: float = 0.1,
    entry_time: int = 0,
) -> FilterSample:
    event = BreakoutEvent(
        symbol="BTCUSDT",
        direction=1,
        breakout_index=10,
        retest_index=12,
        level=100.0,
        entry=101.0,
        structural_stop=99.5,
        atr=2.0,
        risk_atr=0.75,
        width_atr=value,
        trend_atr=2.5,
        slope_atr=0.8,
        retest_depth_atr=0.2,
        retest_bars=3,
        vol_ratio=1.0,
    )
    return FilterSample(
        event=event,
        entry_time=entry_time,
        r_net=r_net,
        cost_r=cost,
        win=r_net > 0.0,
    )


def test_bucket_bounds_and_labels() -> None:
    assert bucket_label("width", 2.0, ((1.5, 2.5), (2.5, 3.5))) == "width=[1.5,2.5)"
    assert bucket_label("width", 3.0, ((1.5, 2.5), (2.5, 3.5))) == "width=[2.5,3.5)"
    assert bucket_label("width", float("nan"), ((1.5, 2.5),)) == "width=na"


def test_cell_passes_only_with_enough_samples_and_positive_splits() -> None:
    samples = [_sample(2.0, entry_time=index) for index in range(120)]
    cell = cell_for("width", "width=[1.5,2.5)", samples)

    assert cell.n == 120
    assert cell.passed
    assert cell.edge is not None and cell.edge > 0.0
    assert cell.train_mean is not None and cell.train_mean > 0.0
    assert cell.holdout_mean is not None and cell.holdout_mean > 0.0


def test_cell_does_not_pass_when_small_or_losing() -> None:
    small = [_sample(2.0, entry_time=index) for index in range(20)]
    losing = [_sample(2.0, r_net=-1.0, entry_time=index) for index in range(120)]

    assert not cell_for("width", "small", small).passed
    assert not cell_for("width", "losing", losing).passed


def test_build_report_has_base_and_all_dimensions() -> None:
    samples = [_sample(2.0, entry_time=index) for index in range(120)]
    report = build_report(samples)

    assert report.base.n == 120
    assert "width" in report.groups
    assert "direction" in report.groups
    assert "width×trend" in report.groups


def test_render_contains_pass_section_and_caveat() -> None:
    report = build_report([_sample(2.0, entry_time=index) for index in range(120)])
    text = render_markdown(report, "2026-10-31 00:00 UTC")

    assert "通过筛选" in text
    assert "选择偏差" in text
