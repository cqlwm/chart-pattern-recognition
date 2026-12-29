"""交易心得 C45 放量回落入场（evaluation/notes_vol_pullback.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_vol_pullback import (
    PullbackObs,
    analyze_pullback,
    baseline_long,
    pullback_events,
    vol_pullback_spec_hash,
    volume_spike_flags,
)

_T0 = 1_736_467_200
_STEP = 300


def test_spec_hashes_stable() -> None:
    assert vol_pullback_spec_hash("vol_pullback_all") == "3661588ff02493ff"
    assert vol_pullback_spec_hash("vol_pullback_uptrend") == "86b06a673958e474"


def test_volume_spike_flags_use_prior_window_excluding_current() -> None:
    # 前 20 根全 100，第 20 根恰为 200：若不含当前根，阈值=200 → 触发；
    # 若误把当前根算入均值，阈值=209.5 → 不触发。
    vols = np.full(22, 100.0)
    vols[20] = 200.0
    flags = volume_spike_flags(vols, window=20, ratio=2.0)
    assert not bool(flags[:20].any()), "前 20 根无历史均值，不能触发"
    assert bool(flags[20])

    vols2 = np.full(22, 100.0)
    vols2[20] = 199.9
    assert not bool(volume_spike_flags(vols2, window=20, ratio=2.0)[20])

    vols3 = np.full(24, 100.0)
    vols3[20] = 120.0  # 非放量
    vols3[21] = 250.0  # 放量
    vols3[22] = 300.0  # 放量
    flags3 = volume_spike_flags(vols3, window=20, ratio=2.0)
    assert not bool(flags3[20]) and bool(flags3[21]) and bool(flags3[22])


def _bars(n: int = 60):
    opens = np.full(n, 100.0)
    closes = np.full(n, 100.0)
    times = _T0 + np.arange(n, dtype=np.int64) * _STEP
    volumes = np.full(n, 100.0)
    return times, opens, closes, volumes


def test_pullback_events_need_down_bar_spike_and_horizon() -> None:
    times, opens, closes, volumes = _bars(60)
    # i=20：阴线 + 放量；后续价格 100 → 105（+5%）
    opens[20] = 101.0
    closes[20] = 100.0
    volumes[20] = 250.0
    closes[20 + 12] = 105.0
    # i=21：也是放量阴线，但非重叠窗口内应被忽略
    opens[21] = 101.0
    closes[21] = 100.0
    volumes[21] = 260.0
    obs = pullback_events(
        times, opens, closes, volumes, symbol="BTCUSDT", horizon=12
    )
    assert [item.index for item in obs] == [20]
    assert math.isclose(obs[0].gross, 0.05)
    assert math.isclose(obs[0].net, 0.05 - 0.0014)

    # 阳线 + 放量不算“回落”（同时清掉 21 的放量阴线，避免它成为唯一事件）
    opens2 = opens.copy()
    opens2[20] = 99.0
    opens2[21] = 100.0
    volumes2 = volumes.copy()
    volumes2[21] = 100.0
    obs2 = pullback_events(times, opens2, closes, volumes2, symbol="BTCUSDT", horizon=12)
    assert obs2 == []


def test_pullback_events_apply_uptrend_filter_and_ema_nan() -> None:
    times, opens, closes, volumes = _bars(60)
    opens[20] = 101.0
    closes[20] = 100.0
    volumes[20] = 250.0
    ema = np.full(60, 101.0)  # close 100 在 EMA 下方 → 不满足上升趋势
    obs = pullback_events(
        times, opens, closes, volumes, symbol="BTCUSDT", horizon=12,
        use_uptrend_filter=True, ema=ema,
    )
    assert obs == []
    ema2 = np.full(60, 99.0)
    obs2 = pullback_events(
        times, opens, closes, volumes, symbol="BTCUSDT", horizon=12,
        use_uptrend_filter=True, ema=ema2,
    )
    assert [item.index for item in obs2] == [20]
    ema3 = ema2.copy()
    ema3[20] = float("nan")
    assert pullback_events(
        times, opens, closes, volumes, symbol="BTCUSDT", horizon=12,
        use_uptrend_filter=True, ema=ema3,
    ) == []


def test_pullback_events_skip_insufficient_horizon() -> None:
    times, opens, closes, volumes = _bars(60)
    idx = 50  # 50 + 12 >= 60
    opens[idx] = 101.0
    closes[idx] = 100.0
    volumes[idx] = 250.0
    obs = pullback_events(times, opens, closes, volumes, symbol="BTCUSDT", horizon=12)
    assert obs == []


def test_baseline_long_mean_and_cost() -> None:
    # 3 根收盘 [100, 101, 102]，horizon=2 → 仅索引 0 有效：102/100-1 = 2%
    times = np.asarray([_T0, _T0 + 300, _T0 + 600], dtype=np.int64)
    closes = np.asarray([100.0, 101.0, 102.0], dtype=np.float64)
    mean, count = baseline_long(times, closes, horizon=2, cost=0.0014)
    assert count == 1
    assert math.isclose(mean, 0.02 - 0.0014)


def test_analyze_pullback_lift_and_p() -> None:
    events = [
        PullbackObs(
            timestamp=_T0 + i * 86_400,
            symbol="BTCUSDT",
            index=20,
            gross=0.01,
            net=0.01 - 0.0014,
        )
        for i in range(40)
    ]
    summary = analyze_pullback(
        events, baseline_mean=-0.002, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0
    )
    expected_lift = (0.01 - 0.0014) - (-0.002)
    assert summary.n == 40
    assert math.isclose(summary.event_mean, 0.01 - 0.0014)
    assert math.isclose(summary.lift, expected_lift)
    assert summary.lift_ci_low > 0
    assert summary.p_value < 0.05
    assert math.isclose(summary.train_lift, expected_lift)
    assert math.isclose(summary.holdout_lift, expected_lift)
