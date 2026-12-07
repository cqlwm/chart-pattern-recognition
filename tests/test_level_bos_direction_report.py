"""4h level BOS 多空方向审计的单元测试。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation.level_bos_direction_report import (
    DirectionState,
    DirectionStats,
    Sample,
    direction_criteria,
    direction_diff,
    direction_stats,
    make_verdict,
    render_markdown,
)
from chart_pattern_recognition.evaluation.msf_break_report import Criterion


def _sample(
    *,
    symbol: str = "BTCUSDT",
    year: int = 2024,
    direction: int = 1,
    bucket: str = "<0.5",
    time: int = 0,
    r: float = 0.0,
) -> Sample:
    return Sample(
        symbol=symbol,
        year=year,
        direction=direction,
        break_bucket=bucket,
        time=time,
        r=r,
    )


def test_direction_stats_filters_by_direction() -> None:
    samples = [
        _sample(direction=1, r=1.0),
        _sample(direction=1, r=3.0),
        _sample(direction=-1, r=-9.0),
    ]

    stats = direction_stats(samples, 1, n_boot=50, seed=1)

    assert stats.n == 2
    assert stats.mean == pytest.approx(2.0)
    assert stats.median == pytest.approx(2.0)


def test_direction_stats_bootstrap_interval_contains_mean() -> None:
    samples = [_sample(r=float(index % 5)) for index in range(80)]

    stats = direction_stats(samples, 1, n_boot=200, seed=7)

    assert stats.low <= stats.mean <= stats.high
    assert 0.0 <= stats.p_value <= 1.0


def test_direction_stats_drop_top5_removes_best_trades() -> None:
    samples = [_sample(r=float(index)) for index in range(10)]

    stats = direction_stats(samples, 1, n_boot=50, seed=1)

    assert stats.mean == pytest.approx(4.5)
    assert stats.drop_top5_mean == pytest.approx(2.0)
    assert stats.top5_share == pytest.approx((9 + 8 + 7 + 6 + 5) / 45)


def test_direction_criteria_requires_breadth_and_both_halves() -> None:
    samples: list[Sample] = []
    for index in range(8):
        samples.append(_sample(symbol=f"S{index}", year=2024, r=1.0))
        samples.append(_sample(symbol=f"S{index}", year=2019, r=1.0))
    stats = direction_stats(samples, 1, n_boot=50, seed=1)

    checks = direction_criteria(samples, stats, min_n=8, min_symbol_n=1, breadth=5)
    by_name = {check.name: check for check in checks}

    assert by_name["n>=8"].passed
    assert by_name["mean>0"].passed
    assert by_name["both halves>0"].passed
    assert by_name["breadth>=5"].passed
    assert by_name["drop top5>0"].passed


def test_direction_criteria_fails_when_breadth_short() -> None:
    samples: list[Sample] = []
    for index in range(8):
        samples.append(_sample(symbol=f"S{index}", year=2024, r=1.0 if index < 4 else -1.0))
    stats = direction_stats(samples, 1, n_boot=50, seed=1)

    checks = direction_criteria(samples, stats, min_n=8, min_symbol_n=1, breadth=5)
    by_name = {check.name: check for check in checks}

    assert not by_name["breadth>=5"].passed


def test_verdict_long_supported_when_all_long_checks_pass() -> None:
    long_checks = (Criterion("n>=200", True, "n=316"),)
    short_checks = (Criterion("n>=200", True, "n=270"),)
    long_stats = DirectionStats(1, 316, 0.2, 0.1, 0.5, 0.05, 0.35, 0.01, 0.15, 0.6)
    short_stats = DirectionStats(-1, 270, 0.3, 0.2, 0.5, 0.1, 0.5, 0.02, 0.2, 0.6)

    verdict = make_verdict(long_stats, short_stats, long_checks, short_checks)

    assert verdict.state is DirectionState.LONG_SUPPORTED


def test_verdict_short_only_when_long_fails() -> None:
    long_checks = (Criterion("mean>0", False, "0.020"),)
    short_checks = (Criterion("n>=200", True, "n=270"),)
    long_stats = DirectionStats(1, 316, 0.02, 0.0, 0.5, -0.1, 0.14, 0.4, -0.02, 0.6)
    short_stats = DirectionStats(-1, 270, 0.3, 0.2, 0.5, 0.1, 0.5, 0.02, 0.2, 0.6)

    verdict = make_verdict(long_stats, short_stats, long_checks, short_checks)

    assert verdict.state is DirectionState.SHORT_ONLY


def test_verdict_no_edge_when_both_upper_bounds_negative() -> None:
    long_checks = (Criterion("mean>0", False, "-0.200"),)
    short_checks = (Criterion("mean>0", False, "-0.150"),)
    long_stats = DirectionStats(1, 316, -0.2, -0.1, 0.4, -0.4, -0.05, 0.99, -0.3, 0.6)
    short_stats = DirectionStats(-1, 120, -0.15, -0.1, 0.4, -0.4, -0.02, 0.98, -0.25, 0.6)

    verdict = make_verdict(long_stats, short_stats, long_checks, short_checks)

    assert verdict.state is DirectionState.NO_EDGE


def test_direction_diff_permutation_keeps_null_when_no_shift() -> None:
    samples: list[Sample] = []
    for block in range(30):
        for index, direction in enumerate((1, -1, 1, -1)):
            samples.append(
                _sample(
                    symbol=f"S{block % 4}",
                    year=2024,
                    direction=direction,
                    time=block * 4 + index,
                    r=float(1 if index in (1, 2) else 0),
                )
            )

    result = direction_diff(samples, n_perm=500, seed=7)

    assert result.diff == pytest.approx(0.0)
    assert result.p_value > 0.2


def test_direction_diff_permutation_detects_shift() -> None:
    samples: list[Sample] = []
    for block in range(20):
        for index, direction in enumerate((1, 1, -1, -1)):
            samples.append(
                _sample(
                    symbol=f"S{block % 4}",
                    year=2024,
                    direction=direction,
                    time=block * 4 + index,
                    r=1.0 if direction == 1 else 0.0,
                )
            )

    result = direction_diff(samples, n_perm=500, seed=7)

    assert result.diff == pytest.approx(1.0)
    assert result.p_value < 0.05


def test_render_markdown_contains_verdict_and_sections() -> None:
    from chart_pattern_recognition.evaluation.level_bos_direction_report import (
        DirectionReport,
        DirectionRow,
    )

    long_stats = DirectionStats(1, 316, 0.2, 0.1, 0.5, 0.05, 0.35, 0.01, 0.15, 0.6)
    short_stats = DirectionStats(-1, 270, 0.1, 0.05, 0.5, -0.02, 0.25, 0.2, 0.05, 0.5)
    long_checks = (Criterion("n>=200", True, "n=316"),)
    short_checks = (Criterion("n>=200", True, "n=270"),)
    verdict = make_verdict(long_stats, short_stats, long_checks, short_checks)
    row = DirectionRow("symbol", "BTCUSDT", 60, 0.3, 50, 0.1)

    report = DirectionReport(
        long=long_stats,
        short=short_stats,
        long_checks=long_checks,
        short_checks=short_checks,
        verdict=verdict,
        diff=0.1,
        diff_low=-0.05,
        diff_high=0.25,
        diff_p=0.2,
        symbol_rows=(row,),
        year_rows=(DirectionRow("year", "2024", 40, 0.2, 30, 0.1),),
        bucket_rows=(DirectionRow("bucket", "<0.5", 100, 0.1, 90, 0.05),),
        generated_at="2026-12-07T00:00:00+00:00",
    )

    text = render_markdown(report)

    assert "4h level BOS 多空方向审计" in text
    assert "8f2597414cd391db" in text
    assert "多头侧支持" in text
    assert "分品种" in text
    assert "分年" in text
    assert "spot" in text
