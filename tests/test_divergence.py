"""背离事实层测试：四种背离、同几何对照、可知时刻、去重、as-of 与未来污染。

口径见 `.memory/30-preregistration-divergence.md`。本层只产出结构事实，不算收益。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.divergence import (
    DEFAULT_DIVERGENCE_SPEC,
    DivergenceKind,
    DivergenceRole,
    detect_divergences,
    spec_hash,
)
from chart_pattern_recognition.analysis.invariance import poison_future
from chart_pattern_recognition.analysis.price_zigzag import detect_price_zigzag
from chart_pattern_recognition.analysis.swings import Swing
from chart_pattern_recognition.core.atr import atr_series
from chart_pattern_recognition.core.oscillators import mfi_series
from chart_pattern_recognition.core.zigzag import PivotKind

_ATR = 1.0


def _swing(
    index: int,
    kind: PivotKind,
    price: float,
    *,
    confirm_index: int | None = None,
) -> Swing:
    return Swing(
        index=index,
        confirm_index=index + 5 if confirm_index is None else confirm_index,
        kind=kind,
        price=price,
        amplitude_atr=5.0,
    )


def _osc(n: int, mapping: dict[int, float], *, default: float = 50.0) -> np.ndarray:
    values = np.full(n, default, dtype=np.float64)
    for index, value in mapping.items():
        values[index] = value
    return values


def _atr(n: int, value: float = _ATR) -> np.ndarray:
    return np.full(n, value, dtype=np.float64)


def _detect(
    swings: tuple[Swing, ...],
    osc: np.ndarray,
    *,
    n: int = 60,
    atr: np.ndarray | None = None,
    as_of_index: int | None = None,
    kinds: tuple[DivergenceKind, ...] = (DivergenceKind.HIDDEN, DivergenceKind.REGULAR),
):
    return detect_divergences(
        swings,
        osc,
        _atr(n) if atr is None else atr,
        as_of_index=as_of_index,
        kinds=kinds,
    )


# ── 四种背离的方向与角色 ──────────────────────────────────────────────


def test_hidden_bearish_is_lower_high_with_higher_oscillator() -> None:
    """隐藏看空：高点 LH（更低）+ 振荡器更高 → 方向 -1。"""
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc)

    events = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    assert len(events) == 1, f"应恰有一个背离事件，实际 {len(events)}"
    event = events[0]
    assert event.kind is DivergenceKind.HIDDEN
    assert event.direction == -1, "隐藏看空方向应为 -1"
    assert event.first_index == 10 and event.second_index == 30


def test_hidden_bullish_is_higher_low_with_lower_oscillator() -> None:
    """隐藏看多：低点 HL（更高）+ 振荡器更低 → 方向 +1。"""
    swings = (_swing(10, PivotKind.LOW, 90.0), _swing(30, PivotKind.LOW, 100.0))
    osc = _osc(60, {10: 60.0, 30: 40.0})

    scan = _detect(swings, osc)

    events = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    assert len(events) == 1, f"应恰有一个背离事件，实际 {len(events)}"
    assert events[0].kind is DivergenceKind.HIDDEN
    assert events[0].direction == 1, "隐藏看多方向应为 +1"


def test_regular_bearish_is_higher_high_with_lower_oscillator() -> None:
    """常规看空：高点 HH（更高）+ 振荡器更低 → 方向 -1。"""
    swings = (_swing(10, PivotKind.HIGH, 90.0), _swing(30, PivotKind.HIGH, 100.0))
    osc = _osc(60, {10: 60.0, 30: 40.0})

    scan = _detect(swings, osc)

    events = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    assert len(events) == 1, f"应恰有一个背离事件，实际 {len(events)}"
    assert events[0].kind is DivergenceKind.REGULAR
    assert events[0].direction == -1, "常规看空方向应为 -1"


def test_regular_bullish_is_lower_low_with_higher_oscillator() -> None:
    """常规看多：低点 LL（更低）+ 振荡器更高 → 方向 +1。"""
    swings = (_swing(10, PivotKind.LOW, 100.0), _swing(30, PivotKind.LOW, 90.0))
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc)

    events = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    assert len(events) == 1, f"应恰有一个背离事件，实际 {len(events)}"
    assert events[0].kind is DivergenceKind.REGULAR
    assert events[0].direction == 1, "常规看多方向应为 +1"


# ── 对照组：同几何、振荡器同步 ────────────────────────────────────────


def test_control_is_same_geometry_with_synchronized_oscillator() -> None:
    """高点 LH + 振荡器更低 = 隐藏看空的同几何对照，方向同为 -1。"""
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 60.0, 30: 40.0})

    scan = _detect(swings, osc)

    assert not [e for e in scan.events if e.role is DivergenceRole.PRIMARY], (
        "振荡器与价格同步时不应有背离本体"
    )
    controls = [e for e in scan.events if e.role is DivergenceRole.CONTROL]
    assert len(controls) == 1, f"应恰有一个对照事件，实际 {len(controls)}"
    assert controls[0].direction == -1, "对照方向必须与同几何本体一致"
    assert controls[0].kind is DivergenceKind.HIDDEN, (
        "对照必须标注它所对照的背离类型，否则无法按 spec 分组"
    )


def test_control_for_regular_bearish_is_higher_high_with_higher_oscillator() -> None:
    swings = (_swing(10, PivotKind.HIGH, 90.0), _swing(30, PivotKind.HIGH, 100.0))
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc)

    controls = [e for e in scan.events if e.role is DivergenceRole.CONTROL]
    assert len(controls) == 1, f"应恰有一个对照事件，实际 {len(controls)}"
    assert controls[0].kind is DivergenceKind.REGULAR
    assert controls[0].direction == -1


def test_control_and_primary_do_not_consume_each_other_pivots() -> None:
    """本体与对照各自独立去重：同一段里两者都应保留。"""
    swings = (
        _swing(10, PivotKind.HIGH, 100.0),
        _swing(30, PivotKind.HIGH, 90.0),  # 与 10 构成隐藏看空本体
        _swing(50, PivotKind.HIGH, 80.0),  # 与 30 构成对照
    )
    osc = _osc(60, {10: 40.0, 30: 60.0, 50: 30.0})

    scan = _detect(swings, osc)

    primary = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    control = [e for e in scan.events if e.role is DivergenceRole.CONTROL]
    assert len(primary) == 1, f"本体应有 1 个，实际 {len(primary)}"
    assert len(control) == 1, f"对照应有 1 个，实际 {len(control)}"
    assert primary[0].second_index == 30
    assert control[0].second_index == 50


# ── 可知时刻 ──────────────────────────────────────────────────────────


def test_confirm_index_is_second_pivot_confirm_not_extreme() -> None:
    """事件可知时点必须是 P2 的 confirm_index，不能是极值 index。"""
    swings = (
        _swing(10, PivotKind.HIGH, 100.0, confirm_index=15),
        _swing(30, PivotKind.HIGH, 90.0, confirm_index=44),
    )
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc)

    event = next(e for e in scan.events if e.role is DivergenceRole.PRIMARY)
    assert event.confirm_index == 44, (
        f"可知时点应为 P2 的 confirm_index=44，实际 {event.confirm_index}"
    )
    assert event.second_index == 30, "极值位置应保留为 second_index"


def test_as_of_hides_event_whose_second_pivot_not_yet_confirmed() -> None:
    swings = (
        _swing(10, PivotKind.HIGH, 100.0, confirm_index=15),
        _swing(30, PivotKind.HIGH, 90.0, confirm_index=44),
    )
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc, as_of_index=43)

    assert not scan.events, "P2 确认于 44，as_of=43 时事件不可见"
    assert scan.exclusions.unconfirmed == 1, (
        f"未确认的候选必须计入排除计数，实际 {scan.exclusions.unconfirmed}"
    )


def test_as_of_exactly_at_confirm_index_includes_event() -> None:
    """边界：as_of 恰好等于 confirm_index 时事件可见。"""
    swings = (
        _swing(10, PivotKind.HIGH, 100.0, confirm_index=15),
        _swing(30, PivotKind.HIGH, 90.0, confirm_index=44),
    )
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc, as_of_index=44)

    assert len(scan.events) == 1, "as_of == confirm_index 时事件必须可见"


# ── 去重 ──────────────────────────────────────────────────────────────


def test_overlapping_pairs_keep_only_first_non_overlapping() -> None:
    """连续三高点：P1-P2 与 P2-P3 共享 P2，只保留首个。"""
    swings = (
        _swing(10, PivotKind.HIGH, 100.0),
        _swing(30, PivotKind.HIGH, 90.0),
        _swing(50, PivotKind.HIGH, 80.0),
    )
    osc = _osc(60, {10: 40.0, 30: 60.0, 50: 80.0})

    scan = _detect(swings, osc)

    primary = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    assert len(primary) == 1, f"共享折点的事件只保留首个，实际 {len(primary)}"
    assert primary[0].second_index == 30, "应保留第一对（10, 30）"
    assert scan.exclusions.overlapping == 1, (
        f"被跳过的重叠事件必须计数，实际 {scan.exclusions.overlapping}"
    )


def test_alternating_kinds_are_compared_within_same_kind_only() -> None:
    """高低交替时，高点只与前一个高点比，不与低点比。"""
    swings = (
        _swing(10, PivotKind.HIGH, 100.0),
        _swing(20, PivotKind.LOW, 80.0),
        _swing(30, PivotKind.HIGH, 90.0),
    )
    osc = _osc(60, {10: 40.0, 20: 99.0, 30: 60.0})

    scan = _detect(swings, osc)

    primary = [e for e in scan.events if e.role is DivergenceRole.PRIMARY]
    assert len(primary) == 1, f"应只有高点对（10, 30）一个事件，实际 {len(primary)}"
    assert primary[0].first_index == 10 and primary[0].second_index == 30


# ── 排除计数 ──────────────────────────────────────────────────────────


def test_equal_oscillator_is_excluded_not_treated_as_divergence() -> None:
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 50.0, 30: 50.0})

    scan = _detect(swings, osc)

    assert not scan.events, "振荡器相等既不是背离也不是对照"
    assert scan.exclusions.eq_osc == 1, (
        f"振荡器相等必须计入 eq_osc，实际 {scan.exclusions.eq_osc}"
    )


def test_equal_price_within_epsilon_is_excluded() -> None:
    """价格差在 epsilon_atr 内视为 EQH，不成事件。"""
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 100.05))
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc, atr=_atr(60, 1.0))

    assert not scan.events, "价格走平（差 0.05 ATR < epsilon 0.1）不应成事件"
    assert scan.exclusions.eq_price == 1, (
        f"价格走平必须计入 eq_price，实际 {scan.exclusions.eq_price}"
    )


def test_nan_oscillator_is_excluded_and_counted() -> None:
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 40.0, 30: np.nan})

    scan = _detect(swings, osc)

    assert not scan.events, "振荡器为 NaN 时不得产出事件"
    assert scan.exclusions.osc_nan == 1, (
        f"NaN 振荡器必须计数，实际 {scan.exclusions.osc_nan}"
    )


def test_invalid_atr_is_excluded_and_counted() -> None:
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 40.0, 30: 60.0})
    atr = _atr(60)
    atr[35] = np.nan

    scan = _detect(swings, osc, atr=atr)

    assert not scan.events, "ATR 无效时不得产出事件"
    assert scan.exclusions.atr_invalid == 1, (
        f"ATR 无效必须计数，实际 {scan.exclusions.atr_invalid}"
    )


def test_non_finite_price_is_excluded_and_counted() -> None:
    swings = (_swing(10, PivotKind.HIGH, np.nan), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc)

    assert not scan.events, "价格为 NaN 时不得产出事件"
    assert scan.exclusions.price_invalid == 1, (
        f"价格无效必须计数，实际 {scan.exclusions.price_invalid}"
    )


def test_candidates_count_includes_every_same_kind_adjacent_pair() -> None:
    """分母必须包含全部同类相邻对，被排除的也要算。"""
    swings = (
        _swing(10, PivotKind.HIGH, 100.0),
        _swing(30, PivotKind.HIGH, 90.0),
        _swing(50, PivotKind.HIGH, 90.05),  # 与 30 走平 → eq_price
    )
    osc = _osc(60, {10: 40.0, 30: 60.0, 50: 80.0})

    scan = _detect(swings, osc)

    assert scan.exclusions.candidates == 2, (
        f"3 个高点应构成 2 个相邻对，实际 {scan.exclusions.candidates}"
    )


# ── kinds 过滤 ────────────────────────────────────────────────────────


def test_kinds_filter_selects_only_requested_spec() -> None:
    """隐藏背离的对照组在只请求 REGULAR 时不得出现，避免跨 spec 污染。"""
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(30, PivotKind.HIGH, 90.0))
    osc = _osc(60, {10: 60.0, 30: 40.0})

    scan = _detect(swings, osc, kinds=(DivergenceKind.REGULAR,))

    assert not scan.events, "该几何是 HIDDEN 的对照，请求 REGULAR 时不应产出"


# ── 边界与异常 ────────────────────────────────────────────────────────


def test_empty_swings_returns_empty_scan() -> None:
    scan = _detect((), _osc(60, {}))

    assert not scan.events
    assert scan.exclusions.candidates == 0


def test_single_pivot_yields_no_pair() -> None:
    scan = _detect((_swing(10, PivotKind.HIGH, 100.0),), _osc(60, {10: 40.0}))

    assert not scan.events, "单个折点无法构成同类对"
    assert scan.exclusions.candidates == 0


def test_raises_when_oscillator_length_mismatches_atr() -> None:
    with pytest.raises(ValueError, match="长度必须一致"):
        detect_divergences(
            (_swing(10, PivotKind.HIGH, 100.0),),
            _osc(60, {}),
            _atr(50),
        )


def test_raises_when_pivot_index_out_of_range() -> None:
    swings = (_swing(10, PivotKind.HIGH, 100.0), _swing(90, PivotKind.HIGH, 90.0))

    with pytest.raises(ValueError, match="越界"):
        detect_divergences(swings, _osc(60, {}), _atr(60))


def test_events_are_sorted_by_confirm_index() -> None:
    swings = (
        _swing(10, PivotKind.LOW, 100.0, confirm_index=15),
        _swing(30, PivotKind.LOW, 90.0, confirm_index=35),
        _swing(10, PivotKind.HIGH, 90.0, confirm_index=20),
        _swing(30, PivotKind.HIGH, 100.0, confirm_index=40),
    )
    osc = _osc(60, {10: 40.0, 30: 60.0})

    scan = _detect(swings, osc)

    confirms = [e.confirm_index for e in scan.events]
    assert confirms == sorted(confirms), f"事件必须按可知时点升序，实际 {confirms}"


# ── spec 与指纹 ───────────────────────────────────────────────────────


def test_spec_hash_is_stable_for_default_spec() -> None:
    assert spec_hash(DEFAULT_DIVERGENCE_SPEC) == spec_hash(DEFAULT_DIVERGENCE_SPEC)


def test_spec_hash_changes_when_any_parameter_changes() -> None:
    from dataclasses import replace

    base = spec_hash(DEFAULT_DIVERGENCE_SPEC)

    changed = {
        "mfi_period": replace(DEFAULT_DIVERGENCE_SPEC, mfi_period=21),
        "epsilon_atr": replace(DEFAULT_DIVERGENCE_SPEC, epsilon_atr=0.2),
        "stop_atr": replace(DEFAULT_DIVERGENCE_SPEC, stop_atr=2.0),
        "target_atr": replace(DEFAULT_DIVERGENCE_SPEC, target_atr=3.0),
        "max_hold_bars": replace(DEFAULT_DIVERGENCE_SPEC, max_hold_bars=100),
        "zigzag_k": replace(DEFAULT_DIVERGENCE_SPEC, zigzag_k=2.0),
    }

    for name, spec in changed.items():
        assert spec_hash(spec) != base, f"改动 {name} 必须改变指纹"


def test_spec_rejects_non_positive_barrier_parameters() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="必须为正"):
        replace(DEFAULT_DIVERGENCE_SPEC, stop_atr=0.0)


# ── 未来污染（as-of 不变性）───────────────────────────────────────────


def _real_frame(n: int = 400, seed: int = 5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.8, n))
    close = np.abs(close) + 1.0
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(100.0, 1000.0, n),
        }
    )


def _scan_frame(frame: pd.DataFrame, as_of_index: int):
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=8)
    osc = mfi_series(high, low, close, frame["volume"], period=14)
    swings = detect_price_zigzag(high, low, close, atr)
    return detect_divergences(swings, osc, atr, as_of_index=as_of_index)


def test_future_poisoning_does_not_change_visible_events() -> None:
    """全历史输入 + 污染未来：as_of 可见事件必须完全不变。

    只断言 `events`：`candidates` / `unconfirmed` 描述的是**输入全集**（污染未来会
    改变未来折点对的数量，这是事实而非泄漏），不构成 as-of 可见量。
    """
    frame = _real_frame()
    as_of = 250

    before = _scan_frame(frame, as_of)
    after = _scan_frame(poison_future(frame, as_of), as_of)

    assert before.events == after.events, (
        "污染未来后 as-of 可见事件发生变化 → 存在未来函数"
    )
    assert before.events, "样本必须非空，否则该测试无法证明不变性"


def test_poisoning_changes_events_when_as_of_advances() -> None:
    """反向验证：as_of 推到未来之后，事件集应当不同（证明污染确实生效）。"""
    frame = _real_frame()
    as_of = 250

    before = _scan_frame(frame, as_of)
    after = _scan_frame(poison_future(frame, as_of), 399)

    assert before.events != after.events, (
        "污染后把 as_of 推到末尾，事件集不应与原 as_of 相同"
    )
