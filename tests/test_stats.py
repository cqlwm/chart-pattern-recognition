"""L4.0 统计层测试：分布、bootstrap 置信区间、lift、置换检验。

口径见 `.memory/04-evaluation.md`：
- 只接受已过滤的 `r_net` 序列（已入场、已平仓）
- `n < min_samples` 只标记"样本不足"，不下结论
- lift = 形态组均值 − 基线组均值，p 值用置换检验
"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation.stats import (
    DEFAULT_STATS_CONFIG,
    StatsConfig,
    compare,
    summarize,
)


def _cfg(
    *,
    n_boot: int = 500,
    n_perm: int = 500,
    seed: int = 7,
    block_size: int = 1,
    min_samples: int = 30,
) -> StatsConfig:
    return StatsConfig(
        block_size=block_size,
        n_boot=n_boot,
        n_perm=n_perm,
        seed=seed,
        min_samples=min_samples,
    )


# ---------------------------------------------------------------------------
# summarize
# ---------------------------------------------------------------------------


def test_summarize_reports_moments() -> None:
    dist = summarize([1.0, 2.0, 3.0, 4.0], config=_cfg())

    assert dist.n == 4
    assert dist.mean == pytest.approx(2.5)
    assert dist.median == pytest.approx(2.5)
    assert dist.win_rate == pytest.approx(1.0)


def test_win_rate_counts_strictly_positive() -> None:
    dist = summarize([-1.0, 0.0, 1.0], config=_cfg())

    assert dist.win_rate == pytest.approx(1.0 / 3.0), "0 不算赢"


def test_constant_series_has_degenerate_interval() -> None:
    dist = summarize([0.5] * 10, config=_cfg())

    assert dist.ci_low == pytest.approx(0.5)
    assert dist.ci_high == pytest.approx(0.5)


def test_interval_is_deterministic_for_a_fixed_seed() -> None:
    values = [-1.0, 0.5, 2.0, 0.1, -0.3, 1.4, 0.0, 3.0]

    first = summarize(values, config=_cfg())
    second = summarize(values, config=_cfg())

    assert (first.ci_low, first.ci_high) == (second.ci_low, second.ci_high)


def test_interval_brackets_the_mean() -> None:
    values = [-2.0, -1.0, 0.0, 1.0, 2.0, 3.0]

    dist = summarize(values, config=_cfg())

    assert dist.ci_low <= dist.mean <= dist.ci_high


def test_empty_series_raises() -> None:
    with pytest.raises(ValueError, match="样本"):
        summarize([], config=_cfg())


def test_single_sample_is_flagged_insufficient_but_not_fatal() -> None:
    dist = summarize([1.0], config=_cfg())

    assert dist.n == 1
    assert dist.mean == pytest.approx(1.0)
    assert dist.ci_low == pytest.approx(1.0)
    assert dist.ci_high == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------


def test_lift_is_difference_of_means() -> None:
    report = compare(
        pattern=[1.0, 1.0, 1.0, 1.0],
        baseline=[0.25, 0.25, 0.25, 0.25],
        config=_cfg(),
    )

    assert report.lift == pytest.approx(0.75)
    assert report.pattern.mean == pytest.approx(1.0)
    assert report.baseline.mean == pytest.approx(0.25)


def test_separated_groups_yield_small_p_value() -> None:
    report = compare(
        pattern=[2.0] * 20,
        baseline=[0.0] * 20,
        config=_cfg(),
    )

    assert report.p_value < 0.01


def test_identical_groups_yield_p_value_near_one() -> None:
    values = [0.0, 1.0, -1.0, 2.0, 0.5, -0.5]

    report = compare(pattern=values, baseline=values, config=_cfg())

    assert report.p_value == pytest.approx(1.0)
    assert report.lift == pytest.approx(0.0)


def test_small_sample_is_marked_insufficient() -> None:
    report = compare(pattern=[1.0] * 5, baseline=[0.0] * 5, config=_cfg())

    assert report.sufficient is False, "n 太小只能报样本不足，不得下结论"


def test_large_sample_is_marked_sufficient() -> None:
    report = compare(
        pattern=[1.0] * DEFAULT_STATS_CONFIG.min_samples,
        baseline=[0.0] * DEFAULT_STATS_CONFIG.min_samples,
        config=_cfg(),
    )

    assert report.sufficient is True


def test_empty_pattern_raises() -> None:
    with pytest.raises(ValueError, match="样本"):
        compare(pattern=[], baseline=[1.0, 2.0], config=_cfg())


def test_block_bootstrap_handles_block_larger_than_series() -> None:
    report = compare(
        pattern=[1.0, 2.0, 3.0],
        baseline=[0.0, 1.0, 2.0],
        config=_cfg(block_size=99),
    )

    assert report.pattern.ci_low <= report.pattern.mean <= report.pattern.ci_high
