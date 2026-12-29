"""交易心得 C73 5m AlphaTrend 分批入场（evaluation/notes_pyramid.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_pyramid import (
    CampaignObs,
    aggregate_days,
    analyze_pyramid,
    pyramid_spec_hash,
    simulate_campaigns,
)

_T0 = 1_736_467_200
_STEP = 300


def test_spec_hash_stable() -> None:
    assert pyramid_spec_hash() == "2619bd67868d7b5e"


def _run(
    closes: list[float],
    flags: list[bool],
    trend: list[int],
    *,
    horizon: int = 4,
    cost: float = 0.0014,
) -> list[CampaignObs]:
    n = len(closes)
    times = [_T0 + i * _STEP for i in range(n)]
    return simulate_campaigns(
        times,
        np.asarray(closes, dtype=np.float64),
        np.asarray(flags, dtype=bool),
        np.asarray(trend, dtype=np.int64),
        symbol="BTCUSDT",
        horizon=horizon,
        cost=cost,
    )


def test_split_equals_single_when_adds_at_same_price() -> None:
    closes = [100.0] * 7
    flags = [True, True, True, False, False, False, False]
    trend = [1, 1, 1, 1, 1, 1, 1]
    obs = _run(closes, flags, trend, horizon=4)
    assert len(obs) == 1
    assert math.isclose(obs[0].single_return, -0.0014)
    assert math.isclose(obs[0].split_return, -0.0014)
    assert math.isclose(obs[0].diff, 0.0)
    assert obs[0].n_tranches == 3


def test_long_adds_at_lower_price_improve_split() -> None:
    # 首信号 bar0 收 100；bar1 98、bar2 96 加仓；bar4 平仓 102（horizon=4）
    closes = [100.0, 98.0, 96.0, 100.0, 102.0, 100.0, 100.0]
    flags = [True, True, True, False, False, False, False]
    trend = [1, 1, 1, 1, 1, 1, 1]
    obs = _run(closes, flags, trend, horizon=4)
    assert len(obs) == 1
    single = 102 / 100 - 1 - 0.0014
    t1 = 102 / 98 - 1 - 0.0014
    t2 = 102 / 96 - 1 - 0.0014
    split = (single + t1 + t2) / 3
    assert math.isclose(obs[0].single_return, single)
    assert math.isclose(obs[0].split_return, split)
    assert obs[0].diff > 0


def test_short_side_direction_and_add_signal_direction_ignored() -> None:
    # 首信号趋势 -1（做空）；加仓信号根的 trend 即使是 +1 也照加
    closes = [100.0, 102.0, 104.0, 100.0, 90.0, 100.0, 100.0]
    flags = [True, True, True, False, False, False, False]
    trend = [-1, 1, -1, -1, -1, -1, -1]
    obs = _run(closes, flags, trend, horizon=4)
    assert len(obs) == 1
    single = -1 * (90 / 100 - 1) - 0.0014
    t1 = -1 * (90 / 102 - 1) - 0.0014
    t2 = -1 * (90 / 104 - 1) - 0.0014
    assert math.isclose(obs[0].single_return, single)
    assert math.isclose(obs[0].split_return, (single + t1 + t2) / 3)
    assert obs[0].diff > 0


def test_missing_add_signals_leave_cash_weight() -> None:
    closes = [100.0, 98.0, 99.0, 100.0, 102.0]
    flags = [True, True, False, False, False]
    obs = _run(closes, flags, [1] * 5, horizon=4)
    assert len(obs) == 1
    assert obs[0].n_tranches == 2
    single = 102 / 100 - 1 - 0.0014
    t1 = 102 / 98 - 1 - 0.0014
    assert math.isclose(obs[0].split_return, (single + t1) / 3)


def test_campaigns_non_overlapping_and_tail_skipped() -> None:
    closes = [100.0] * 12
    # 第 1 个 campaign 在 bar0，bar4 出场；bar4 的 flag 不得触发新 campaign；bar5 才可
    flags = [True, False, False, False, True, True, False, True, False, False, True, False]
    obs = _run(closes, flags, [1] * 12, horizon=4)
    assert [item.timestamp for item in obs] == [_T0, _T0 + 5 * _STEP]
    assert obs[0].n_tranches == 1, "bar1-3 无加仓信号"
    assert obs[1].n_tranches == 2, "bar7 是第二个 campaign 的加仓信号；bar9 是出场根不计"

    # 尾部不足 horizon 的信号跳过
    obs_tail = _run([100.0] * 6, [True, False, False, False, False, True], [1] * 6, horizon=4)
    assert len(obs_tail) == 1


def test_aggregate_days_and_analyze() -> None:
    obs = [
        CampaignObs(_T0, "BTCUSDT", 0.01, 0.01, 0.0, 3),
        CampaignObs(_T0, "BTCUSDT", 0.00, 0.03, 0.03, 3),
        CampaignObs(_T0 + 86_400, "BTCUSDT", 0.02, 0.04, 0.02, 2),
    ]
    days = aggregate_days(obs)
    assert len(days) == 2
    assert math.isclose(days[0].diff_mean, 0.015)
    assert days[0].n_campaigns == 2
    summary = analyze_pyramid(
        [type(days[0])(_T0 + i * 86_400, "BTCUSDT", 0.01, 0.02, 0.01, 1) for i in range(40)],
        split_ts=_T0 + 28 * 86_400,
        n_boot=200,
        seed=0,
    )
    assert summary.n == 40
    assert math.isclose(summary.mean_diff, 0.01)
    assert summary.ci_low > 0 and summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.01)
