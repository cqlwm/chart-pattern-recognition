"""交易心得 C42 突破时间胜率（evaluation/notes_breakout_time.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_breakout_time import (
    TimeObs,
    analyze_time_bucket,
    breakout_time_spec_hash,
    first_signal_per_hour_indices,
    forward_obs,
)

_T0 = 1_736_467_200  # 2025-01-11 00:00 UTC
_DAY = 86_400


def test_first_signal_per_hour_keeps_only_first_of_each_day_hour() -> None:
    # 同一天 00:00 两根信号只取第一根；00:30 再出现忽略；01:00 取第一根；次日 00:00 重新计
    times = np.asarray(
        [
            _T0 + 0,
            _T0 + 300,
            _T0 + 1800,
            _T0 + 3600,
            _T0 + 3900,
            _T0 + _DAY,
            _T0 + _DAY + 300,
        ],
        dtype=np.int64,
    )
    flags = np.asarray([True, True, True, True, False, True, True])
    indices = first_signal_per_hour_indices(times, flags)
    assert indices == [0, 3, 5]


def test_forward_obs_return_cost_and_hour() -> None:
    closes = [100.0, 100.0, 101.0, 102.0, 103.0, 104.0]
    times = [_T0 + i * 300 for i in range(len(closes))]
    trend = [1, 1, 1, 1, 1, 1]
    # 索引 0 的信号前进 2 根：close[2]/close[0]-1 = 0.01
    obs = forward_obs(
        times, closes, trend, [0], symbol="BTCUSDT", horizon=2, cost=0.0014
    )
    assert len(obs) == 1
    assert obs[0].timestamp == _T0
    assert obs[0].hour == 0
    assert math.isclose(obs[0].gross, 0.01)
    assert math.isclose(obs[0].net, 0.01 - 0.0014)

    # 做空方向：收益为负
    obs_short = forward_obs(
        times, closes, [-1] * 6, [0], symbol="BTCUSDT", horizon=2, cost=0.0014
    )
    assert math.isclose(obs_short[0].gross, -0.01)


def test_forward_obs_skips_insufficient_horizon_and_zero_trend() -> None:
    closes = [100.0, 101.0, 102.0, 103.0]
    times = [_T0 + i * 300 for i in range(4)]
    # 索引 2 + horizon 2 = 4 越界 → 跳过
    obs = forward_obs(times, closes, [1] * 4, [2], symbol="BTCUSDT", horizon=2)
    assert obs == []
    # trend=0 → 跳过
    obs_zero = forward_obs(times, closes, [0] * 4, [0], symbol="BTCUSDT", horizon=2)
    assert obs_zero == []


def test_hour_uses_utc_hour_of_signal() -> None:
    closes = [100.0, 101.0, 102.0, 103.0]
    t = _T0 + 13 * 3600 + 25 * 60  # 13:25 UTC
    times = [t + i * 300 for i in range(4)]
    obs = forward_obs(times, closes, [1] * 4, [0], symbol="BTCUSDT", horizon=2)
    assert obs[0].hour == 13


def test_analyze_time_bucket_stats() -> None:
    obs = [
        TimeObs(
            timestamp=_T0 + i * _DAY,
            symbol="BTCUSDT",
            hour=8,
            direction=1,
            gross=0.002,
            net=0.002 - 0.0014,
        )
        for i in range(40)
    ]
    summary = analyze_time_bucket(obs, split_ts=_T0 + 28 * _DAY, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_net, 0.0006)
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.0006)
    assert math.isclose(summary.holdout_mean, 0.0006)


def test_breakout_time_spec_hashes_stable() -> None:
    assert breakout_time_spec_hash(0) == "927f9c72c110db52"
    assert breakout_time_spec_hash(12) == "240e348d40908094"
    assert breakout_time_spec_hash(23) == "fde81e71c5fa244f"
