from __future__ import annotations

from chart_pattern_recognition.evaluation.alpha_zigzag_fvg_pullback_report import (
    COST,
    INTERVAL,
    ArmSummary,
    classify_arm,
    spec_hash,
)


def _arm(
    *,
    n: int = 200,
    mean: float = 0.001,
    ci_low: float = 0.0001,
    holdout: float = 0.001,
    positive: int = 6,
    exit_fvg: int = 1,
    target_rate: float = 0.5,
) -> ArmSummary:
    return ArmSummary(
        name="e1x1",
        entry_fvg=1,
        exit_fvg=exit_fvg,
        n=n,
        limit_fills=100,
        market_entries=100,
        fill_rate=0.5,
        target_available=int(n * target_rate),
        target_rate=target_rate,
        signal_rate=1.0 - target_rate,
        win_rate=0.55,
        mean_net=mean,
        median_net=0.002,
        ci_low=ci_low,
        ci_high=mean + 0.002,
        total_net=mean * n,
        avg_bars=10.0,
        median_bars=8.0,
        n_long=n // 2,
        n_short=n // 2,
        mean_net_long=mean,
        mean_net_short=mean,
        positive_symbols=positive,
        symbols=(),
        train_n=n // 2,
        train_mean_net=mean,
        holdout_n=n // 2,
        holdout_mean_net=holdout,
    )


def test_classify_arm_marks_small_sample_insufficient() -> None:
    assert classify_arm(_arm(n=99))[0] == "INSUFFICIENT"


def test_classify_arm_rejects_nonpositive_mean() -> None:
    tier, reason = classify_arm(_arm(mean=-0.001))
    assert tier == "REJECTED"
    assert "<= 0" in reason


def test_classify_arm_passes_all_preregistered_conditions() -> None:
    assert classify_arm(_arm())[0] == "A"


def test_classify_arm_reports_first_failed_conditions() -> None:
    tier, reason = classify_arm(_arm(ci_low=-0.0001))
    assert tier == "B"
    assert "CI 下界" in reason


def test_low_target_availability_blocks_fvg_exit_arm() -> None:
    tier, reason = classify_arm(_arm(target_rate=0.1))
    assert tier == "B"
    assert "止盈可用率" in reason


def test_spec_hash_is_stable_and_depends_on_symbols() -> None:
    first = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("BTCUSDT",),
        cost=COST,
    )
    second = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("BTCUSDT",),
        cost=COST,
    )
    other = spec_hash(
        start="2024-11-01",
        end="2026-11-01",
        interval=INTERVAL,
        symbols=("ETHUSDT",),
        cost=COST,
    )

    assert first == second
    assert len(first) == 16
    assert first != other
