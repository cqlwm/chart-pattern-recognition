"""交易心得 C74 / C75 括号出场（evaluation/notes_bracket.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_bracket import (
    Trade,
    analyze_trades,
    bracket_spec_hash,
    exit_reason_counts,
    simulate_bracket,
)

_T0 = 1_736_467_200  # 2025-01-11，自洽即可
_STEP = 300


def _sim(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    breakouts: list[bool],
    trends: list[int],
    *,
    use_bracket: bool = True,
    use_time_stop: bool = True,
    time_stop_bars: int = 288,
):
    n = len(closes)
    times = [_T0 + i * _STEP for i in range(n)]
    return simulate_bracket(
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        np.asarray(times, dtype=np.int64),
        np.asarray(breakouts, dtype=bool),
        np.asarray(trends, dtype=np.int64),
        symbol="BTCUSDT",
        use_bracket=use_bracket,
        use_time_stop=use_time_stop,
        time_stop_bars=time_stop_bars,
    )


def test_bracket_spec_hashes_stable() -> None:
    assert bracket_spec_hash("bracket_3_3_24h") == "263b45816df7540d"
    assert bracket_spec_hash("bracket_3_3_no_timeout") == "a0eaac1dce413ca2"
    assert bracket_spec_hash("time_24h_only") == "43869b423b971de4"


def test_long_tp_hit() -> None:
    trades, unresolved = _sim(
        highs=[100.0, 103.1, 100.0],
        lows=[99.0, 99.0, 99.0],
        closes=[100.0, 102.0, 100.0],
        breakouts=[True, False, False],
        trends=[1, 1, 1],
    )
    assert unresolved == 0 and len(trades) == 1
    trade = trades[0]
    assert trade.direction == 1
    assert trade.exit_reason == "tp"
    assert math.isclose(trade.exit_price, 103.0)
    assert math.isclose(trade.net_return, 0.03 - 0.0014)
    assert trade.bars_held == 1


def test_long_same_bar_tp_and_sl_takes_stop_first() -> None:
    trades, _ = _sim(
        highs=[100.0, 104.0, 100.0],
        lows=[99.0, 96.0, 99.0],
        closes=[100.0, 100.0, 100.0],
        breakouts=[True, False, False],
        trends=[1, 1, 1],
    )
    assert len(trades) == 1
    assert trades[0].exit_reason == "sl"
    assert math.isclose(trades[0].exit_price, 97.0)
    assert math.isclose(trades[0].net_return, -0.03 - 0.0014)


def test_signal_bar_itself_is_not_exit_bar() -> None:
    # 信号根 high/low 触及 ±3% 也不能当根出场；要从下一根开始
    trades, _ = _sim(
        highs=[110.0, 110.0, 100.0],
        lows=[90.0, 90.0, 99.0],
        closes=[100.0, 100.0, 100.0],
        breakouts=[True, False, False],
        trends=[1, 1, 1],
        use_bracket=False,
        time_stop_bars=2,
    )
    assert len(trades) == 1
    assert trades[0].exit_reason == "time"
    assert math.isclose(trades[0].exit_price, 100.0)
    assert trades[0].bars_held == 2


def test_time_stop_bars_and_net_cost() -> None:
    trades, _ = _sim(
        highs=[100.0, 100.0, 100.0, 100.0],
        lows=[100.0, 100.0, 100.0, 100.0],
        closes=[100.0, 100.0, 100.0, 100.0],
        breakouts=[True, False, False, False],
        trends=[1, 1, 1, 1],
        use_bracket=False,
        time_stop_bars=2,
    )
    assert len(trades) == 1
    assert math.isclose(trades[0].net_return, -0.0014)
    assert math.isclose(trades[0].exit_time, _T0 + 2 * _STEP)


def test_short_tp_and_short_same_bar_stop_first() -> None:
    tp_trades, _ = _sim(
        highs=[101.0, 101.0, 100.0],
        lows=[99.0, 96.9, 99.0],
        closes=[100.0, 98.0, 100.0],
        breakouts=[True, False, False],
        trends=[-1, -1, -1],
    )
    assert tp_trades[0].direction == -1
    assert tp_trades[0].exit_reason == "tp"
    assert math.isclose(tp_trades[0].net_return, 0.03 - 0.0014)

    sl_trades, _ = _sim(
        highs=[101.0, 104.0, 100.0],
        lows=[99.0, 96.0, 99.0],
        closes=[100.0, 100.0, 100.0],
        breakouts=[True, False, False],
        trends=[-1, -1, -1],
    )
    assert sl_trades[0].exit_reason == "sl"
    assert math.isclose(sl_trades[0].net_return, -0.03 - 0.0014)


def test_single_position_ignores_signals_while_open() -> None:
    # bar0 开多，bar1 又有 breakout（被忽略），bar3 平仓；bar4 再开
    highs = [100.0] * 8
    lows = [100.0] * 8
    closes = [100.0] * 8
    trades, unresolved = _sim(
        highs=highs,
        lows=lows,
        closes=closes,
        breakouts=[True, True, False, False, True, False, False, False],
        trends=[1] * 8,
        use_bracket=False,
        time_stop_bars=3,
    )
    assert unresolved == 0
    assert len(trades) == 2
    assert trades[0].entry_time == _T0
    assert trades[0].exit_time == _T0 + 3 * _STEP
    assert trades[1].entry_time == _T0 + 4 * _STEP


def test_no_same_bar_reentry_after_exit() -> None:
    # bar1 触发出场且当根也是 breakout → 不得当根再入场；bar2 breakout 才入场
    highs = [100.0, 100.0, 100.5, 100.5, 100.5, 100.5]
    lows = [100.0, 100.0, 99.5, 99.5, 99.5, 99.5]
    closes = [100.0, 100.0, 100.0, 100.0, 100.0, 100.0]
    trades, _ = _sim(
        highs=highs,
        lows=lows,
        closes=closes,
        breakouts=[True, True, True, False, False, False],
        trends=[1, 1, 1, 1, 1, 1],
        use_bracket=False,
        time_stop_bars=1,
    )
    assert len(trades) == 2
    assert trades[0].exit_time == _T0 + _STEP
    assert trades[1].entry_time == _T0 + 2 * _STEP


def test_unresolved_position_is_excluded_and_counted() -> None:
    trades, unresolved = _sim(
        highs=[100.0, 100.0],
        lows=[100.0, 100.0],
        closes=[100.0, 100.0],
        breakouts=[True, False],
        trends=[1, 1],
        use_bracket=False,
        use_time_stop=False,
    )
    assert trades == []
    assert unresolved == 1


def test_analyze_trades_stats() -> None:
    trades = [
        Trade(
            symbol="BTCUSDT",
            entry_time=_T0 + i * 86_400,
            exit_time=_T0 + i * 86_400 + 300,
            direction=1,
            entry_price=100.0,
            exit_price=101.0,
            net_return=0.01 - 0.0014,
            exit_reason="tp",
            bars_held=1,
        )
        for i in range(40)
    ]
    summary = analyze_trades(trades, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_net, 0.01 - 0.0014)
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.01 - 0.0014)
    assert math.isclose(summary.holdout_mean, 0.01 - 0.0014)


def test_exit_reason_counts() -> None:
    trades = [
        Trade("BTCUSDT", _T0, _T0 + 300, 1, 100.0, 103.0, 0.0286, "tp", 1),
        Trade("BTCUSDT", _T0 + 600, _T0 + 900, 1, 100.0, 97.0, -0.0314, "sl", 1),
        Trade("BTCUSDT", _T0 + 1200, _T0 + 1500, 1, 100.0, 100.0, -0.0014, "time", 2),
    ]
    assert exit_reason_counts(trades) == {"tp": 1, "sl": 1, "time": 1}
