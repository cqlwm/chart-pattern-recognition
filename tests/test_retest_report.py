"""回抽入场检验：配对、符号翻转、时间块 bootstrap、双结论与渲染。"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from chart_pattern_recognition.analysis.structure_events import StructureEventKind
from chart_pattern_recognition.evaluation.excess_r import Frame
from chart_pattern_recognition.evaluation.retest_report import (
    ImprovementState,
    IntervalRow,
    Pair,
    Report,
    SeriesRow,
    TradabilityState,
    block_bootstrap,
    block_index,
    make_improvement_verdict,
    make_tradability_verdict,
    render_markdown,
    same_exit_horizon,
    sign_flip,
    simulate_net_r,
)


def _pair(
    *,
    d_se: float = 0.0,
    d_rule: float | None = None,
    r_break: float = 0.0,
    r_retest: float | None = None,
    interval: str = "4h",
    symbol: str = "BTCUSDT",
    year: int = 2024,
    direction: int = 1,
    kind: StructureEventKind = StructureEventKind.BOS,
    time: int = 0,
    lag: int = 1,
) -> Pair:
    if d_rule is None:
        d_rule = d_se
    if r_retest is None:
        r_retest = r_break + d_rule
    return Pair(
        interval=interval,
        symbol=symbol,
        year=year,
        direction=direction,
        kind=kind,
        break_bucket="<0.5",
        fill_index=10,
        time=time,
        lag=lag,
        entry_diff_atr=-0.1,
        r_break=r_break,
        r_retest=r_retest,
        r_same_exit=r_break + d_se,
    )


def test_same_exit_horizon_subtracts_lag() -> None:
    assert same_exit_horizon("1h", 20) == 180
    assert same_exit_horizon("4h", 10) == 50

    with pytest.raises(ValueError):
        same_exit_horizon("4h", 60)


def test_simulate_net_r_hits_target_and_pays_cost() -> None:
    frame = Frame(
        times=np.arange(4, dtype=np.int64),
        high=np.asarray([101.0, 102.0, 103.0, 104.0]),
        low=np.asarray([99.0, 100.0, 101.0, 102.0]),
        close=np.asarray([100.0, 101.0, 102.0, 103.0]),
        atr=np.ones(4),
    )

    assert simulate_net_r(frame, 0, 1, 2) == pytest.approx(1.86)
    assert simulate_net_r(frame, 0, -1, 2) == pytest.approx(-1.14)


def test_sign_flip_detects_positive_mean() -> None:
    pairs = [_pair(d_se=1.0, time=index) for index in range(40)]

    result = sign_flip(pairs, n_perm=500, seed=7)

    assert result.mean == pytest.approx(1.0)
    assert result.p_value < 0.01


def test_sign_flip_keeps_null_around_half() -> None:
    pairs = [
        _pair(d_se=1.0 if index % 2 == 0 else -1.0, time=index)
        for index in range(80)
    ]

    result = sign_flip(pairs, n_perm=500, seed=7)

    assert result.mean == pytest.approx(0.0)
    assert result.p_value > 0.2


def test_block_index_uses_horizon_windows() -> None:
    h4 = 60 * 14400
    assert block_index("4h", 0) == 0
    assert block_index("4h", h4 - 1) == 0
    assert block_index("4h", h4) == 1

    h1 = 200 * 3600
    assert block_index("1h", h1 - 1) == 0
    assert block_index("1h", h1) == 1


def _block_pairs(value: float) -> list[Pair]:
    size = 60 * 14400
    return [
        _pair(d_se=value, time=block * size + offset * 14400)
        for block in range(20)
        for offset in range(5)
    ]


def test_block_bootstrap_detects_positive_mean() -> None:
    result = block_bootstrap(
        _block_pairs(1.0), lambda pair: pair.d_se, n_boot=500, seed=7
    )

    assert result.mean == pytest.approx(1.0)
    assert result.p_value < 0.05
    assert result.low > 0.0


def test_block_bootstrap_null_does_not_claim_effect() -> None:
    result = block_bootstrap(
        _block_pairs(0.0), lambda pair: pair.d_se, n_boot=500, seed=7
    )

    assert result.mean == pytest.approx(0.0)
    assert result.p_value > 0.2


def _improvement_kwargs(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "fill_rate": 0.42,
        "n_pairs": 2000,
        "mean_d": 0.15,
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


def test_improvement_verdict_supports_only_when_all_gates_pass() -> None:
    verdict = make_improvement_verdict(**_improvement_kwargs())

    assert verdict.state is ImprovementState.SUPPORTED
    assert len(verdict.checks) == 8
    assert all(item.passed for item in verdict.checks)


@pytest.mark.parametrize(
    ("overrides", "failed_name"),
    [
        ({"fill_rate": 0.34}, "fill>=35%"),
        ({"n_pairs": 499}, "pairs>=500"),
        ({"mean_d": 0.09}, "d_se>=+0.10R"),
        ({"perm_p": 0.06}, "sign-flip p<0.05"),
        ({"boot_p": 0.06}, "bootstrap p<0.05 & low>0"),
        ({"boot_low": -0.01}, "bootstrap p<0.05 & low>0"),
        ({"interval_diffs": {"1h": 0.10, "4h": -0.01}}, "interval both>0"),
        ({"kind_diffs": {"bos": 0.10, "choch": -0.01}}, "kind both>0"),
        ({"positive_symbols": 5}, "symbol breadth>=6"),
    ],
)
def test_improvement_verdict_fails_the_matching_gate(
    overrides: dict[str, Any], failed_name: str
) -> None:
    verdict = make_improvement_verdict(**_improvement_kwargs(**overrides))

    assert verdict.state is ImprovementState.INCONCLUSIVE
    failed = {item.name for item in verdict.checks if not item.passed}
    assert failed == {failed_name}


def test_improvement_verdict_no_improvement_when_ci_upper_below_sesoi() -> None:
    verdict = make_improvement_verdict(
        **_improvement_kwargs(mean_d=0.02, boot_high=0.05)
    )

    assert verdict.state is ImprovementState.NO_IMPROVEMENT


def test_improvement_verdict_inconclusive_when_ci_crosses_sesoi() -> None:
    verdict = make_improvement_verdict(
        **_improvement_kwargs(mean_d=0.06, boot_high=0.22)
    )

    assert verdict.state is ImprovementState.INCONCLUSIVE


def _tradability_kwargs(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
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
    improvement = make_improvement_verdict(**_improvement_kwargs())
    tradability = make_tradability_verdict(**_tradability_kwargs())
    report = Report(
        n_events=4244,
        n_fills=1786,
        fill_rate=0.421,
        n_pairs=1700,
        mean_d_se=0.15,
        d_se_low=0.05,
        d_se_high=0.25,
        perm_p=0.001,
        boot_p=0.002,
        mean_d_rule=0.12,
        mean_r_break=0.01,
        mean_r_retest=0.13,
        r_retest_low=0.04,
        r_retest_high=0.22,
        r_retest_boot_p=0.003,
        random_mean=-0.02,
        excess_random=0.15,
        excess_low=0.03,
        excess_high=0.27,
        interval_rows=(
            IntervalRow("1h", 4244, 1786, 1700, 0.421, 0.12, 0.10, 0.01, 0.13),
        ),
        kind_rows=(
            SeriesRow("kind", "bos", 800, 0.14, 0.12, 0.01, 0.15),
            SeriesRow("kind", "choch", 900, 0.16, 0.13, 0.02, 0.18),
        ),
        symbol_rows=(
            SeriesRow("symbol", "BTCUSDT", 300, 0.15, 0.13, 0.01, 0.16),
        ),
        year_rows=(SeriesRow("year", "2024", 200, 0.12, 0.10, 0.01, 0.13),),
        improvement=improvement,
        tradability=tradability,
        median_lag=1.0,
        mean_entry_diff_atr=-0.05,
        better_entry_share=0.57,
        per_event_yield_retest=0.055,
        per_event_yield_break=0.010,
        generated_at="2026-12-07T00:00:00+00:00",
    )

    text = render_markdown(report)

    assert "回抽守住" in text
    assert "b2cd69b0526006f5" in text
    assert "入场改善" in text
    assert "可交易性" in text
    assert "分周期" in text
    assert "分品种" in text
    assert "支持改善" in text
    assert "支持可交易" in text
