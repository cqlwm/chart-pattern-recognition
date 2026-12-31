"""HTF 回调衰竭策略：锚点因果对齐、入场/出场选择与信号装配。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.strategy.builtins.htf_pullback import (
    PullbackSelection,
    build_signal_frame,
    median_target_prices,
    select_pullback_signals,
)
from chart_pattern_recognition.strategy.htf import (
    AnchorEvent,
    AnchorEventKind,
    apply_anchor_events,
    build_anchor_events,
    confirmed_labels,
)
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params


def _pivot(index: int, price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm,
    )


def _frame(low: list[float], step: int = 60) -> pd.DataFrame:
    low_arr = np.asarray(low, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(len(low_arr), dtype=np.int64) * step,
            "open": low_arr + 0.5,
            "high": low_arr + 1.0,
            "low": low_arr,
            "close": low_arr + 0.5,
            "volume": np.full(len(low_arr), 10.0),
        }
    )


def _htf_times(length: int, step: int = 300) -> NDArray[np.int64]:
    return np.arange(length, dtype=np.int64) * step


# ---------- 折点标签 ----------


def test_confirmed_labels_use_previous_same_kind_pivot() -> None:
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH, 10),
        _pivot(20, 100.0, PivotKind.LOW, 25),
        _pivot(30, 105.0, PivotKind.HIGH, 35),
        _pivot(40, 101.0, PivotKind.LOW, 45),
    ]
    atr = np.ones(60)

    labels = confirmed_labels(pivots, atr, epsilon_atr=0.1)

    assert labels == [
        PivotLabel.NA,
        PivotLabel.NA,
        PivotLabel.LH,
        PivotLabel.HL,
    ], f"标签序列应为 NA/NA/LH/HL，实际 {labels}"


def test_label_at_epsilon_boundary_is_equal() -> None:
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH, 10),
        _pivot(20, 110.1, PivotKind.HIGH, 25),
    ]
    atr = np.ones(40)

    labels = confirmed_labels(pivots, atr, epsilon_atr=0.1)

    assert labels[1] is PivotLabel.EQH, f"差 0.1 ATR 应判 EQH，实际 {labels[1]}"


def test_unconfirmed_pivot_has_no_label() -> None:
    pivots = [
        _pivot(5, 110.0, PivotKind.HIGH, 10),
        ZigzagPivot(
            index=20,
            datetime=None,
            price=100.0,
            kind=PivotKind.LOW,
            confirmed=False,
            confirm_index=None,
        ),
    ]

    labels = confirmed_labels(pivots, np.ones(40), epsilon_atr=0.1)

    assert labels[0] is PivotLabel.NA
    assert labels[1] is PivotLabel.NA, "未确认折点不可打标签"


# ---------- 5m 锚点事件 ----------


def _anchor_pivots() -> list[ZigzagPivot]:
    return [
        _pivot(5, 110.0, PivotKind.HIGH, 10),
        _pivot(20, 100.0, PivotKind.LOW, 25),
        _pivot(35, 120.0, PivotKind.HIGH, 40),
        _pivot(50, 105.0, PivotKind.LOW, 55),
        _pivot(65, 130.0, PivotKind.HIGH, 70),
        _pivot(80, 95.0, PivotKind.LOW, 85),
    ]


def test_long_anchor_opens_on_hh_and_uses_prior_low_as_reference() -> None:
    pivots = _anchor_pivots()
    labels = [
        PivotLabel.NA,
        PivotLabel.NA,
        PivotLabel.HH,
        PivotLabel.HL,
        PivotLabel.HH,
        PivotLabel.LL,
    ]

    events = build_anchor_events(
        pivots, labels, _htf_times(100), direction=1
    )

    assert [(e.kind, e.anchor_id) for e in events] == [
        (AnchorEventKind.OPEN, 0),
        (AnchorEventKind.OPEN, 1),
        (AnchorEventKind.INVALIDATE, 1),
    ], f"事件序列不符：{events}"
    assert events[0].reference == pytest.approx(100.0)
    assert events[0].start_time == 35 * 300, "窗口应从锚点极值根开始"
    assert events[0].available_time == 41 * 300, "confirm 根的下一根开盘才可知"
    assert events[1].reference == pytest.approx(105.0)
    assert events[2].available_time == 86 * 300


def test_short_anchor_mirrors_long() -> None:
    pivots = _anchor_pivots()
    labels = [
        PivotLabel.NA,
        PivotLabel.NA,
        PivotLabel.HH,
        PivotLabel.HL,
        PivotLabel.HH,
        PivotLabel.LL,
    ]

    events = build_anchor_events(
        pivots, labels, _htf_times(100), direction=-1
    )

    assert [(e.kind, e.anchor_id) for e in events] == [(AnchorEventKind.OPEN, 0)]
    assert events[0].start_time == 80 * 300
    assert events[0].reference == pytest.approx(130.0), "空头参考位是锚点前的 LH"


# ---------- 1m 回调窗口 ----------


def test_pullback_extreme_is_not_visible_before_anchor_confirmation() -> None:
    frame = _frame([80, 80, 95, 95, 95, 90, 90, 90, 90, 90])
    events = (
        AnchorEvent(
            kind=AnchorEventKind.OPEN,
            anchor_id=0,
            available_time=240,
            start_time=120,
            reference=80.0,
        ),
    )

    window = apply_anchor_events(frame, events, direction=1)

    assert np.isnan(window.extreme[2]), "锚点未确认前不可见，不能提前用 95"
    assert np.isnan(window.extreme[3])
    assert window.extreme[4] == pytest.approx(95.0)
    assert window.extreme[5] == pytest.approx(90.0), "极值应含锚点根之前的 1m 低点"
    assert window.extreme[0] is not None
    assert np.isnan(window.extreme[0]), "锚点窗口起点之前的 80 不得计入"
    assert window.anchor_id[4] == 0


def test_invalidation_closes_window_immediately() -> None:
    frame = _frame([80, 80, 95, 95, 95, 90, 90, 90, 90, 90])
    events = (
        AnchorEvent(AnchorEventKind.OPEN, 0, 240, 120, 80.0),
        AnchorEvent(AnchorEventKind.INVALIDATE, 0, 420, 300, 80.0),
    )

    window = apply_anchor_events(frame, events, direction=1)

    assert window.extreme[6] == pytest.approx(90.0)
    assert np.isnan(window.extreme[7]), "失效事件当根起窗口关闭"
    assert window.anchor_id[7] == -1


def test_short_window_tracks_highest_high() -> None:
    frame = _frame([100, 100, 100, 100, 100])
    frame["high"] = np.asarray([101, 101, 112, 108, 108], dtype=np.float64)
    events = (AnchorEvent(AnchorEventKind.OPEN, 0, 180, 60, 101.0),)

    window = apply_anchor_events(frame, events, direction=-1)

    assert np.isnan(window.extreme[2])
    assert window.extreme[3] == pytest.approx(112.0)
    assert window.extreme[4] == pytest.approx(112.0)


# ---------- 信号选择 ----------


def _selection(
    *,
    long_extreme: float | None,
    short_extreme: float | None,
    close: float = 106.0,
) -> tuple[PullbackSelection, list[ZigzagPivot], list[PivotLabel]]:
    pivots = [
        _pivot(10, 120.0, PivotKind.HIGH, 20),
        _pivot(30, 100.0, PivotKind.LOW, 30),
        _pivot(40, 112.0, PivotKind.HIGH, 40),
        _pivot(50, 105.0, PivotKind.LOW, 50),
    ]
    labels = [PivotLabel.LH, PivotLabel.LL, PivotLabel.LH, PivotLabel.HL]
    length = 80
    selection = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, np.nan if long_extreme is None else long_extreme),
        short_extreme=np.full(length, np.nan if short_extreme is None else short_extreme),
        close=np.full(length, close),
        length=length,
    )
    return selection, pivots, labels


def test_long_entry_requires_downtrend_then_hl() -> None:
    selection, _, _ = _selection(long_extreme=100.0, short_extreme=None)

    assert bool(selection.entry_long[50]), "DOWNTREND 后出现 HL 应触发做多"
    assert selection.stop[50] == pytest.approx(100.0), "止损应为回调最低点"
    assert not bool(selection.entry_short[50])


def test_long_entry_skipped_without_prior_downtrend() -> None:
    pivots = [
        _pivot(10, 120.0, PivotKind.HIGH, 20),
        _pivot(30, 100.0, PivotKind.LOW, 30),
        _pivot(40, 112.0, PivotKind.HIGH, 40),
        _pivot(50, 105.0, PivotKind.LOW, 50),
    ]
    labels = [PivotLabel.HH, PivotLabel.HL, PivotLabel.HH, PivotLabel.HL]

    selection = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(80, 100.0),
        short_extreme=np.full(80, np.nan),
        close=np.full(80, 106.0),
        length=80,
    )

    assert not bool(selection.entry_long.any()), "没有 1m 下降结构不得入场"


def test_long_entry_skipped_when_stop_not_below_close() -> None:
    selection, _, _ = _selection(long_extreme=107.0, short_extreme=None)

    assert not bool(selection.entry_long.any()), "止损不低于入场价时跳过该笔"


def test_short_entry_requires_uptrend_then_lh() -> None:
    pivots = [
        _pivot(10, 100.0, PivotKind.LOW, 10),
        _pivot(20, 110.0, PivotKind.HIGH, 20),
        _pivot(30, 105.0, PivotKind.LOW, 30),
        _pivot(40, 108.0, PivotKind.HIGH, 40),
    ]
    labels = [PivotLabel.LL, PivotLabel.HH, PivotLabel.HL, PivotLabel.LH]

    selection = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(80, np.nan),
        short_extreme=np.full(80, 115.0),
        close=np.full(80, 112.0),
        length=80,
    )

    assert bool(selection.entry_short[40]), "UPTREND 后出现 LH 应触发做空"
    assert selection.stop[40] == pytest.approx(115.0), "空头止损应为反弹最高点"


def test_long_exits_on_first_lh_or_ll() -> None:
    pivots = [
        _pivot(10, 120.0, PivotKind.HIGH, 20),
        _pivot(30, 100.0, PivotKind.LOW, 30),
        _pivot(40, 112.0, PivotKind.HIGH, 40),
        _pivot(50, 105.0, PivotKind.LOW, 50),
        _pivot(60, 118.0, PivotKind.HIGH, 60),
        _pivot(70, 95.0, PivotKind.LOW, 70),
    ]
    labels = [
        PivotLabel.LH,
        PivotLabel.LL,
        PivotLabel.LH,
        PivotLabel.HL,
        PivotLabel.LH,
        PivotLabel.LL,
    ]

    selection = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(80, 100.0),
        short_extreme=np.full(80, np.nan),
        close=np.full(80, 106.0),
        length=80,
    )

    assert bool(selection.exit_long[60]), "第一个 LH 应止盈"
    assert bool(selection.exit_long[70]), "跌破 HL 的 LL 应按止损处理"


def test_short_exits_on_first_hl_or_hh() -> None:
    pivots = [
        _pivot(10, 100.0, PivotKind.LOW, 10),
        _pivot(20, 110.0, PivotKind.HIGH, 20),
        _pivot(30, 105.0, PivotKind.LOW, 30),
        _pivot(40, 108.0, PivotKind.HIGH, 40),
        _pivot(50, 98.0, PivotKind.LOW, 50),
        _pivot(60, 112.0, PivotKind.HIGH, 60),
    ]
    labels = [
        PivotLabel.LL,
        PivotLabel.HH,
        PivotLabel.HL,
        PivotLabel.LH,
        PivotLabel.HL,
        PivotLabel.HH,
    ]

    selection = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(80, np.nan),
        short_extreme=np.full(80, 115.0),
        close=np.full(80, 112.0),
        length=80,
    )

    assert bool(selection.entry_short[40])
    assert bool(selection.exit_short[50]), "第一个 HL 应止盈"
    assert bool(selection.exit_short[60]), "创新高 HH 应按止损处理"


# ---------- 策略装配 ----------


def _oscillating_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    length = 900
    index = np.arange(length, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 7.0) + index * 0.02
    frame = pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 60,
            "open": close,
            "high": close + 0.4,
            "low": close - 0.4,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )
    bucket = frame["time"] // 300
    htf = (
        frame.assign(bucket=bucket)
        .groupby("bucket", as_index=False)
        .agg(
            time=("time", "first"),
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
    )
    return frame.reset_index(drop=True), htf.reset_index(drop=True)


def test_strategy_requires_htf_context() -> None:
    strategy = get_strategy("htf_pullback")
    frame, _ = _oscillating_frames()

    with pytest.raises(ValueError, match="5m"):
        strategy.signals(frame, resolve_params(strategy, {}), htf=None)


def test_strategy_signal_frame_matches_barriers() -> None:
    strategy = get_strategy("htf_pullback")
    frame, htf = _oscillating_frames()
    params = resolve_params(strategy, {})

    signals = strategy.signals(frame, params, htf=htf)

    assert signals.length == len(frame)
    assert signals.barriers is not None
    stop = signals.barriers.stop
    assert np.isnan(stop).sum() == (~(signals.entry_long | signals.entry_short)).sum(), (
        "止损只应在入场根有值"
    )
    assert signals.barriers.target is not None
    assert np.isnan(signals.barriers.target).all(), "本策略不设目标价"
    assert (signals.barriers.deadline == -1).all(), "本策略不设时间屏障"
    assert not bool((signals.entry_long & signals.entry_short).any()), "同根不得多空同时入场"

    close = frame["close"].to_numpy(dtype=np.float64)
    long_idx = np.flatnonzero(signals.entry_long)
    short_idx = np.flatnonzero(signals.entry_short)
    assert np.all(stop[long_idx] < close[long_idx])
    assert np.all(stop[short_idx] > close[short_idx])


# ---------- 动态中位止损止盈 ----------


def test_running_median_target_uses_only_past_stops() -> None:
    length = 10
    close = np.full(length, 100.0)
    stop = np.full(length, np.nan)
    entry_long = np.zeros(length, dtype=np.bool_)
    for index in (2, 4, 6):
        entry_long[index] = True
    stop[2] = 99.0  # 1%
    stop[4] = 98.0  # 2%
    stop[6] = 97.0  # 3%

    target = median_target_prices(
        entry_long=entry_long,
        entry_short=np.zeros(length, dtype=np.bool_),
        stop=stop,
        close=close,
        length=length,
        multiple=2.0,
    )

    assert target[2] == pytest.approx(102.0), "首笔无历史，用自身止损兜底"
    assert target[4] == pytest.approx(102.0), "第二笔用历史中位 1%"
    assert target[6] == pytest.approx(103.0), "第三笔用 median(1%, 2%) = 1.5%"
    assert np.isnan(target[[0, 1, 3, 5, 7]]).all(), "非入场根不设目标价"


def test_running_median_target_mirrors_for_shorts() -> None:
    length = 8
    close = np.full(length, 100.0)
    stop = np.full(length, np.nan)
    entry_short = np.zeros(length, dtype=np.bool_)
    entry_short[1] = True
    entry_short[3] = True
    stop[1] = 101.0  # 1%
    stop[3] = 103.0  # 3%

    target = median_target_prices(
        entry_long=np.zeros(length, dtype=np.bool_),
        entry_short=entry_short,
        stop=stop,
        close=close,
        length=length,
        multiple=2.0,
    )

    assert target[1] == pytest.approx(98.0)
    assert target[3] == pytest.approx(98.0), "空头目标在入场价下方 2×1%"


def test_signal_profit_exit_can_be_disabled() -> None:
    pivots = [
        _pivot(10, 120.0, PivotKind.HIGH, 20),
        _pivot(30, 100.0, PivotKind.LOW, 30),
        _pivot(40, 112.0, PivotKind.HIGH, 40),
        _pivot(50, 105.0, PivotKind.LOW, 50),
        _pivot(60, 118.0, PivotKind.HIGH, 60),
        _pivot(70, 95.0, PivotKind.LOW, 70),
    ]
    labels = [
        PivotLabel.LH,
        PivotLabel.LL,
        PivotLabel.LH,
        PivotLabel.HL,
        PivotLabel.LH,
        PivotLabel.LL,
    ]

    selection = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(80, 100.0),
        short_extreme=np.full(80, np.nan),
        close=np.full(80, 106.0),
        length=80,
        signal_profit_exit=False,
    )

    assert not bool(selection.exit_long[60]), "固定止盈模式下不应再有 LH 利润出场"
    assert bool(selection.exit_long[70]), "结构失效仍应按止损处理"


def test_build_signal_frame_wires_target_and_keeps_stop() -> None:
    length = 10
    close = np.full(length, 100.0)
    stop = np.full(length, np.nan)
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_long[2] = True
    entry_long[4] = True
    stop[2] = 99.0
    stop[4] = 98.0
    selection = PullbackSelection(
        entry_long=entry_long,
        entry_short=np.zeros(length, dtype=np.bool_),
        exit_long=np.zeros(length, dtype=np.bool_),
        exit_short=np.zeros(length, dtype=np.bool_),
        stop=stop,
    )

    signals = build_signal_frame(
        selection=selection, close=close, target_multiple=2.0
    )

    assert signals.barriers is not None
    assert signals.barriers.stop[2] == pytest.approx(99.0)
    assert signals.barriers.target[2] == pytest.approx(102.0)
    assert signals.barriers.target[4] == pytest.approx(102.0)
    assert np.isnan(signals.barriers.target[0])
    assert (signals.barriers.deadline == -1).all()



def test_strategy_exposes_custom_htf_param_and_intervals() -> None:
    strategy = get_strategy("htf_pullback")
    specs = {spec.name: spec for spec in strategy.params}

    assert {"1m", "5m", "15m", "1h"} <= set(strategy.intervals), (
        f"执行周期应覆盖 1m–1h，实际 {strategy.intervals}"
    )
    assert specs["htf_minutes"].kind == "int"
    assert specs["htf_minutes"].default == 0, "默认 0 表示自动选择上位周期"
    assert specs["htf_minutes"].min == 0
    assert specs["htf_minutes"].max == 1440
