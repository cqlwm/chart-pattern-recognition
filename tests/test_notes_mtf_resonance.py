"""交易心得 C44 多周期共振与最大周期（evaluation/notes_mtf_resonance.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_mtf_resonance import (
    MtfDayObs,
    SubsetObs,
    analyze_subset,
    build_day_obs,
    discord_obs,
    latest_completed_sign,
    mtf_resonance_spec_hash,
    resonance_obs,
)

_T0 = 1_736_467_200
_DAY = 86_400
_STEP = 300


def test_spec_hashes_stable() -> None:
    assert mtf_resonance_spec_hash("discord_big_minus_small") == "2b5668c620db30e0"
    assert mtf_resonance_spec_hash("resonance_follow") == "fca520bde707d56d"


def test_latest_completed_sign_waits_for_close() -> None:
    times = np.asarray([_T0, _T0 + 3600], dtype=np.int64)
    trend = np.asarray([1, -1], dtype=np.int64)
    assert latest_completed_sign(times, trend, _T0, 3600) == 0
    assert latest_completed_sign(times, trend, _T0 + 3600, 3600) == 1
    assert latest_completed_sign(times, trend, _T0 + 7200, 3600) == -1


def _day_bars(day_start: int, open_px: float, close_px: float):
    n = 288
    times = day_start + np.arange(n, dtype=np.int64) * _STEP
    opens = np.full(n, open_px)
    closes = np.full(n, close_px)
    return times, opens, closes


def test_build_day_obs_complete_day_and_signs() -> None:
    t0, o0, c0 = _day_bars(_T0, 100.0, 101.0)
    t1, o1, c1 = _day_bars(_T0 + _DAY, 200.0, 210.0)  # +5%
    times = np.concatenate([t0, t1])
    opens = np.concatenate([o0, o1])
    closes = np.concatenate([c0, c1])
    t1d = np.asarray([_T0 - _DAY], dtype=np.int64)
    tr1d = np.asarray([1], dtype=np.int64)
    t4h = np.asarray([_T0 - 14_400], dtype=np.int64)
    tr4h = np.asarray([1], dtype=np.int64)
    t1h = np.asarray([_T0 - 3_600], dtype=np.int64)
    tr1h = np.asarray([-1], dtype=np.int64)
    obs = build_day_obs(
        times, opens, closes, t1d, tr1d, t4h, tr4h, t1h, tr1h,
        [_T0, _T0 + _DAY], symbol="BTCUSDT", cost=0.0014,
    )
    assert len(obs) == 2
    assert obs[0].s_1d == 1 and obs[0].s_4h == 1 and obs[0].s_1h == -1
    assert math.isclose(obs[0].ret, 0.01)
    assert math.isclose(obs[1].ret, 0.05)


def test_build_day_obs_skips_incomplete_day_and_zero_sign() -> None:
    # 只有 287 根的日 → 跳过
    times = _T0 + np.arange(287, dtype=np.int64) * _STEP
    opens = np.full(287, 100.0)
    closes = np.full(287, 101.0)
    obs = build_day_obs(
        times, opens, closes,
        np.asarray([_T0 - _DAY]), np.asarray([1]),
        np.asarray([_T0 - 14_400]), np.asarray([1]),
        np.asarray([_T0 - 3_600]), np.asarray([1]),
        [_T0], symbol="BTCUSDT",
    )
    assert obs == []
    # 完整日但 1h 趋势符号为 0 → 跳过
    t, o, c = _day_bars(_T0, 100.0, 101.0)
    obs2 = build_day_obs(
        t, o, c,
        np.asarray([_T0 - _DAY]), np.asarray([1]),
        np.asarray([_T0 - 14_400]), np.asarray([1]),
        np.asarray([_T0 - 3_600]), np.asarray([0]),
        [_T0], symbol="BTCUSDT",
    )
    assert obs2 == []


def test_discord_and_resonance_filters() -> None:
    obs = [
        MtfDayObs(_T0, "BTCUSDT", 1, 1, -1, 0.02),       # 1d=4h=+1, 1h=-1 → discord
        MtfDayObs(_T0, "ETHUSDT", -1, 0, 1, -0.03),      # 1d=-1, 4h=0? 实际不会 0；用于混合 → 不共振，discord
        MtfDayObs(_T0 + 86_400, "BTCUSDT", 1, 1, 1, 0.04),   # 共振
        MtfDayObs(_T0 + 86_400, "ETHUSDT", -1, -1, -1, -0.02),  # 共振（空）
        MtfDayObs(_T0 + 86_400, "SOLUSDT", 1, -1, -1, 0.01),   # 1d vs 1h 不一致但非纯 discord? 1d*1h=-1 → discord
    ]
    disc = discord_obs(obs)
    assert len(disc) == 3
    btc = next(item for item in disc if item.symbol == "BTCUSDT")
    assert math.isclose(btc.primary, 2 * 1 * 0.02)
    assert math.isclose(btc.big, 0.02 - 0.0014)
    assert math.isclose(btc.small, -0.02 - 0.0014)

    res = resonance_obs(obs)
    assert len(res) == 2
    assert math.isclose(res[0].primary, 0.04 - 0.0014)
    assert math.isclose(res[1].primary, (-1) * (-0.02) - 0.0014)


def test_analyze_subset_stats() -> None:
    rows = [
        SubsetObs(_T0 + i * 86_400, "BTCUSDT", 0.01, 0.01, 0.0)
        for i in range(40)
    ]
    summary = analyze_subset(rows, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_primary, 0.01)
    assert summary.ci_low > 0 and summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.01)
    assert math.isclose(summary.holdout_mean, 0.01)
