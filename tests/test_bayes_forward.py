"""低频策略贝叶斯前向验证（`evaluation/bayes_forward.py`）的单元测试。

框架要解决的问题：4h 对称三角形这类策略每品种年只有 0.4–0.7 笔，
`n≥200` 的前向门槛在可接受时间内不可达。贝叶斯更新让每笔交易都改变后验，
不需要等到固定样本量才敢下结论。
"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.evaluation.bayes_forward import (
    DEFAULT_RULE,
    DecisionRule,
    NormalPrior,
    Posterior,
    Verdict,
    posterior,
    samples_to_confirm,
)

SIGMA = 1.8


def _posterior(
    samples: list[float], *, prior: NormalPrior | None = None
) -> Posterior:
    return posterior(
        prior or NormalPrior(mean=0.0, sd=0.5),
        samples,
        sigma=SIGMA,
    )


# ---------- 后验基础性质 ----------


def test_posterior_without_samples_equals_prior() -> None:
    result = _posterior([])

    assert result.n == 0
    assert result.mean == pytest.approx(0.0)
    assert result.sd == pytest.approx(0.5)
    assert result.prob_positive == pytest.approx(0.5)


def test_posterior_moves_toward_sample_mean() -> None:
    result = _posterior([0.6] * 20)

    assert 0.0 < result.mean < 0.6, "后验应落在先验与样本均值之间"
    assert result.prob_positive > 0.5


def test_posterior_at_sample_mean_equal_to_prior_mean_stays() -> None:
    result = _posterior([0.0] * 50)

    assert result.mean == pytest.approx(0.0, abs=1e-9)
    assert result.sd < 0.5, "样本增加必须让不确定性下降"


def test_posterior_sd_shrinks_with_more_samples() -> None:
    small = _posterior([0.4] * 5)
    large = _posterior([0.4] * 50)

    assert large.sd < small.sd
    assert large.prob_positive > small.prob_positive


def test_negative_samples_lower_prob_positive() -> None:
    result = _posterior([-0.8] * 30)

    assert result.mean < 0.0
    assert result.prob_positive < 0.25


def test_tighter_prior_resists_update() -> None:
    """先验越窄，同样样本对后验的拉动越小。"""
    loose = posterior(NormalPrior(mean=0.0, sd=1.0), [0.8] * 10, sigma=SIGMA)
    tight = posterior(NormalPrior(mean=0.0, sd=0.1), [0.8] * 10, sigma=SIGMA)

    assert tight.mean < loose.mean


def test_prior_mean_shifts_posterior() -> None:
    neutral = posterior(NormalPrior(mean=0.0, sd=0.5), [0.3] * 10, sigma=SIGMA)
    bullish = posterior(NormalPrior(mean=0.6, sd=0.5), [0.3] * 10, sigma=SIGMA)

    assert bullish.mean > neutral.mean
    assert bullish.prob_positive > neutral.prob_positive


# ---------- 确定性 ----------


def test_posterior_is_deterministic() -> None:
    samples = [0.5, -1.0, 3.0, 0.2]

    assert _posterior(samples) == _posterior(samples)


# ---------- 输入校验 ----------


def test_prior_sd_must_be_positive() -> None:
    with pytest.raises(ValueError):
        NormalPrior(mean=0.0, sd=0.0)


def test_sigma_must_be_positive() -> None:
    with pytest.raises(ValueError):
        posterior(NormalPrior(mean=0.0, sd=0.5), [0.1], sigma=0.0)


# ---------- 判定 ----------


def test_verdict_confirm_at_high_probability() -> None:
    result = _posterior([0.9] * 60)

    assert result.prob_positive > DEFAULT_RULE.confirm_at
    assert DEFAULT_RULE.verdict(result) is Verdict.CONFIRM


def test_verdict_reject_at_low_probability() -> None:
    result = _posterior([-0.9] * 60)

    assert result.prob_positive < DEFAULT_RULE.reject_below
    assert DEFAULT_RULE.verdict(result) is Verdict.REJECT


def test_verdict_observe_in_between() -> None:
    result = _posterior([0.05] * 5)

    assert DEFAULT_RULE.reject_below <= result.prob_positive <= DEFAULT_RULE.confirm_at
    assert DEFAULT_RULE.verdict(result) is Verdict.OBSERVE


def test_rule_rejects_inverted_thresholds() -> None:
    with pytest.raises(ValueError):
        DecisionRule(confirm_at=0.2, reject_below=0.8)


def test_rule_rejects_out_of_range_thresholds() -> None:
    with pytest.raises(ValueError):
        DecisionRule(confirm_at=1.5, reject_below=0.1)


# ---------- 还需多少笔 ----------


def test_samples_to_confirm_returns_zero_when_already_confirmed() -> None:
    result = _posterior([1.2] * 80)

    assert DEFAULT_RULE.verdict(result) is Verdict.CONFIRM
    assert samples_to_confirm(result, DEFAULT_RULE, sigma=SIGMA, mean=1.2) == 0


def test_samples_to_confirm_is_none_for_non_positive_mean() -> None:
    result = _posterior([])

    assert samples_to_confirm(result, DEFAULT_RULE, sigma=SIGMA, mean=0.0) is None
    assert samples_to_confirm(result, DEFAULT_RULE, sigma=SIGMA, mean=-0.3) is None


def test_samples_to_confirm_decreases_with_better_expected_mean() -> None:
    result = _posterior([])
    weak = samples_to_confirm(result, DEFAULT_RULE, sigma=SIGMA, mean=0.3)
    strong = samples_to_confirm(result, DEFAULT_RULE, sigma=SIGMA, mean=0.9)

    assert weak is not None and strong is not None
    assert strong < weak, "预期均值越高，需要的样本越少"


def test_samples_to_confirm_is_positive_for_weak_edge() -> None:
    result = _posterior([])
    needed = samples_to_confirm(result, DEFAULT_RULE, sigma=SIGMA, mean=0.4)

    assert needed is not None
    assert needed > 0
