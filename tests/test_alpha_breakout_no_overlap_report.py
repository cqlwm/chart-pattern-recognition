from __future__ import annotations

from chart_pattern_recognition.strategy.alpha_breakout_no_overlap_report import (
    COST,
    INTERVAL,
    ArmSummary,
    EffectSummary,
    NetSummary,
    classify_arm,
    hypothesis_verdict,
    spec_hash,
)


def _net(
    *,
    n: int = 200,
    mean: float = 0.001,
    ci_low: float = 0.0001,
    ci_high: float = 0.002,
) -> NetSummary:
    return NetSummary(
        n=n,
        mean=mean,
        median=0.002,
        win_rate=0.55,
        ci_low=ci_low,
        ci_high=ci_high,
        total=mean * n,
    )


def _arm(
    *,
    name: str = "f1",
    net: NetSummary | None = None,
    holdout: float = 0.001,
    positive: int = 6,
) -> ArmSummary:
    return ArmSummary(
        name=name,
        invert=0,
        require_no_overlap=1,
        entries=200,
        net=net or _net(),
        avg_bars=10.0,
        median_bars=8.0,
        n_long=100,
        n_short=100,
        mean_net_long=0.001,
        mean_net_short=0.001,
        positive_symbols=positive,
        symbols=(),
        train_n=140,
        train_mean_net=0.001,
        holdout_n=60,
        holdout_mean_net=holdout,
    )


def _effect(
    *,
    name: str = "filter (f1 - f0)",
    lift: float = 0.001,
    ci_low: float = 0.0001,
) -> EffectSummary:
    return EffectSummary(
        name=name,
        n_on=200,
        n_off=400,
        mean_on=0.002,
        mean_off=0.001,
        lift=lift,
        ci_low=ci_low,
        ci_high=lift + 0.002,
        p_value=0.01,
        sufficient=True,
    )


def test_classify_arm_marks_small_sample_insufficient() -> None:
    assert classify_arm(_arm(net=_net(n=99)))[0] == "INSUFFICIENT"


def test_classify_arm_rejects_nonpositive_mean() -> None:
    tier, reason = classify_arm(_arm(net=_net(mean=-0.001)))
    assert tier == "REJECTED"
    assert "<= 0" in reason


def test_classify_arm_passes_all_preregistered_conditions() -> None:
    assert classify_arm(_arm())[0] == "A"


def test_classify_arm_reports_failed_conditions() -> None:
    tier, reason = classify_arm(_arm(net=_net(ci_low=-0.0001)))
    assert tier == "B"
    assert "CI 下界" in reason


def test_hypothesis_verdict_requires_positive_filter_effect() -> None:
    arms = (_arm(name="f1"), _arm(name="f0"))
    effects = (_effect(lift=0.001, ci_low=0.0001), _effect(name="mirror"))

    verdict, _ = hypothesis_verdict(arms, effects)

    assert verdict == "A"


def test_hypothesis_verdict_downgrades_insignificant_filter_effect() -> None:
    arms = (_arm(name="f1"), _arm(name="f0"))
    effects = (_effect(lift=0.001, ci_low=-0.0001), _effect(name="mirror"))

    verdict, reason = hypothesis_verdict(arms, effects)

    assert verdict == "B"
    assert "过滤效应" in reason


def test_hypothesis_verdict_uses_f1_not_f0() -> None:
    arms = (
        _arm(name="f1", net=_net(mean=-0.001)),
        _arm(name="f0", net=_net(mean=0.001)),
    )
    effects = (_effect(), _effect(name="mirror"))

    verdict, reason = hypothesis_verdict(arms, effects)

    assert verdict == "REJECTED"
    assert "f1" in reason


def test_spec_hash_is_stable_and_depends_on_data_identity() -> None:
    first = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("BTCUSDT",),
        cost=COST,
        warmup_days=150,
    )
    second = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("BTCUSDT",),
        cost=COST,
        warmup_days=150,
    )
    other_symbol = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("ETHUSDT",),
        cost=COST,
        warmup_days=150,
    )
    other_warmup = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("BTCUSDT",),
        cost=COST,
        warmup_days=120,
    )

    assert first == second
    assert len(first) == 16
    assert first != other_symbol
    assert first != other_warmup
