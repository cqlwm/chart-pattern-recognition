"""MSF 结构突破事件表：分组、主判据、分桶与渲染。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation.msf_break_report import (
    BreakGroup,
    Comparison,
    Criterion,
    PrimaryResult,
    Report,
    Stratum,
    bucket_break_distance,
    bucket_overlap,
    bucket_since_known,
    classify_group,
    drop_top5_mean,
    primary_verdict,
    render_markdown,
)


def test_classify_group_trend_range_counter() -> None:
    assert classify_group(1, 1) is BreakGroup.TREND
    assert classify_group(-1, -1) is BreakGroup.TREND
    assert classify_group(-1, 1) is BreakGroup.COUNTER
    assert classify_group(1, -1) is BreakGroup.COUNTER
    assert classify_group(1, 0) is BreakGroup.RANGE
    assert classify_group(-1, 0) is BreakGroup.RANGE


def test_classify_group_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="direction"):
        classify_group(0, 1)
    with pytest.raises(ValueError, match="bias"):
        classify_group(1, 2)


def test_bucket_helpers_are_left_closed() -> None:
    assert bucket_break_distance(0.24) == "<0.25"
    assert bucket_break_distance(0.25) == "0.25-0.75"
    assert bucket_break_distance(0.75) == ">=0.75"
    assert bucket_since_known(2) == "<=2"
    assert bucket_since_known(3) == "3-10"
    assert bucket_since_known(10) == "3-10"
    assert bucket_since_known(11) == ">10"
    assert bucket_overlap(0.24) == "<0.25"
    assert bucket_overlap(0.25) == "0.25-0.5"
    assert bucket_overlap(0.5) == "0.5-0.75"
    assert bucket_overlap(0.75) == ">=0.75"


def _verdict(
    *,
    n: int = 300,
    block_low: float = 0.010,
    excess_low: float = 0.010,
    discovery_mean: float = 0.100,
    validation_mean: float = 0.050,
    drop_top5_mean: float = 0.020,
    positive_symbols: int = 6,
) -> PrimaryResult:
    return primary_verdict(
        n=n,
        block_low=block_low,
        excess_low=excess_low,
        discovery_mean=discovery_mean,
        validation_mean=validation_mean,
        drop_top5_mean=drop_top5_mean,
        positive_symbols=positive_symbols,
    )


def test_primary_verdict_passes_only_when_all_gates_pass() -> None:
    result = _verdict()

    assert result.passed is True
    assert len(result.criteria) == 7
    assert all(item.passed for item in result.criteria)


def test_primary_verdict_fails_the_matching_gate() -> None:
    cases: tuple[tuple[PrimaryResult, str], ...] = (
        (_verdict(n=99), "n>=100"),
        (_verdict(block_low=-0.001), "block CI"),
        (_verdict(excess_low=-0.001), "excess vs random"),
        (_verdict(discovery_mean=-0.001), "discovery"),
        (_verdict(validation_mean=0.0), "validation"),
        (_verdict(drop_top5_mean=-0.001), "drop top 5"),
        (_verdict(positive_symbols=4), "symbol breadth"),
    )

    for result, failed_name in cases:
        assert result.passed is False, failed_name
        failed = {item.name for item in result.criteria if not item.passed}
        assert failed == {failed_name}


def test_drop_top5_mean_removes_largest_wins() -> None:
    assert drop_top5_mean([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]) == pytest.approx(3.0)
    assert drop_top5_mean([1.0, 2.0, 3.0, 4.0, 5.0]) == 0.0
    assert drop_top5_mean([]) == 0.0


def _comparison() -> Comparison:
    return Comparison(
        interval="4h",
        group=BreakGroup.TREND,
        n=120,
        actual=0.100,
        actual_block_low=0.020,
        actual_block_high=0.180,
        win_rate=0.520,
        random=0.000,
        random_n=600,
        excess_random=0.100,
        excess_random_low=0.010,
        excess_random_high=0.190,
        flip=-0.050,
        flip_n=400,
        excess_flip=0.150,
        excess_flip_low=0.040,
        excess_flip_high=0.260,
    )


def _report() -> Report:
    return Report(
        comparisons=(_comparison(),),
        strata=(
            Stratum(
                interval="4h",
                group=BreakGroup.TREND,
                dimension="half",
                bucket="2023-2026",
                n=60,
                mean=0.080,
            ),
            Stratum(
                interval="4h",
                group=BreakGroup.TREND,
                dimension="symbol",
                bucket="BTCUSDT",
                n=30,
                mean=0.050,
            ),
        ),
        primary=PrimaryResult(
            passed=True,
            criteria=(
                Criterion(name="n>=100", passed=True, detail="n=120"),
                Criterion(name="block CI", passed=True, detail="low=+0.020"),
            ),
        ),
        generated_at="2026-12-06T00:00:00+00:00",
    )


def test_render_markdown_contains_verdict_and_tables() -> None:
    text = render_markdown(_report())

    assert "MSF 三笔结构突破事件表" in text
    assert "主假设判据" in text
    assert "通过" in text
    assert "4h" in text
    assert "trend" in text
    assert "分半" in text
    assert "分品种" in text
    assert "分层" in text
    assert "099fd21d4604bfa3" in text
