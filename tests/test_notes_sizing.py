"""交易心得 C80 资金管理规则（evaluation/notes_sizing.py）单元测试。"""

from __future__ import annotations

import math

import pandas as pd

from chart_pattern_recognition.evaluation.notes_sizing import (
    SizingObs,
    adaptive_multipliers,
    analyze_sizing,
    build_sizing_series,
    policy_metrics,
    sizing_spec_hash,
)

_T0 = 1_704_067_200  # 2024-01-01
_DAY = 86_400


def test_adaptive_multipliers_follow_loss_half_win_add_half_with_cap() -> None:
    # 第1笔 m=1 盈利 → 下一笔 min(1,1.5)=1；第2笔 m=1 亏损 → 0.5；第3笔 m=0.5 盈利 → 0.75
    mults = adaptive_multipliers([0.01, -0.01, 0.01])
    assert mults == [1.0, 1.0, 0.5]
    # 连续亏损：1 → 0.5 → 0.25
    assert adaptive_multipliers([-0.01, -0.01, 0.01]) == [1.0, 0.5, 0.25]
    # 零收益不改变乘数
    assert adaptive_multipliers([0.0, -0.01]) == [1.0, 1.0]


def test_adaptive_multipliers_cap_at_one() -> None:
    # 从 0.5 连续盈利：0.5 → 0.75 → min(1, 1.125)=1.0
    mults = adaptive_multipliers([-0.01, 0.01, 0.01, 0.01])
    assert mults == [1.0, 0.5, 0.75, 1.0]


def test_win_rate_threshold_is_about_63_percent() -> None:
    # 乘数不衰减需要 p*ln1.5 + (1-p)*ln0.5 > 0 → p > ln2/ln3
    threshold = math.log(2.0) / math.log(3.0)
    assert math.isclose(threshold, 0.6309297535714574, rel_tol=1e-9)


def _frame(closes: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [_T0 + i * _DAY for i in range(len(closes))],
            "close": closes,
        }
    )


def test_build_sizing_series_uses_next_day_return_and_matches_benchmark() -> None:
    # ret1=+10%（m1=1），ret2=-10%（m2=1）；mbar = (1+1)/2 = 1，diff=0
    obs = build_sizing_series(_frame([100.0, 110.0, 99.0]), "BTCUSDT")
    assert len(obs) == 2
    assert math.isclose(obs[0].ret, 0.10)
    assert math.isclose(obs[0].multiplier, 1.0)
    assert obs[0].timestamp == _T0 + _DAY
    assert math.isclose(obs[1].ret, -0.10)
    assert math.isclose(obs[0].diff, 0.0, abs_tol=1e-12)
    assert math.isclose(obs[0].log_adaptive, math.log(1.10))
    assert math.isclose(obs[0].log_bench, math.log(1.10))


def test_build_sizing_series_skips_calendar_gap() -> None:
    frame = pd.DataFrame(
        {
            "time": [_T0, _T0 + _DAY, _T0 + 3 * _DAY],
            "close": [100.0, 110.0, 120.0],
        }
    )
    obs = build_sizing_series(frame, "BTCUSDT")
    assert len(obs) == 1, "跨日缺口不构成相邻交易日收益"


def test_build_sizing_series_diff_uses_mean_multiplier() -> None:
    # closes: 100→110 (+10%), 110→99 (-10%), 99→108.9 (+10%)
    # m: 1, 1, 0.5 → mbar=0.8333...
    obs = build_sizing_series(_frame([100.0, 110.0, 99.0, 108.9]), "BTCUSDT")
    mbar = (1.0 + 1.0 + 0.5) / 3.0
    assert math.isclose(obs[2].multiplier, 0.5)
    assert math.isclose(obs[2].diff, math.log(1 + 0.5 * 0.10) - math.log(1 + mbar * 0.10))


def _obs(ts: int, diff: float) -> SizingObs:
    return SizingObs(
        timestamp=ts,
        symbol="BTCUSDT",
        ret=0.01,
        multiplier=1.0,
        log_adaptive=0.01 + diff,
        log_bench=0.01,
        diff=diff,
    )


def test_analyze_sizing_stats_and_p() -> None:
    obs = [_obs(_T0 + i * _DAY, 0.0005) for i in range(40)]
    summary = analyze_sizing({"BTCUSDT": obs}, split_ts=_T0 + 28 * _DAY, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_diff, 0.0005)
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.0005)
    assert math.isclose(summary.holdout_mean, 0.0005)


def test_analyze_sizing_negative_diff_p_value_high() -> None:
    obs = [_obs(_T0 + i * _DAY, -0.0005) for i in range(40)]
    summary = analyze_sizing({"BTCUSDT": obs}, split_ts=_T0 + 28 * _DAY, n_boot=200, seed=0)
    assert summary.mean_diff < 0
    assert summary.p_value > 0.5


def test_policy_metrics_drawdown_and_final_multiple() -> None:
    # 乘数恒 1：+10% 后 -50% → 1.1 → 0.55，最大回撤 50%
    metrics = policy_metrics([0.10, -0.50], [1.0, 1.0])
    assert math.isclose(metrics.final_multiple, 0.55)
    assert math.isclose(metrics.max_drawdown, 0.5)
    assert math.isclose(metrics.mean_multiplier, 1.0)
    assert metrics.share_below_quarter == 0.0


def test_policy_metrics_reports_low_exposure_share() -> None:
    metrics = policy_metrics([0.01, 0.01], [0.1, 0.5])
    assert metrics.share_below_quarter == 0.5
    assert math.isclose(metrics.mean_multiplier, 0.3)


def test_sizing_spec_hash_stable() -> None:
    assert sizing_spec_hash("adaptive_vs_matched_constant") == "ff8ed54e07a5e3d8"
