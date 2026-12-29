"""交易心得 C76 8 点入场逻辑（evaluation/notes_open8.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_open8 import (
    build_open8_trades,
    completed_bar_index,
    day_entry_times,
    open8_spec_hash,
    open8_v2_spec_hash,
    signal_ok_at,
)

_T0 = 1_736_467_200  # 2025-01-11 00:00 UTC
_DAY = 86_400


def test_spec_hashes_stable() -> None:
    assert open8_spec_hash("open8_shanghai") == "32c7284ec4f93e4b"
    assert open8_spec_hash("open8_utc") == "21fe93ee1960e0c7"
    assert open8_v2_spec_hash("open8_shanghai_v2") == "208babacf9870557"
    assert open8_v2_spec_hash("open8_utc_v2") == "a7da2f1dd86a5645"


def test_day_entry_times_shanghai_and_utc() -> None:
    days = [_T0, _T0 + _DAY]
    sh = day_entry_times(days, "open8_shanghai")
    utc = day_entry_times(days, "open8_utc")
    assert sh == [_T0, _T0 + _DAY]  # 08:00 CST = 00:00 UTC
    assert utc == [_T0 + 8 * 3600, _T0 + _DAY + 8 * 3600]


def test_completed_bar_index_boundaries() -> None:
    times = np.asarray([_T0, _T0 + 14_400, _T0 + 28_800], dtype=np.int64)
    assert completed_bar_index(times, _T0 + 14_400 - 1, 14_400) == -1
    assert completed_bar_index(times, _T0 + 14_400, 14_400) == 0
    assert completed_bar_index(times, _T0 + 28_800, 14_400) == 1
    assert completed_bar_index(times, _T0 + 100_000, 14_400) == 2


def test_signal_ok_at_requires_4h_bull_and_1h_breakout() -> None:
    t4 = np.asarray([_T0, _T0 + 14_400], dtype=np.int64)
    trend4 = np.asarray([1, 1], dtype=np.int64)
    t1 = np.asarray([_T0 + 12 * 3600, _T0 + 13 * 3600], dtype=np.int64)
    bo1 = np.asarray([False, True])
    trend1 = np.asarray([1, 1], dtype=np.int64)
    t = _T0 + 14 * 3600  # 最新完成 4h=idx1（T0+4h 收于 8h），最新完成 1h=13h 那根
    assert signal_ok_at(t, t4, trend4, t1, bo1, trend1) is True

    # 最新完成 4h 趋势不为正 → False
    assert signal_ok_at(t, t4, np.asarray([1, 0]), t1, bo1, trend1) is False
    # 在 13:30 时最新完成的 1h 是 12h 那根（breakout=False）→ False
    assert signal_ok_at(_T0 + 13 * 3600 + 1800, t4, trend4, t1, bo1, trend1) is False
    # 最新 1h 趋势为负 → False
    assert signal_ok_at(t, t4, trend4, t1, bo1, np.asarray([1, -1])) is False
    # 没有已完成的 bar → False
    assert signal_ok_at(_T0 + 100, t4, trend4, t1, bo1, trend1) is False


def test_signal_ok_at_lookback_window() -> None:
    t4 = np.asarray([_T0], dtype=np.int64)
    trend4 = np.asarray([1], dtype=np.int64)
    t1 = _T0 + np.arange(15, dtype=np.int64) * 3600
    flags1 = np.zeros(15, dtype=bool)
    flags1[5] = True  # 较早的一根出现看多突破
    trend1 = np.ones(15, dtype=np.int64)
    at = int(t1[14] + 3600)  # 最新完成 1h = index 14（非 breakout）
    assert signal_ok_at(at, t4, trend4, t1, flags1, trend1, lookback_1h_bars=1) is False
    assert signal_ok_at(at, t4, trend4, t1, flags1, trend1, lookback_1h_bars=12) is True
    # 超出 12 根窗口：把 breakout 移到 index 1，距 index14 共 13 根 → False
    flags_far = np.zeros(15, dtype=bool)
    flags_far[1] = True
    assert signal_ok_at(at, t4, trend4, t1, flags_far, trend1, lookback_1h_bars=12) is False
    # 当前 1h trend 不为正 → 即使窗口内有 breakout 也不成立
    trend_neg = np.ones(15, dtype=np.int64)
    trend_neg[14] = -1
    assert signal_ok_at(at, t4, trend4, t1, flags1, trend_neg, lookback_1h_bars=12) is False


def test_build_open8_trades_enters_at_open_and_exits_288_bars_later() -> None:
    # 5m 序列：从 _T0 开始 400 根，entry_ts = _T0 + 0（open 100），exit bar idx=288 close=105
    n = 400
    times5 = _T0 + np.arange(n, dtype=np.int64) * 300
    opens = np.full(n, 100.0)
    closes = np.full(n, 100.0)
    closes[288] = 105.0
    t4 = np.asarray([_T0 - 14_400], dtype=np.int64)
    trend4 = np.asarray([1], dtype=np.int64)
    t1 = np.asarray([_T0 - 3600], dtype=np.int64)
    bo1 = np.asarray([True])
    trend1 = np.asarray([1], dtype=np.int64)
    trades = build_open8_trades(
        times5, opens, closes, t4, trend4, t1, bo1, trend1,
        [_T0], symbol="BTCUSDT", hold_bars=288, cost=0.0014,
    )
    assert len(trades) == 1
    t = trades[0]
    assert t.entry_time == _T0
    assert math.isclose(t.entry_price, 100.0)
    assert math.isclose(t.exit_price, 105.0)
    assert math.isclose(t.net_return, 0.05 - 0.0014)
    assert t.exit_reason == "horizon"
    assert t.bars_held == 288


def test_build_open8_trades_skips_missing_entry_missing_hold_or_signal() -> None:
    n = 300
    times5 = _T0 + np.arange(n, dtype=np.int64) * 300
    opens = np.full(n, 100.0)
    closes = np.full(n, 100.0)
    t4 = np.asarray([_T0 - 14_400], dtype=np.int64)
    trend4 = np.asarray([1], dtype=np.int64)
    t1 = np.asarray([_T0 - 3600], dtype=np.int64)
    bo1 = np.asarray([False])  # 1h 无 breakout → 无交易
    trend1 = np.asarray([1], dtype=np.int64)
    trades = build_open8_trades(
        times5, opens, closes, t4, trend4, t1, bo1, trend1,
        [_T0], symbol="BTCUSDT", hold_bars=288, cost=0.0014,
    )
    assert trades == []
    # 时间点不存在于 5m 序列 → 跳过
    trades2 = build_open8_trades(
        times5, opens, closes, t4, trend4, t1, np.asarray([True]), trend1,
        [_T0 + 1], symbol="BTCUSDT", hold_bars=288, cost=0.0014,
    )
    assert trades2 == []
    # 持有长度不足（idx 5 + 288 >= 300）→ 跳过
    bo1_ok = np.asarray([True])
    # 用 entry 时间 = 时刻 index 20 的位置，t1 需要最新完成的 1h 是 breakout：直接改 t1 于 index20 前
    trades3 = build_open8_trades(
        times5, opens, closes, t4, trend4,
        np.asarray([int(times5[20]) - 3600]), bo1_ok, trend1,
        [int(times5[20])], symbol="BTCUSDT", hold_bars=288, cost=0.0014,
    )
    assert trades3 == []
