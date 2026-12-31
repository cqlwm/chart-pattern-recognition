"""HTF 回调衰竭 V2：两道入场闸的回归测试。

回归对象（`#17`，ETHUSDT.P 5m，2026-11-16 18:30 UTC 空 1813.59）：

1. 15m 在锚点之后已确认 HH+HL（上升结构），V1 仍保留 11-15 01:30 的 LL 空头锚点；
   V2 在 HL 确认时作废锚点。
2. 入场时到最近对侧折点 1801.12 只有 12.47 点，而止损 1866.21 有 52.62 点；
   V2 要求 reward ≥ min_reward_risk × risk，默认 1.0。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.labels import PivotLabel
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.strategy.builtins.htf_pullback import (
    HtfPullback,
    HtfPullbackV2,
    select_pullback_signals,
)
from chart_pattern_recognition.strategy.data import load_corpus
from chart_pattern_recognition.strategy.htf import (
    AnchorEventKind,
    apply_anchor_events,
    build_anchor_events,
)
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_CACHE = Path(".data/klines/usdm")


def _pivot(index: int, price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm,
    )


def _htf_times(length: int, step: int = 300) -> np.ndarray:
    return np.arange(length, dtype=np.int64) * step


def _flat_frame(length: int, *, high: float = 1000.0, low: float = 900.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": _htf_times(length),
            "open": np.full(length, 950.0),
            "high": np.full(length, high),
            "low": np.full(length, low),
            "close": np.full(length, 950.0),
            "volume": np.full(length, 10.0),
        }
    )


def _trade_17_htf_pivots() -> tuple[list[ZigzagPivot], list[PivotLabel]]:
    """15m 折点：LL 锚点之后依次 LH / HL / HH / HL。"""
    pivots = [
        _pivot(5, 1955.20, PivotKind.HIGH, 10),
        _pivot(20, 1710.01, PivotKind.LOW, 25),
        _pivot(35, 1834.03, PivotKind.HIGH, 40),
        _pivot(50, 1772.00, PivotKind.LOW, 55),
        _pivot(65, 1842.40, PivotKind.HIGH, 70),
        _pivot(80, 1786.05, PivotKind.LOW, 85),
    ]
    labels = [
        PivotLabel.NA,
        PivotLabel.LL,
        PivotLabel.LH,
        PivotLabel.HL,
        PivotLabel.HH,
        PivotLabel.HL,
    ]
    return pivots, labels


# ---------- 闸 1：HTF 结构翻转为 HH+HL 时作废空头锚点 ----------


def test_short_anchor_invalidated_when_htf_state_becomes_uptrend() -> None:
    pivots, labels = _trade_17_htf_pivots()
    times = _htf_times(100)

    events = build_anchor_events(
        pivots,
        labels,
        times,
        direction=-1,
        invalidate_on_structure_flip=True,
    )

    assert [(event.kind, event.anchor_id) for event in events] == [
        (AnchorEventKind.OPEN, 0),
        (AnchorEventKind.INVALIDATE, 0),
    ], f"事件序列应为 开仓→结构翻转失效，实际 {events}"
    assert events[0].available_time == 26 * 300, "LL 确认后下一根才可知"
    assert events[0].reference == pytest.approx(1955.20)
    assert events[1].available_time == 71 * 300, (
        "最近 LOW 已是 HL、再确认 HH 时 15m 即为 HH+HL，锚点当根作废"
    )


def test_short_anchor_invalidated_when_hl_completes_uptrend() -> None:
    pivots = [
        _pivot(5, 200.0, PivotKind.HIGH, 10),
        _pivot(20, 100.0, PivotKind.LOW, 25),
        _pivot(35, 150.0, PivotKind.HIGH, 40),
        _pivot(50, 120.0, PivotKind.LOW, 55),
    ]
    labels = [PivotLabel.NA, PivotLabel.LL, PivotLabel.HH, PivotLabel.HL]

    events = build_anchor_events(
        pivots,
        labels,
        _htf_times(80),
        direction=-1,
        invalidate_on_structure_flip=True,
    )

    assert [(event.kind, event.anchor_id) for event in events] == [
        (AnchorEventKind.OPEN, 0),
        (AnchorEventKind.INVALIDATE, 0),
    ], f"HH 时最近 LOW 仍为 LL，应在随后的 HL 确认时失效，实际 {events}"
    assert events[1].available_time == 56 * 300


def test_v1_without_flip_gate_keeps_short_anchor_alive() -> None:
    pivots, labels = _trade_17_htf_pivots()

    events = build_anchor_events(pivots, labels, _htf_times(100), direction=-1)

    assert [event.kind for event in events] == [AnchorEventKind.OPEN], (
        "默认（V1）不得因 15m 出现 HH+HL 而关闭锚点"
    )


def test_long_anchor_invalidated_when_htf_confirms_ll_then_lh() -> None:
    pivots = [
        _pivot(5, 100.0, PivotKind.LOW, 10),
        _pivot(20, 200.0, PivotKind.HIGH, 25),
        _pivot(35, 190.0, PivotKind.LOW, 40),
        _pivot(50, 195.0, PivotKind.HIGH, 55),
    ]
    labels = [PivotLabel.NA, PivotLabel.HH, PivotLabel.LL, PivotLabel.LH]

    events = build_anchor_events(
        pivots,
        labels,
        _htf_times(80),
        direction=1,
        invalidate_on_structure_flip=True,
    )

    assert [(event.kind, event.anchor_id) for event in events] == [
        (AnchorEventKind.OPEN, 0),
        (AnchorEventKind.INVALIDATE, 0),
    ], f"多头镜像应在 LL+LH 时失效，实际 {events}"
    assert events[1].available_time == 56 * 300


def test_anchor_flip_closes_window_on_the_confirmation_bar() -> None:
    pivots, labels = _trade_17_htf_pivots()
    events = build_anchor_events(
        pivots,
        labels,
        _htf_times(100),
        direction=-1,
        invalidate_on_structure_flip=True,
    )

    window = apply_anchor_events(_flat_frame(100), events, direction=-1)

    assert np.isfinite(window.extreme[70]), "失效确认根之前窗口仍有效"
    assert np.isnan(window.extreme[71]), "失效事件当根起窗口必须关闭"
    assert window.anchor_id[71] == -1


# ---------- 闸 2：到对侧折点的距离必须 ≥ min_reward_risk × 止损距离 ----------


def _trade_17_short_pivots() -> tuple[list[ZigzagPivot], list[PivotLabel]]:
    pivots = [
        _pivot(10, 1786.05, PivotKind.LOW, 20),
        _pivot(25, 1866.21, PivotKind.HIGH, 35),
        _pivot(40, 1801.12, PivotKind.LOW, 45),
        _pivot(50, 1836.95, PivotKind.HIGH, 55),
    ]
    labels = [PivotLabel.LL, PivotLabel.HH, PivotLabel.HL, PivotLabel.LH]
    return pivots, labels


def test_trade_17_short_is_rejected_by_reward_risk_gate() -> None:
    pivots, labels = _trade_17_short_pivots()
    length = 80
    close = np.full(length, 1813.59)
    short_extreme = np.full(length, 1866.21)

    v1 = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, np.nan),
        short_extreme=short_extreme,
        close=close,
        length=length,
    )
    v2 = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, np.nan),
        short_extreme=short_extreme,
        close=close,
        length=length,
        min_reward_risk=1.0,
    )

    assert bool(v1.entry_short[55]), "V1 原始规则应在 11-16 18:30 做空"
    assert not bool(v2.entry_short[55]), (
        "到对侧低点 1801.12 仅 12.47 点，止损 52.62 点，V2 必须拒绝"
    )
    assert np.isnan(v2.stop[55]), "被拒绝的入场不得留下止损价"


def test_short_entry_allowed_at_exact_reward_risk_boundary() -> None:
    pivots = [
        _pivot(10, 95.0, PivotKind.LOW, 10),
        _pivot(20, 115.0, PivotKind.HIGH, 20),
        _pivot(30, 100.0, PivotKind.LOW, 30),
        _pivot(40, 110.0, PivotKind.HIGH, 40),
    ]
    labels = [PivotLabel.LL, PivotLabel.HH, PivotLabel.HL, PivotLabel.LH]
    length = 60
    close = np.full(length, 105.0)
    short_extreme = np.full(length, 110.0)

    passed = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, np.nan),
        short_extreme=short_extreme,
        close=close,
        length=length,
        min_reward_risk=1.0,
    )
    blocked = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, np.nan),
        short_extreme=short_extreme,
        close=close,
        length=length,
        min_reward_risk=1.01,
    )

    assert bool(passed.entry_short[40]), "reward 5 = risk 5，刚好 1R 应放行"
    assert not bool(blocked.entry_short[40]), "阈值 1.01 时同一笔应被拒绝"


def test_long_entry_reward_risk_gate_mirrors_short() -> None:
    pivots = [
        _pivot(10, 120.0, PivotKind.HIGH, 20),
        _pivot(30, 100.0, PivotKind.LOW, 30),
        _pivot(40, 112.0, PivotKind.HIGH, 40),
        _pivot(50, 105.0, PivotKind.LOW, 50),
    ]
    labels = [PivotLabel.LH, PivotLabel.LL, PivotLabel.LH, PivotLabel.HL]
    length = 80
    close = np.full(length, 106.0)

    passed = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, 100.0),
        short_extreme=np.full(length, np.nan),
        close=close,
        length=length,
        min_reward_risk=1.0,
    )
    blocked = select_pullback_signals(
        pivots=pivots,
        labels=labels,
        long_extreme=np.full(length, 96.0),
        short_extreme=np.full(length, np.nan),
        close=close,
        length=length,
        min_reward_risk=1.0,
    )

    assert bool(passed.entry_long[50]), "到对侧高点 112 的 reward 6 = risk 6，应放行"
    assert not bool(blocked.entry_long[50]), "止损远至 96（risk 10）时应拒绝"


def test_empty_pivots_do_not_emit_events_or_signals() -> None:
    events = build_anchor_events(
        [],
        [],
        _htf_times(10),
        direction=-1,
        invalidate_on_structure_flip=True,
    )
    selection = select_pullback_signals(
        pivots=[],
        labels=[],
        long_extreme=np.full(10, np.nan),
        short_extreme=np.full(10, np.nan),
        close=np.full(10, 100.0),
        length=10,
        min_reward_risk=1.0,
    )

    assert events == ()
    assert not bool(selection.entry_long.any())
    assert not bool(selection.entry_short.any())


# ---------- 注册与装配 ----------


def test_v2_is_registered_with_gates_and_param() -> None:
    strategy = get_strategy("htf_pullback_v2")
    specs = {spec.name: spec for spec in strategy.params}

    assert isinstance(strategy, HtfPullbackV2)
    assert isinstance(strategy, HtfPullback)
    assert strategy.version == "2.0.0"
    assert strategy.family == "strategy-htf-pullback-v2"
    assert strategy.invalidate_on_htf_flip is True, "V2 必须开启结构翻转失效"
    v1 = get_strategy("htf_pullback")
    assert isinstance(v1, HtfPullback)
    assert v1.invalidate_on_htf_flip is False, "V1 行为保持不变"
    assert specs["min_reward_risk"].default == 1.0
    assert specs["min_reward_risk"].min == 0.0
    assert resolve_params(strategy, {})["min_reward_risk"] == pytest.approx(1.0)


@pytest.mark.skipif(
    not (_CACHE / "ETHUSDT_5m.parquet").exists(),
    reason="需要本地 ETHUSDT 5m/15m 语料",
)
def test_trade_17_regression_on_real_corpus() -> None:
    instrument = Instrument(symbol="ETHUSDT", market=Market.USDM)
    frame = load_corpus(
        instrument,
        "5m",
        start=datetime(2026, 10, 31, 4, 35, tzinfo=UTC),
        end=datetime(2026, 11, 17, 13, 10, tzinfo=UTC),
    )
    htf = load_corpus(
        instrument,
        "15m",
        start=datetime(2026, 10, 29, 2, 45, tzinfo=UTC),
        end=datetime(2026, 11, 17, 13, 0, tzinfo=UTC),
    )
    assert len(frame) == 5000, f"5m 窗口应为 5000 根，实际 {len(frame)}"
    assert len(htf) == 1866, f"15m 窗口应为 1866 根，实际 {len(htf)}"

    v1 = get_strategy("htf_pullback")
    v2 = get_strategy("htf_pullback_v2")
    v1_signals = v1.signals(frame, resolve_params(v1, {}), htf=htf)
    v2_signals = v2.signals(frame, resolve_params(v2, {}), htf=htf)
    gate1_only = v2.signals(
        frame,
        resolve_params(v2, {"min_reward_risk": 0.0}),
        htf=htf,
    )

    entry_time = int(datetime(2026, 11, 16, 18, 30, tzinfo=UTC).timestamp())
    index = int(np.flatnonzero(frame["time"].to_numpy(dtype=np.int64) == entry_time)[0])

    assert bool(v1_signals.entry_short[index]), "V1 回归基线应在 11-16 18:30 做空"
    assert v1_signals.barriers is not None
    assert v1_signals.barriers.stop[index] == pytest.approx(1866.21)
    assert not bool(gate1_only.entry_short[index]), "只开结构翻转闸也必须拒绝该笔"
    assert not bool(v2_signals.entry_short[index]), "两道闸同时开启必须拒绝该笔"

    assert set(np.flatnonzero(v2_signals.entry_long)) <= set(
        np.flatnonzero(v1_signals.entry_long)
    ), "V2 不得新增多头入场"
    assert set(np.flatnonzero(v2_signals.entry_short)) <= set(
        np.flatnonzero(v1_signals.entry_short)
    ), "V2 不得新增空头入场"
