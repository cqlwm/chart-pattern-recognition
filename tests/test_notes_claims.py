"""交易心得主张验证（evaluation/notes_claims.py）单元测试。

覆盖：
- 日线偏向三个臂（own_body / own_close / vote4_basket）的入场、成本、跳过规则；
- 池化 lift、基线、置换 p、时间切分；
- 伦敦-纽约交集的 DST 窗口、5m 收益、对照窗口、缺失 K 线剔除；
- 波动率比与 Tier 判定边界。
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from chart_pattern_recognition.core.evidence_tier import EvidenceTier
from chart_pattern_recognition.evaluation.notes_claims import (
    COST,
    DailyObs,
    PriceBar,
    SessionObs,
    SessionWindow,
    analyze_daily,
    analyze_session,
    basket_series,
    control_windows,
    daily_bodies,
    daily_series,
    daily_spec_hash,
    price_map,
    session_series,
    session_spec_hash,
    session_windows,
    sign,
    tier_for,
    volatility_ratios,
)

_T0 = 1_704_067_200  # 2024-01-01 00:00 UTC
_DAY = 86_400


def _daily_frame(rows: list[tuple[int, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": [row[0] for row in rows],
            "open": [row[1] for row in rows],
            "close": [row[2] for row in rows],
        }
    )


def _full_day(day_start: int) -> dict[int, PriceBar]:
    """288 根 5m K，价格恒为 100，覆盖完整 UTC 日。"""
    bars: dict[int, PriceBar] = {}
    for idx in range(288):
        bars[day_start + idx * 300] = (100.0, 100.0, 100.0, 100.0)
    return bars


# ------------------------------------------------------------------ sign / 日线


def test_sign_zero_is_flat() -> None:
    assert sign(1.0) == 1
    assert sign(-0.1) == -1
    assert sign(0.0) == 0


def test_daily_own_body_uses_prior_body_and_open_to_close() -> None:
    frame = _daily_frame([(_T0, 100.0, 110.0), (_T0 + _DAY, 110.0, 121.0)])
    series = daily_series({"BTCUSDT": frame}, "own_body")
    obs = series["BTCUSDT"]
    assert len(obs) == 1, "需要前一日与当日两根 K，只应产生一条"
    assert obs[0].timestamp == _T0 + _DAY
    assert obs[0].direction == 1
    assert math.isclose(obs[0].gross, 0.1)
    assert math.isclose(obs[0].net, 0.1 - COST)


def test_daily_own_body_skips_flat_prior_day() -> None:
    frame = _daily_frame(
        [(_T0, 100.0, 100.0), (_T0 + _DAY, 100.0, 110.0), (_T0 + 2 * _DAY, 110.0, 99.0)]
    )
    series = daily_series({"BTCUSDT": frame}, "own_body")
    obs = series["BTCUSDT"]
    assert len(obs) == 1, "第一日前一日平盘应跳过，第二日前一日实体为正应保留"
    assert obs[0].timestamp == _T0 + 2 * _DAY
    assert obs[0].direction == 1
    assert math.isclose(obs[0].gross, 99.0 / 110.0 - 1.0)


def test_daily_own_body_skips_gap_day() -> None:
    frame = _daily_frame(
        [(_T0, 100.0, 110.0), (_T0 + 2 * _DAY, 110.0, 120.0)]
    )
    series = daily_series({"BTCUSDT": frame}, "own_body")
    assert series["BTCUSDT"] == [], "前一根不是相邻交易日时应跳过"


def test_daily_own_close_requires_two_prior_days() -> None:
    frame = _daily_frame(
        [
            (_T0, 100.0, 105.0),
            (_T0 + _DAY, 104.0, 99.0),
            (_T0 + 2 * _DAY, 99.0, 108.0),
        ]
    )
    series = daily_series({"BTCUSDT": frame}, "own_close")
    obs = series["BTCUSDT"]
    assert len(obs) == 1
    assert obs[0].timestamp == _T0 + 2 * _DAY
    assert obs[0].direction == -1, "close[1]=99 < close[0]=105 → 前日跌，次日做空"

def test_daily_vote_requires_majority_and_skips_tie() -> None:
    # t0 实体：BTC + / ETH + / SOL + / DOGE - → 3:1 多数做多
    frames = {
        "BTCUSDT": _daily_frame([(_T0, 100.0, 110.0), (_T0 + _DAY, 100.0, 110.0)]),
        "ETHUSDT": _daily_frame([(_T0, 100.0, 110.0), (_T0 + _DAY, 100.0, 110.0)]),
        "SOLUSDT": _daily_frame([(_T0, 100.0, 110.0), (_T0 + _DAY, 100.0, 110.0)]),
        "DOGEUSDT": _daily_frame([(_T0, 110.0, 100.0), (_T0 + _DAY, 100.0, 110.0)]),
    }
    series = daily_series(frames, "vote4_basket")
    assert len(series["BASKET"]) == 1
    obs = series["BASKET"][0]
    assert obs.direction == 1
    assert math.isclose(obs.gross, 0.1)
    assert math.isclose(obs.net, 0.1 - COST)
    assert len(series["BTCUSDT"]) == 1 and len(series["DOGEUSDT"]) == 1

    # 2:2 平票 → 不交易
    frames["DOGEUSDT"] = _daily_frame([(_T0, 100.0, 90.0), (_T0 + _DAY, 100.0, 110.0)])
    frames["ETHUSDT"] = _daily_frame([(_T0, 100.0, 90.0), (_T0 + _DAY, 100.0, 110.0)])
    tied = daily_series(frames, "vote4_basket")
    assert tied["BASKET"] == [], "2:2 平票必须跳过"


# ------------------------------------------------------------------ analyze_daily


def _obs(ts: int, direction: int, raw_return: float, symbol: str = "BTCUSDT") -> DailyObs:
    gross = direction * raw_return
    return DailyObs(
        timestamp=ts,
        symbol=symbol,
        direction=direction,
        gross=gross,
        net=gross - COST,
    )


def test_analyze_daily_lift_baseline() -> None:
    # 方向 [+1,+1,-1,-1]，毛收益 [+0.01,+0.03,+0.02,+0.04]
    # gross_mean = (0.01+0.03-0.02-0.04)/4 = -0.005；mean(s)=0 → baseline=0 → lift=-0.005
    series = {
        "BTCUSDT": [
            _obs(_T0 + i * _DAY, d, r)
            for i, (d, r) in enumerate([(1, 0.01), (1, 0.03), (-1, 0.02), (-1, 0.04)])
        ]
    }
    summary = analyze_daily(series, split_ts=_T0 + 2 * _DAY, n_boot=50, n_perm=50)
    assert summary.n == 4
    assert math.isclose(summary.gross_mean, -0.005)
    assert math.isclose(summary.baseline_gross, 0.0)
    assert math.isclose(summary.lift, -0.005)
    assert math.isclose(summary.mean_net, -0.005 - COST)
    assert 0.0 <= summary.p_value <= 1.0


def test_analyze_daily_all_long_has_zero_lift() -> None:
    obs = [_obs(_T0 + i * _DAY, 1, 0.01) for i in range(4)]
    summary = analyze_daily({"BTCUSDT": obs}, split_ts=_T0 + 2 * _DAY, n_boot=50, n_perm=50)
    assert math.isclose(summary.lift, 0.0, abs_tol=1e-12), "全多头的 lift 必须为 0"


def test_analyze_daily_lift_uses_raw_return_not_gross() -> None:
    # 方向 [+1,+1,+1,-1]，原始收益 [0.01,0.02,0.03,0.04]
    # gross = [0.01,0.02,0.03,-0.04]；mean(s)=0.5，mean(r)=0.025 → baseline=+0.0125
    # lift = 0.005 - 0.0125 = -0.0075；若误把 gross 当 raw 会得到 +0.0025
    series = {
        "BTCUSDT": [
            _obs(_T0 + i * _DAY, d, r)
            for i, (d, r) in enumerate([(1, 0.01), (1, 0.02), (1, 0.03), (-1, 0.04)])
        ]
    }
    summary = analyze_daily(series, split_ts=_T0 + 2 * _DAY, n_boot=50, n_perm=50)
    assert math.isclose(summary.gross_mean, 0.005)
    assert math.isclose(summary.baseline_gross, 0.0125)
    assert math.isclose(summary.lift, -0.0075)


def test_analyze_daily_train_holdout_split() -> None:
    series = {
        "BTCUSDT": [
            _obs(_T0, 1, 0.01),
            _obs(_T0 + _DAY, 1, 0.03),
            _obs(_T0 + 2 * _DAY, 1, -0.01),
        ]
    }
    summary = analyze_daily(series, split_ts=_T0 + 2 * _DAY, n_boot=50, n_perm=50)
    assert math.isclose(summary.train_mean, 0.02 - COST)
    assert math.isclose(summary.holdout_mean, -0.01 - COST)


def test_daily_spec_hashes_stable() -> None:
    assert daily_spec_hash("own_body") == "839c2d47bcb42760"
    assert daily_spec_hash("own_close") == "103a535c6fe474dc"
    assert daily_spec_hash("vote4_basket") == "078d5a932d49c423"


# ------------------------------------------------------------------ session windows


def _utc_ts(y: int, m: int, d: int, hour: int, minute: int) -> int:
    return int(datetime(y, m, d, hour, minute, tzinfo=UTC).timestamp())


def test_session_windows_winter_and_summer_dst() -> None:
    windows = {w.day: w for w in session_windows(date(2026, 1, 15), date(2026, 7, 15))}
    winter = windows["2026-01-15"]
    assert winter.overlap_start == _utc_ts(2026, 1, 15, 14, 30)
    assert winter.overlap_end == _utc_ts(2026, 1, 15, 16, 30)
    assert winter.extended_start == _utc_ts(2026, 1, 15, 13, 30)
    assert winter.extended_end == _utc_ts(2026, 1, 15, 17, 30)

    summer = windows["2026-07-15"]
    assert summer.overlap_start == _utc_ts(2026, 7, 15, 13, 30)
    assert summer.overlap_end == _utc_ts(2026, 7, 15, 15, 30)
    assert summer.extended_start == _utc_ts(2026, 7, 15, 12, 30)
    assert summer.extended_end == _utc_ts(2026, 7, 15, 16, 30)


def test_control_windows_exclude_treatment() -> None:
    day_start = _T0
    treat_start = day_start + 14 * 3600 + 1800
    treat_end = day_start + 16 * 3600 + 1800
    controls = control_windows(day_start, 7200, treat_start, treat_end)
    # 00:00-22:00 每 30 分钟一个起点 = 45 个；与 14:30-16:30 相交的 7 个被剔除
    assert len(controls) == 38
    for start, end in controls:
        assert end - start == 7200
        assert start >= day_start and end <= day_start + _DAY
        assert not (start < treat_end and end > treat_start)
    # 非整除一天的窗口长度（DST 错位期的 3h / 5h）也能处理
    controls_3h = control_windows(day_start, 3 * 3600, treat_start, treat_end)
    assert controls_3h and all(end - start == 3 * 3600 for start, end in controls_3h)


def test_session_windows_dst_mismatch_is_three_hours() -> None:
    # 2026-03-15：美国已进入夏令时、英国尚未进入 → 交集 13:30-16:30 UTC（3h）
    window = session_windows(date(2026, 3, 15), date(2026, 3, 15))[0]
    assert window.overlap_start == _utc_ts(2026, 3, 15, 13, 30)
    assert window.overlap_end == _utc_ts(2026, 3, 15, 16, 30)
    assert window.overlap_end - window.overlap_start == 3 * 3600
    assert window.extended_end - window.extended_start == 5 * 3600


# ------------------------------------------------------------------ session series


def _session_bar_map(
    day_start: int, *, first_open: float = 100.0, last_close: float = 110.0
) -> dict[int, PriceBar]:
    bars = _full_day(day_start)
    overlap_start = day_start + 14 * 3600 + 1800
    overlap_end = day_start + 16 * 3600 + 1800
    bars[overlap_start] = (first_open, 100.0, 100.0, 100.0)
    bars[overlap_end - 300] = (100.0, 100.0, 100.0, last_close)
    return bars


def _window_for(day: date) -> list[SessionWindow]:
    return session_windows(day, day)


def test_session_overlap_long_return_and_control() -> None:
    d = date(2026, 1, 15)
    window = _window_for(d)[0]
    bars = _session_bar_map(window.day_start)
    legs = session_series({"BTCUSDT": bars}, {"BTCUSDT": {}}, [window], "overlap_long")
    obs = legs["BTCUSDT"]
    assert len(obs) == 1
    assert math.isclose(obs[0].treat_net, 0.1 - COST)
    assert math.isclose(obs[0].control_net, -COST), "对照窗口价格不变，净收益应为 -成本"
    assert math.isclose(obs[0].diff, 0.1)


def test_session_bias_direction_from_prior_day_body() -> None:
    d = date(2026, 1, 15)
    window = _window_for(d)[0]
    bars = _session_bar_map(window.day_start)
    bodies = {"BTCUSDT": {window.day_start - _DAY: -1}}
    legs = session_series({"BTCUSDT": bars}, bodies, [window], "overlap_bias")
    obs = legs["BTCUSDT"]
    assert len(obs) == 1
    assert math.isclose(obs[0].treat_net, -0.1 - COST)


def test_session_skips_missing_window_bar() -> None:
    d = date(2026, 1, 15)
    window = _window_for(d)[0]
    bars = _session_bar_map(window.day_start)
    del bars[window.overlap_start + 600]
    legs = session_series({"BTCUSDT": bars}, {"BTCUSDT": {}}, [window], "overlap_long")
    assert legs["BTCUSDT"] == [], "窗口内缺一根 K 线必须整日剔除"


def test_session_skips_low_day_coverage() -> None:
    d = date(2026, 1, 15)
    window = _window_for(d)[0]
    bars = _session_bar_map(window.day_start)
    for idx in range(100):  # 删掉窗口外 100 根 → 覆盖不足 90%
        del bars[window.day_start + 3600 + idx * 300]
    legs = session_series({"BTCUSDT": bars}, {"BTCUSDT": {}}, [window], "overlap_long")
    assert legs["BTCUSDT"] == []


def test_basket_requires_all_four_legs() -> None:
    d = date(2026, 1, 15)
    window = _window_for(d)[0]
    ts = window.day_start
    legs = {
        "BTCUSDT": [SessionObs(ts, "BTCUSDT", 0.01, 0.0, 0.01)],
        "ETHUSDT": [SessionObs(ts, "ETHUSDT", 0.03, 0.0, 0.03)],
        "SOLUSDT": [SessionObs(ts, "SOLUSDT", 0.05, 0.0, 0.05)],
    }
    assert basket_series(legs) == [], "缺一条腿不应生成篮子"
    legs["DOGEUSDT"] = [SessionObs(ts, "DOGEUSDT", -0.01, 0.0, -0.01)]
    basket = basket_series(legs)
    assert len(basket) == 1
    assert math.isclose(basket[0].treat_net, (0.01 + 0.03 + 0.05 - 0.01) / 4)


def test_analyze_session_stats_and_p() -> None:
    obs = [
        SessionObs(_T0 + i * _DAY, "BASKET", 0.001, 0.0, 0.001)
        for i in range(40)
    ]
    summary = analyze_session(obs, split_ts=_T0 + 28 * _DAY, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_net, 0.001)
    assert math.isclose(summary.mean_diff, 0.001)
    assert summary.ci_low_diff > 0
    assert summary.p_value < 0.05


def test_volatility_ratio() -> None:
    d = date(2026, 1, 15)
    window = _window_for(d)[0]
    bars = _full_day(window.day_start)
    for start in range(window.day_start, window.day_start + _DAY, 300):
        in_overlap = window.overlap_start <= start < window.overlap_end
        if in_overlap:
            bars[start] = (100.0, 102.0, 100.0, 100.5)  # range 2
        else:
            bars[start] = (100.0, 100.5, 100.0, 100.1)  # range 0.5
    ratios = volatility_ratios(bars, [window])
    assert len(ratios) == 1
    range_ratio, abs_ratio = ratios[0]
    assert math.isclose(range_ratio, (2.0 / 100.5) / (0.5 / 100.1), rel_tol=1e-9)
    assert abs_ratio > 1.0


def test_session_spec_hashes_stable() -> None:
    assert session_spec_hash("overlap_long") == "abda574da0b86649"
    assert session_spec_hash("overlap_bias") == "d31311c930bd4ba8"
    assert session_spec_hash("extended_long") == "8688270c38303682"


# ------------------------------------------------------------------ tier


def _tier(
    *,
    n: int = 100,
    mean_net: float = 0.01,
    ci_low: float = 0.001,
    lift: float = 0.01,
    p_adj: float = 0.01,
    train_mean: float = 0.01,
    holdout_mean: float = 0.01,
    positive_symbols: int = 3,
    total_symbols: int = 4,
) -> EvidenceTier:
    return tier_for(
        n=n,
        mean_net=mean_net,
        ci_low=ci_low,
        lift=lift,
        p_adj=p_adj,
        train_mean=train_mean,
        holdout_mean=holdout_mean,
        positive_symbols=positive_symbols,
        total_symbols=total_symbols,
    )


def test_tier_rules() -> None:
    assert _tier() is EvidenceTier.A
    assert _tier(n=29) is EvidenceTier.INSUFFICIENT
    assert _tier(mean_net=0.0) is EvidenceTier.REJECTED
    assert _tier(p_adj=0.20) is EvidenceTier.C
    assert _tier(positive_symbols=1) is EvidenceTier.B
    assert _tier(ci_low=-0.001) is EvidenceTier.B


# ------------------------------------------------------------------ IO 辅助


def test_price_map_and_daily_bodies() -> None:
    frame = pd.DataFrame(
        {
            "time": [_T0, _T0 + _DAY],
            "open": [100.0, 110.0],
            "high": [105.0, 115.0],
            "low": [95.0, 108.0],
            "close": [110.0, 100.0],
        }
    )
    bars = price_map(frame)
    assert bars[_T0] == (100.0, 105.0, 95.0, 110.0)
    bodies = daily_bodies(frame)
    assert bodies[_T0] == 1
    assert bodies[_T0 + _DAY] == -1


@pytest.mark.parametrize("arm", ["own_body", "own_close", "vote4_basket"])
def test_daily_specs_differ_by_arm(arm: str) -> None:
    from chart_pattern_recognition.evaluation.notes_claims import daily_spec

    spec = daily_spec(arm)
    assert spec["arm"] == arm
    assert spec["family"] == "notes-daily-bias"
