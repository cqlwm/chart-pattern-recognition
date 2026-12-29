"""交易心得 C07–C10 AlphaValue + SAR（evaluation/notes_sar.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_bracket import Trade
from chart_pattern_recognition.evaluation.notes_sar import (
    analyze_trades,
    parabolic_sar,
    run_sar_strategy,
    sar_spec_hash,
)

_T0 = 1_736_467_200
_STEP = 300


def _run(
    closes: list[float],
    alpha: list[float],
    dirs: list[int],
    *,
    entry_rule: str,
    exit_rule: str,
    opens: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    max_hold_bars: int = 288,
) -> tuple[list[Trade], int]:
    n = len(closes)
    c = np.asarray(closes, dtype=np.float64)
    o = c if opens is None else np.asarray(opens, dtype=np.float64)
    h = (c + 0.5) if highs is None else np.asarray(highs, dtype=np.float64)
    low = (c - 0.5) if lows is None else np.asarray(lows, dtype=np.float64)
    times = np.asarray([_T0 + i * _STEP for i in range(n)], dtype=np.int64)
    return run_sar_strategy(
        o,
        h,
        low,
        c,
        times,
        np.asarray(alpha, dtype=np.float64),
        np.asarray(dirs, dtype=np.int64),
        symbol="BTCUSDT",
        entry_rule=entry_rule,
        exit_rule=exit_rule,
        max_hold_bars=max_hold_bars,
    )


# ------------------------------------------------------------------ PSAR


def test_parabolic_sar_uptrend_then_reversal() -> None:
    closes = np.asarray([100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 90.0])
    highs = closes + 1.0
    lows = closes - 1.0
    sar, direction = parabolic_sar(highs, lows, closes)
    assert direction[0] == 1
    assert direction[4] == 1, "持续创新高时不应翻空"
    assert sar[4] < lows[4], "上升趋势中 SAR 必须位于价格下方"
    assert direction[6] == -1, "暴跌跌破 SAR 后应翻空"
    assert math.isclose(sar[0], lows[0])


def test_parabolic_sar_downtrend_then_reversal() -> None:
    closes = np.asarray([100.0, 99.0, 98.0, 97.0, 96.0, 105.0])
    highs = closes + 1.0
    lows = closes - 1.0
    sar, direction = parabolic_sar(highs, lows, closes)
    assert direction[0] == -1
    assert direction[3] == -1
    assert sar[3] > highs[3], "下降趋势中 SAR 必须位于价格上方"
    assert direction[5] == 1, "暴涨突破 SAR 后应翻多"


# ------------------------------------------------------------------ 入场规则


def test_alpha_break_entry_requires_sar_support() -> None:
    closes = [100.0, 101.0, 101.5, 102.0]
    alpha = [100.5, 99.5, 99.5, 99.5]
    trades, _ = _run(
        closes,
        alpha,
        dirs=[1, 1, 1, 1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="plain_sar_flip",
        max_hold_bars=2,
    )
    assert len(trades) == 1
    assert trades[0].entry_price == 101.0
    assert trades[0].entry_time == _T0 + _STEP
    assert trades[0].direction == 1

    # SAR 同向支持为 -1，做多信号作废
    trades2, _ = _run(
        closes,
        alpha,
        dirs=[1, -1, -1, -1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="plain_sar_flip",
        max_hold_bars=2,
    )
    assert trades2 == []


def test_sar_break_entry_requires_alpha_support() -> None:
    closes = [100.0, 99.0, 101.0, 101.0, 99.0]
    alpha = [99.5, 99.5, 99.5, 99.5, 99.5]
    trades, _ = _run(
        closes,
        alpha,
        dirs=[-1, -1, 1, 1, -1],
        entry_rule="sar_break_alpha_ok",
        exit_rule="plain_sar_flip",
    )
    assert len(trades) == 1
    assert trades[0].entry_time == _T0 + 2 * _STEP
    assert trades[0].entry_price == 101.0
    assert math.isclose(trades[0].net_return, 99.0 / 101.0 - 1.0 - 0.0014)

    # 翻多当根 close 不在 alpha 上方 → 不入场
    trades2, _ = _run(
        [100.0, 99.0, 98.0, 99.0, 100.0],
        [99.5] * 5,
        dirs=[-1, -1, 1, 1, 1],
        entry_rule="sar_break_alpha_ok",
        exit_rule="plain_sar_flip",
    )
    assert trades2 == []


# ------------------------------------------------------------------ 出场规则


def test_plain_exit_on_sar_flip_and_cost() -> None:
    closes = [100.0, 101.0, 100.0, 99.0, 98.0]
    alpha = [100.5, 99.5, 99.5, 99.5, 99.5]
    trades, _ = _run(
        closes,
        alpha,
        dirs=[1, 1, 1, -1, -1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="plain_sar_flip",
    )
    assert len(trades) == 1
    trade = trades[0]
    assert trade.exit_reason == "sar_flip"
    assert trade.exit_time == _T0 + 3 * _STEP
    assert trade.bars_held == 2
    assert math.isclose(trade.net_return, 99.0 / 101.0 - 1.0 - 0.0014)


def test_doc_exit_c10_exits_when_new_direction_alpha_supported() -> None:
    closes = [100.0, 101.0, 100.0, 98.0, 97.0]
    alpha = [100.5, 99.5, 99.5, 100.0, 100.0]
    trades, _ = _run(
        closes,
        alpha,
        dirs=[1, 1, 1, -1, -1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="doc_c09_c10",
    )
    assert len(trades) == 1
    trade = trades[0]
    assert trade.exit_reason == "sar_flip"
    assert trade.exit_time == _T0 + 3 * _STEP
    assert math.isclose(trade.exit_price, 98.0)


def test_doc_exit_c09_switches_to_alpha_target_and_fills() -> None:
    closes = [100.0, 101.0, 103.0, 103.0, 102.5]
    opens = [100.0, 101.0, 103.0, 103.0, 102.5]
    lows = [99.5, 100.5, 102.5, 102.5, 101.5]
    highs = [100.5, 101.5, 103.5, 103.5, 103.0]
    alpha = [101.5, 100.0, 101.0, 102.0, 102.0]
    # 入场 bar1（101）；bar3 SAR 翻空且 close=103 > alpha=102（C10 不成立），
    # alpha=102 > entry=101（C09 盈利）→ 切到目标 102；bar4 low=101.5 触达 → 102 成交
    trades, _ = _run(
        closes,
        alpha,
        dirs=[1, 1, 1, -1, -1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="doc_c09_c10",
        opens=opens,
        highs=highs,
        lows=lows,
    )
    assert len(trades) == 1
    trade = trades[0]
    assert trade.exit_reason == "alpha_target"
    assert trade.exit_time == _T0 + 4 * _STEP
    assert math.isclose(trade.exit_price, 102.0)
    assert math.isclose(trade.net_return, 102.0 / 101.0 - 1.0 - 0.0014)


def test_doc_exit_fallback_when_alpha_not_profitable() -> None:
    closes = [100.0, 101.0, 102.0, 103.0, 102.0]
    alpha = [100.5, 99.5, 99.5, 99.0, 99.0]
    # bar3 翻空：close=103 不满足 C10（需 < alpha=99）；alpha=99 < entry=101，不满足 C09 → 平仓
    trades, _ = _run(
        closes,
        alpha,
        dirs=[1, 1, 1, -1, -1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="doc_c09_c10",
    )
    assert len(trades) == 1
    assert trades[0].exit_reason == "sar_flip"
    assert math.isclose(trades[0].exit_price, 103.0)


def test_time_stop_and_single_position() -> None:
    closes = [100.0, 101.0, 99.0, 101.5, 101.0]
    alpha = [100.0, 100.0, 100.0, 100.0, 100.0]
    trades, unresolved = _run(
        closes,
        alpha,
        dirs=[1, 1, 1, 1, 1],
        entry_rule="alpha_break_sar_ok",
        exit_rule="doc_c09_c10",
        max_hold_bars=3,
    )
    # bar1 入场（101），bar3 再次出现做多突破信号但持仓中忽略，bar4 满 3 根时间平仓
    assert unresolved == 0
    assert len(trades) == 1
    assert trades[0].entry_time == _T0 + _STEP
    assert trades[0].exit_time == _T0 + 4 * _STEP
    assert trades[0].exit_reason == "time"
    assert math.isclose(trades[0].net_return, -0.0014)


def test_sar_spec_hashes_stable() -> None:
    assert sar_spec_hash("alpha_break_plain") == "d8ac83270c703608"
    assert sar_spec_hash("alpha_break_doc_exit") == "04f3df0b07f461d3"
    assert sar_spec_hash("sar_break_plain") == "539ebb5570424448"
    assert sar_spec_hash("sar_break_doc_exit") == "b722eaa3a27cf731"


def test_analyze_import_shared_trade_summary() -> None:
    trades = [
        Trade(
            symbol="BTCUSDT",
            entry_time=_T0 + i * 86_400,
            exit_time=_T0 + i * 86_400 + 300,
            direction=1,
            entry_price=100.0,
            exit_price=101.0,
            net_return=0.01 - 0.0014,
            exit_reason="sar_flip",
            bars_held=1,
        )
        for i in range(40)
    ]
    summary = analyze_trades(trades, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert summary.ci_low > 0
    assert summary.p_value < 0.05
