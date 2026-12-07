"""MSF 增量检验：处理匹配、分层置换、块 bootstrap 与三态判定。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation.msf_incremental_report import (
    Sample,
    block_bootstrap,
    block_index,
    bucket_break_strength,
    is_treated,
    make_verdict,
    render_markdown,
    stratified_permutation,
    usable_samples,
)


def _sample(
    *,
    interval: str = "4h",
    symbol: str = "BTCUSDT",
    year: int = 2024,
    direction: int = 1,
    bucket: str = "<0.5",
    time: int = 0,
    treated: bool = True,
    r: float = 0.0,
) -> Sample:
    return Sample(
        interval=interval,
        symbol=symbol,
        year=year,
        direction=direction,
        break_bucket=bucket,
        time=time,
        treated=treated,
        r=r,
    )


def test_is_treated_matches_same_bar_direction_and_level() -> None:
    lookup = {(10, 1): [100.0]}

    assert is_treated(10, 1, 100.0, 2.0, lookup) is True
    assert is_treated(10, 1, 100.19, 2.0, lookup) is True
    assert is_treated(10, 1, 100.21, 2.0, lookup) is False
    assert is_treated(10, -1, 100.0, 2.0, lookup) is False
    assert is_treated(11, 1, 100.0, 2.0, lookup) is False
    assert is_treated(10, 1, 100.0, 0.0, lookup) is False


def test_usable_samples_drops_strata_with_one_arm() -> None:
    samples = [
        _sample(symbol="A", treated=True),
        _sample(symbol="A", treated=True),
        _sample(symbol="A", treated=False),
        _sample(symbol="B", treated=True),
        _sample(symbol="B", treated=True),
        _sample(symbol="C", treated=False),
    ]

    usable, coverage = usable_samples(samples)

    assert len(usable) == 3
    assert coverage == pytest.approx(3 / 6)


def test_bucket_break_strength_uses_half_atr_edge() -> None:
    assert bucket_break_strength(0.49) == "<0.5"
    assert bucket_break_strength(0.5) == ">=0.5"


def test_block_index_uses_horizon_windows() -> None:
    h4 = 60 * 14400
    assert block_index(_sample(interval="4h", time=0)) == 0
    assert block_index(_sample(interval="4h", time=h4 - 1)) == 0
    assert block_index(_sample(interval="4h", time=h4)) == 1

    h1 = 200 * 3600
    assert block_index(_sample(interval="1h", time=h1 - 1)) == 0
    assert block_index(_sample(interval="1h", time=h1)) == 1


def _permutation_samples() -> list[Sample]:
    rows: list[Sample] = []
    for index in range(40):
        rows.append(_sample(time=index, treated=True, r=1.0))
    for index in range(40):
        rows.append(_sample(time=100 + index, treated=False, r=0.0))
    return rows


def test_stratified_permutation_detects_strong_effect() -> None:
    result = stratified_permutation(_permutation_samples(), n_perm=500, seed=7)

    assert result.diff == pytest.approx(1.0)
    assert result.p_value < 0.01
    assert result.sd > 0.0


def test_stratified_permutation_keeps_null_around_half() -> None:
    rows: list[Sample] = []
    for index in range(80):
        treated = index % 2 == 0
        rows.append(_sample(treated=treated, r=1.0 if index < 40 else 0.0))

    result = stratified_permutation(rows, n_perm=500, seed=7)

    assert result.diff == pytest.approx(0.0)
    assert result.p_value > 0.2


def _block_samples(treated_r: float, control_r: float) -> list[Sample]:
    rows: list[Sample] = []
    block_size = 60 * 14400
    for block in range(20):
        for offset in range(5):
            rows.append(
                _sample(
                    time=block * block_size + offset * 14400,
                    treated=True,
                    r=treated_r,
                )
            )
            rows.append(
                _sample(
                    time=block * block_size + offset * 14400,
                    treated=False,
                    r=control_r,
                )
            )
    return rows


def test_block_bootstrap_detects_strong_effect() -> None:
    result = block_bootstrap(_block_samples(1.0, 0.0), n_boot=500, seed=7)

    assert result.diff == pytest.approx(1.0)
    assert result.p_value < 0.05
    assert result.low > 0.0


def test_block_bootstrap_null_does_not_claim_effect() -> None:
    result = block_bootstrap(_block_samples(0.5, 0.5), n_boot=500, seed=7)

    assert result.diff == pytest.approx(0.0)
    assert result.p_value > 0.2


def test_make_verdict_three_states() -> None:
    supported = make_verdict(
        coverage=0.9,
        treated_n=600,
        control_n=800,
        diff=0.12,
        perm_p=0.01,
        boot_p=0.02,
        boot_high=0.20,
        interval_diffs={"1h": 0.05, "4h": 0.20},
        positive_symbols=6,
    )
    assert supported.state == "supported"

    no_increment = make_verdict(
        coverage=0.9,
        treated_n=600,
        control_n=800,
        diff=0.02,
        perm_p=0.40,
        boot_p=0.45,
        boot_high=0.05,
        interval_diffs={"1h": 0.01, "4h": 0.03},
        positive_symbols=4,
    )
    assert no_increment.state == "no_increment"

    inconclusive = make_verdict(
        coverage=0.9,
        treated_n=600,
        control_n=800,
        diff=0.06,
        perm_p=0.20,
        boot_p=0.25,
        boot_high=0.22,
        interval_diffs={"1h": 0.05, "4h": 0.07},
        positive_symbols=5,
    )
    assert inconclusive.state == "inconclusive"

    opposite = make_verdict(
        coverage=0.9,
        treated_n=600,
        control_n=800,
        diff=0.10,
        perm_p=0.01,
        boot_p=0.02,
        boot_high=0.20,
        interval_diffs={"1h": -0.10, "4h": 0.30},
        positive_symbols=6,
    )
    assert opposite.state == "inconclusive"


def test_render_markdown_contains_verdict_and_tables() -> None:
    from chart_pattern_recognition.evaluation.msf_break_report import Criterion
    from chart_pattern_recognition.evaluation.msf_incremental_report import (
        Report,
        SeriesRow,
        Verdict,
        VerdictState,
    )

    verdict = Verdict(
        VerdictState.SUPPORTED,
        (
            Criterion("perm p<0.05", True, "p=0.001"),
            Criterion("symbol breadth>=6", False, "4/8"),
        ),
        "构造的通过态，仅用于渲染测试。",
    )
    report = Report(
        n_level_bos=80,
        n_usable=80,
        coverage=1.0,
        treated_n=40,
        control_n=40,
        treated_mean=1.0,
        control_mean=0.0,
        perm_p=0.001,
        perm_sd=0.01,
        boot_p=0.001,
        boot_low=0.5,
        boot_high=1.0,
        interval_rows=(
            SeriesRow("interval", "4h", 40, 40, 1.0, 0.0, 1.0),
        ),
        symbol_rows=(
            SeriesRow("symbol", "BTCUSDT", 40, 40, 1.0, 0.0, 1.0),
        ),
        year_rows=(SeriesRow("year", "2024", 40, 40, 1.0, 0.0, 1.0),),
        verdict=verdict,
        generated_at="2026-12-07T00:00:00+00:00",
    )

    text = render_markdown(report)

    assert "MSF 对 level BOS 的增量检验" in text
    assert "76af0b47210da30d" in text
    assert "支持的增量" in text
    assert "| perm p<0.05 | PASS | p=0.001 |" in text
    assert "| symbol breadth>=6 | FAIL | 4/8 |" in text
    assert "分周期" in text
    assert "分品种" in text
    assert "主判据" in text
