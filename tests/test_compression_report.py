"""破位前压缩检验：分层置换、时间块 bootstrap、双结论与渲染。"""

from __future__ import annotations

from typing import Any

import pytest

from chart_pattern_recognition.analysis.structure_events import StructureEventKind
from chart_pattern_recognition.evaluation.compression_report import (
    EffectState,
    Report,
    Sample,
    SeriesRow,
    TradabilityState,
    block_bootstrap_diff,
    block_bootstrap_mean,
    make_effect_verdict,
    make_tradability_verdict,
    render_markdown,
    stratified_permutation,
)


def _sample(
    *,
    tight: bool = True,
    r: float = 0.0,
    time: int = 0,
    interval: str = "4h",
    symbol: str = "BTCUSDT",
    year: int = 2024,
    direction: int = 1,
    kind: StructureEventKind = StructureEventKind.BOS,
    break_bucket: str = "<0.5",
    compression: float = 0.4,
) -> Sample:
    return Sample(
        interval=interval,
        symbol=symbol,
        year=year,
        direction=direction,
        kind=kind,
        break_bucket=break_bucket,
        compression=compression,
        tight=tight,
        index=0,
        time=time,
        r=r,
    )


def test_stratified_permutation_detects_effect() -> None:
    samples = [
        _sample(tight=True, r=1.0, time=index) for index in range(40)
    ] + [_sample(tight=False, r=0.0, time=100 + index) for index in range(40)]

    result = stratified_permutation(samples, n_perm=500, seed=7)

    assert result.diff == pytest.approx(1.0)
    assert result.p_value < 0.01
    assert result.n_tight == 40
    assert result.n_loose == 40


def test_stratified_permutation_keeps_null_around_half() -> None:
    samples = [
        _sample(tight=index % 2 == 0, r=0.0, time=index)
        for index in range(80)
    ]

    result = stratified_permutation(samples, n_perm=500, seed=7)

    assert result.diff == pytest.approx(0.0)
    assert result.p_value > 0.2


def _block_samples(tight_r: float, loose_r: float) -> list[Sample]:
    size = 60 * 14400
    rows: list[Sample] = []
    for block in range(20):
        for offset in range(5):
            time = block * size + offset * 14400
            rows.append(_sample(tight=True, r=tight_r, time=time))
            rows.append(_sample(tight=False, r=loose_r, time=time))
    return rows


def test_block_bootstrap_diff_detects_effect() -> None:
    result = block_bootstrap_diff(
        _block_samples(1.0, 0.0), n_boot=500, seed=7
    )

    assert result.diff == pytest.approx(1.0)
    assert result.p_value < 0.05
    assert result.low > 0.0


def test_block_bootstrap_diff_null_does_not_claim_effect() -> None:
    result = block_bootstrap_diff(
        _block_samples(0.5, 0.5), n_boot=500, seed=7
    )

    assert result.diff == pytest.approx(0.0)
    assert result.p_value > 0.2


def test_block_bootstrap_mean_detects_positive_mean() -> None:
    samples = [_sample(tight=True, r=1.0, time=index) for index in range(20)]

    result = block_bootstrap_mean(samples, n_boot=500, seed=7)

    assert result.diff == pytest.approx(1.0)
    assert result.p_value < 0.05
    assert result.low > 0.0


def _effect_kwargs(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "n_tight": 400,
        "n_loose": 800,
        "diff": 0.15,
        "perm_p": 0.01,
        "boot_p": 0.01,
        "boot_low": 0.05,
        "boot_high": 0.25,
        "interval_diffs": {"1h": 0.10, "4h": 0.20},
        "kind_diffs": {"bos": 0.12, "choch": 0.18},
        "positive_symbols": 7,
    }
    values.update(overrides)
    return values


def test_effect_verdict_supports_only_when_all_gates_pass() -> None:
    verdict = make_effect_verdict(**_effect_kwargs())

    assert verdict.state is EffectState.SUPPORTED
    assert len(verdict.checks) == 8
    assert all(item.passed for item in verdict.checks)


@pytest.mark.parametrize(
    ("overrides", "failed_name"),
    [
        ({"n_tight": 299}, "n_tight>=300"),
        ({"n_loose": 299}, "n_loose>=300"),
        ({"diff": 0.09}, "diff>=+0.10R"),
        ({"perm_p": 0.06}, "perm p<0.05"),
        ({"boot_p": 0.06}, "boot p<0.05 & low>0"),
        ({"boot_low": -0.01}, "boot p<0.05 & low>0"),
        ({"interval_diffs": {"1h": 0.10, "4h": -0.01}}, "interval both>0"),
        ({"kind_diffs": {"bos": 0.10, "choch": -0.01}}, "kind both>0"),
        ({"positive_symbols": 5}, "symbol breadth>=6"),
    ],
)
def test_effect_verdict_fails_the_matching_gate(
    overrides: dict[str, Any], failed_name: str
) -> None:
    verdict = make_effect_verdict(**_effect_kwargs(**overrides))

    assert verdict.state is EffectState.INCONCLUSIVE
    failed = {item.name for item in verdict.checks if not item.passed}
    assert failed == {failed_name}


def test_effect_verdict_no_effect_when_ci_upper_below_sesoi() -> None:
    verdict = make_effect_verdict(
        **_effect_kwargs(diff=0.02, boot_high=0.05)
    )

    assert verdict.state is EffectState.NO_EFFECT


def test_effect_verdict_inconclusive_when_ci_crosses_sesoi() -> None:
    verdict = make_effect_verdict(
        **_effect_kwargs(diff=0.06, boot_high=0.22)
    )

    assert verdict.state is EffectState.INCONCLUSIVE


def _tradability_kwargs(**overrides: Any) -> dict[str, float]:
    values: dict[str, float] = {
        "mean_r": 0.12,
        "boot_low": 0.02,
        "boot_high": 0.22,
        "excess_low": 0.01,
    }
    values.update(overrides)
    return values


def test_tradability_verdict_three_states() -> None:
    supported = make_tradability_verdict(**_tradability_kwargs())
    assert supported.state is TradabilityState.SUPPORTED

    no_edge = make_tradability_verdict(
        **_tradability_kwargs(mean_r=-0.05, boot_high=-0.01)
    )
    assert no_edge.state is TradabilityState.NO_EDGE

    inconclusive = make_tradability_verdict(
        **_tradability_kwargs(mean_r=0.02, boot_low=-0.02, boot_high=0.10)
    )
    assert inconclusive.state is TradabilityState.INCONCLUSIVE


def test_render_markdown_contains_both_verdicts_and_tables() -> None:
    effect = make_effect_verdict(**_effect_kwargs())
    tradability = make_tradability_verdict(**_tradability_kwargs())
    report = Report(
        n_events=1200,
        n_tight=400,
        n_loose=800,
        tight_share=1 / 3,
        diff=0.15,
        diff_low=0.05,
        diff_high=0.25,
        perm_p=0.001,
        boot_p=0.002,
        tight_mean=0.18,
        tight_low=0.08,
        tight_high=0.28,
        tight_boot_p=0.001,
        loose_mean=0.03,
        random_mean=-0.05,
        excess_random=0.23,
        excess_low=0.09,
        excess_high=0.37,
        interval_rows=(
            SeriesRow("interval", "1h", 300, 600, 0.15, 0.02, 0.13),
        ),
        kind_rows=(
            SeriesRow("kind", "bos", 200, 400, 0.14, 0.02, 0.12),
            SeriesRow("kind", "choch", 200, 400, 0.16, 0.04, 0.12),
        ),
        symbol_rows=(
            SeriesRow("symbol", "BTCUSDT", 50, 100, 0.20, 0.05, 0.15),
        ),
        year_rows=(SeriesRow("year", "2024", 60, 120, 0.18, 0.03, 0.15),),
        effect=effect,
        tradability=tradability,
        median_compression=0.62,
        spearman=-0.03,
        generated_at="2026-12-07T00:00:00+00:00",
    )

    text = render_markdown(report)

    assert "破位前区间压缩" in text
    assert "f87a9dec6d7d598c" in text
    assert "压缩效应" in text
    assert "可交易性" in text
    assert "分周期" in text
    assert "分品种" in text
    assert "支持压缩效应" in text
    assert "支持可交易" in text
