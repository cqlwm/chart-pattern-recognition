"""交易心得 C37 趋势段内 AlphaValue 回调/再突破（evaluation/notes_rebreak.py）单元测试。"""

from __future__ import annotations

import math

import numpy as np

from chart_pattern_recognition.evaluation.notes_rebreak import (
    SegmentRec,
    analyze_contrast,
    arm1_day_rows,
    arm2_day_rows,
    exit_trade,
    find_recrosses,
    rebreak_spec_hash,
    segment_records,
)

_T0 = 1_736_467_200
_STEP = 300


def test_spec_hashes_stable() -> None:
    assert rebreak_spec_hash("rebreak2_minus_rebreak1") == "73669fdc6a78e515"
    assert rebreak_spec_hash("rebreak2_fast_minus_slow") == "ef760f050269bf91"


def test_find_recrosses_long_and_short() -> None:
    closes = np.asarray([100.0, 102.0, 98.0, 101.0, 99.0, 103.0])
    alpha = np.full(6, 100.0)
    assert find_recrosses(closes, alpha, 1, 0, 5) == [1, 3, 5]
    assert find_recrosses(closes, alpha, -1, 0, 5) == [2, 4]  # 102→98 at idx2, 101→99 at idx4


def test_find_recrosses_requires_finite_alpha_and_strictly_after_start() -> None:
    closes = np.asarray([100.0, 102.0, 103.0, 104.0])
    alpha = np.asarray([np.nan, 100.0, 100.0, 100.0])
    # idx1: alpha[1]=100 但 alpha[0]=NaN → 不计；idx2 起 prev/current 均有限但 103>100 prev102>100 非穿越
    assert find_recrosses(closes, alpha, 1, 0, 3) == []
    # 段起点自身不计数：start=1 时 idx1 被排除
    alpha2 = np.asarray([100.0, 100.0, 100.0, 100.0])
    closes2 = np.asarray([100.0, 102.0, 103.0, 104.0])
    assert find_recrosses(closes2, alpha2, 1, 1, 3) == []


def test_exit_trade_flip_timecap_unresolved() -> None:
    closes = np.asarray([100.0, 101.0, 102.0, 99.0, 98.0])
    sign = np.asarray([1, 1, 1, -1, -1], dtype=np.int64)
    res = exit_trade(closes, sign, 1, 1, max_hold_bars=10, cost=0.0014)
    assert res is not None
    net, reason = res
    assert reason == "flip"
    assert math.isclose(net, 99.0 / 101.0 - 1.0 - 0.0014)

    sign2 = np.asarray([1, 1, 1, 1, 1], dtype=np.int64)
    res2 = exit_trade(closes, sign2, 1, 1, max_hold_bars=3, cost=0.0014)
    assert res2 is not None
    assert res2[1] == "time_cap"
    assert math.isclose(res2[0], 98.0 / 101.0 - 1.0 - 0.0014)

    # t+max_hold 超出数据且无反转换 → 无法解析
    assert exit_trade(closes, sign2, 1, 1, max_hold_bars=10, cost=0.0014) is None


def test_segment_records_identify_recrosses_and_trades() -> None:
    tre = np.asarray([1, 1, 1, 1, 1, -1, -1, -1], dtype=np.int64)
    closes = np.asarray([101.0, 99.0, 101.0, 99.0, 101.0, 99.0, 101.0, 99.0])
    alpha = np.full(8, 100.0)
    times = _T0 + np.arange(8, dtype=np.int64) * _STEP
    recs = segment_records(
        times, closes, alpha, tre, symbol="BTCUSDT", max_hold_bars=300, cost=0.0014
    )
    assert len(recs) == 2
    long_rec = recs[0]
    assert long_rec.direction == 1
    assert long_rec.recross_indices == (2, 4)
    assert long_rec.trade1 is not None and long_rec.trade2 is not None
    assert long_rec.trade1[1] == "flip"
    assert math.isclose(long_rec.trade1[0], 99.0 / 101.0 - 1.0 - 0.0014)
    assert long_rec.gap == 2
    # 空头段 t1=7 无后续 K → trade1 None
    short_rec = recs[1]
    assert short_rec.direction == -1
    assert short_rec.recross_indices == (7,)
    assert short_rec.trade1 is None


def _rec(
    symbol: str,
    t2: int,
    *,
    direction: int = 1,
    net1: float | None = 0.0,
    net2: float | None = 0.0,
    gap: int | None = 3,
) -> SegmentRec:
    return SegmentRec(
        symbol=symbol,
        direction=direction,
        start_idx=0,
        end_idx=10,
        recross_indices=(1, 2) if net2 is not None else (1,),
        trade1=None if net1 is None else (net1, "flip"),
        trade2=None if net2 is None else (net2, "flip"),
        gap=gap,
        t1_time=t2 - 300,
        t2_time=t2,
    )


def test_arm1_day_rows_paired_diff() -> None:
    recs = [
        _rec("BTCUSDT", _T0 + 300, net1=0.01, net2=0.03),  # diff +0.02
        _rec("BTCUSDT", _T0 + 600, net1=0.02, net2=0.00),  # diff -0.02
        _rec("BTCUSDT", _T0 + 86_400, net1=0.0, net2=0.01),  # diff +0.01
        _rec("BTCUSDT", _T0 + 900, net1=0.01, net2=None),  # trade2 缺失，跳过
    ]
    rows = arm1_day_rows(recs)
    assert len(rows) == 2
    assert math.isclose(rows[0].diff, 0.0, abs_tol=1e-12)
    assert rows[0].n_items == 2
    assert math.isclose(rows[1].diff, 0.01)


def test_arm2_day_rows_fast_minus_slow_same_day() -> None:
    day = _T0
    recs = [
        _rec("BTCUSDT", day + 300, net2=0.03, gap=2),  # fast
        _rec("BTCUSDT", day + 600, net2=0.01, gap=6),  # fast（边界 gap==6 算 fast）
        _rec("BTCUSDT", day + 900, net2=0.00, gap=20),  # slow
        _rec("BTCUSDT", day + 86_400 + 300, net2=0.05, gap=2),  # 次日只有 fast → 该日跳过
    ]
    rows = arm2_day_rows(recs, fast_interval_bars=6)
    assert len(rows) == 1
    assert math.isclose(rows[0].diff, (0.03 + 0.01) / 2 - 0.0)
    assert rows[0].n_items == 3


def test_analyze_contrast_stats() -> None:
    from chart_pattern_recognition.evaluation.notes_rebreak import DayDiff

    rows = [DayDiff(_T0 + i * 86_400, "BTCUSDT", 0.01, 2) for i in range(40)]
    summary = analyze_contrast(rows, split_ts=_T0 + 28 * 86_400, n_boot=200, seed=0)
    assert summary.n == 40
    assert math.isclose(summary.mean_diff, 0.01)
    assert summary.ci_low > 0 and summary.p_value < 0.05
    assert math.isclose(summary.train_mean, 0.01)
    assert math.isclose(summary.holdout_mean, 0.01)
