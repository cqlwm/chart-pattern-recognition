"""交易心得 C90 盈亏比 5:1 + 单笔 1% 风险（evaluation/notes_rr_bracket.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_rr_bracket import (
    RRTrade,
    analyze_rr,
    equity_stats,
    exit_reason_counts,
    rr_bracket_spec_hash,
    simulate_rr_bracket,
)

_T0 = 1_736_467_200
_STEP = 300


def test_spec_hash_stable() -> None:
    assert rr_bracket_spec_hash() == "ce5a3992ba01193f"


def _sim(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    flags: list[bool],
    trend: list[int],
    atr: list[float],
    *,
    risk_atr: float = 1.0,
    target_r: float = 5.0,
    time_stop: int = 288,
) -> tuple[list[RRTrade], int]:
    n = len(closes)
    times = _T0 + np.arange(n, dtype=np.int64) * _STEP
    return simulate_rr_bracket(
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        times,
        np.asarray(flags, dtype=bool),
        np.asarray(trend, dtype=np.int64),
        np.asarray(atr, dtype=np.float64),
        symbol="BTCUSDT",
        risk_atr=risk_atr,
        target_r=target_r,
        time_stop_bars=time_stop,
    )


def test_long_target_hit_r_net_and_cost_r() -> None:
    # entry=100, ATR=2 → stop=98, target=110；bar1 high=110.5 触目标
    trades, unresolved = _sim(
        highs=[100.0, 110.5, 100.0],
        lows=[100.0, 99.0, 99.0],
        closes=[100.0, 105.0, 100.0],
        flags=[True, False, False],
        trend=[1, 1, 1],
        atr=[2.0, 2.0, 2.0],
    )
    assert unresolved == 0 and len(trades) == 1
    t = trades[0]
    assert t.exit_reason == "tp"
    assert math.isclose(t.r_gross, 5.0)
    assert math.isclose(t.cost_r, 100.0 * 0.0014 / 2.0)
    assert math.isclose(t.r_net, 5.0 - 100.0 * 0.0014 / 2.0)


def test_long_same_bar_target_and_stop_takes_stop_first() -> None:
    trades, _ = _sim(
        highs=[100.0, 111.0, 100.0],
        lows=[100.0, 97.0, 99.0],
        closes=[100.0, 100.0, 100.0],
        flags=[True, False, False],
        trend=[1, 1, 1],
        atr=[2.0, 2.0, 2.0],
    )
    assert len(trades) == 1
    assert trades[0].exit_reason == "sl"
    assert math.isclose(trades[0].r_gross, -1.0)
    assert math.isclose(trades[0].r_net, -1.0 - 0.07)


def test_short_target_and_stop_mirror() -> None:
    tp, _ = _sim(
        highs=[100.0, 101.0, 100.0],
        lows=[100.0, 89.5, 99.0],
        closes=[100.0, 91.0, 100.0],
        flags=[True, False, False],
        trend=[-1, -1, -1],
        atr=[2.0, 2.0, 2.0],
    )
    assert tp[0].direction == -1 and tp[0].exit_reason == "tp"
    assert math.isclose(tp[0].r_gross, 5.0)

    sl, _ = _sim(
        highs=[100.0, 104.5, 100.0],
        lows=[100.0, 95.0, 99.0],
        closes=[100.0, 100.0, 100.0],
        flags=[True, False, False],
        trend=[-1, -1, -1],
        atr=[2.0, 2.0, 2.0],
    )
    assert sl[0].exit_reason == "sl"
    assert math.isclose(sl[0].r_gross, -1.0)


def test_time_stop_and_net_cost_in_r() -> None:
    trades, _ = _sim(
        highs=[100.0, 100.2, 100.2, 100.2],
        lows=[100.0, 99.8, 99.8, 99.8],
        closes=[100.0, 100.0, 100.0, 100.0],
        flags=[True, False, False, False],
        trend=[1, 1, 1, 1],
        atr=[2.0, 2.0, 2.0, 2.0],
        time_stop=2,
    )
    assert len(trades) == 1
    assert trades[0].exit_reason == "time"
    assert trades[0].bars_held == 2
    assert math.isclose(trades[0].r_net, -0.07)


def test_single_position_and_unresolved() -> None:
    # bar0 入场，bar1 又出信号被忽略；到达数据末端未平仓 → unresolved=1
    trades, unresolved = _sim(
        highs=[100.0, 100.2, 100.2],
        lows=[100.0, 99.8, 99.8],
        closes=[100.0, 100.0, 100.0],
        flags=[True, True, False],
        trend=[1, 1, 1],
        atr=[2.0, 2.0, 2.0],
        time_stop=5,
    )
    assert trades == [] and unresolved == 1


def test_nan_atr_signal_skipped() -> None:
    trades, unresolved = _sim(
        highs=[100.0, 101.0, 101.0],
        lows=[100.0, 99.0, 99.0],
        closes=[100.0, 100.5, 100.5],
        flags=[True, False, False],
        trend=[1, 1, 1],
        atr=[float("nan"), 2.0, 2.0],
    )
    assert trades == [] and unresolved == 0


def test_analyze_rr_stats_and_exit_counts() -> None:
    trades = [
        RRTrade("BTCUSDT", _T0 + i * 86_400, _T0 + i * 86_400 + 300, 1, 100.0, 110.0,
                2.0, 0.02, 0.07, 5.0, 4.93, "tp", 1)
        for i in range(40)
    ]
    summary = analyze_rr(trades, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_r, 4.93)
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
    assert exit_reason_counts(trades) == {"tp": 40}


def test_equity_stats_one_percent_risk() -> None:
    # 两笔 +1R 后一笔 -1R，每笔风险 1%：1.01 * 1.01 * 0.99
    trades = [
        RRTrade("BTCUSDT", _T0, _T0 + 300, 1, 100.0, 100.0, 1.0, 0.01, 0.0, 1.0, 1.0, "tp", 1),
        RRTrade("BTCUSDT", _T0 + 300, _T0 + 600, 1, 100.0, 100.0, 1.0, 0.01, 0.0, 1.0, 1.0, "tp", 1),
        RRTrade("BTCUSDT", _T0 + 600, _T0 + 900, 1, 100.0, 100.0, 1.0, 0.01, 0.0, -1.0, -1.0, "sl", 1),
    ]
    final, mdd = equity_stats(trades)
    assert math.isclose(final, 1.01 * 1.01 * 0.99, rel_tol=1e-12)
    assert mdd > 0.0
