"""L4.5b 关键位表测试：支撑/阻力、收盘突破翻转、as-of 与跨周期平铺。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.key_levels import (
    KeyLevelFact,
    KeyLevelFrame,
    KeyLevelKind,
    KeyLevelSource,
    aggregate_key_levels,
    build_key_level_facts,
)
from chart_pattern_recognition.analysis.snapshot import SnapshotInputs
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot


def _frame(
    closes: list[float] | np.ndarray,
    *,
    highs: list[float] | np.ndarray | None = None,
    lows: list[float] | np.ndarray | None = None,
) -> pd.DataFrame:
    close = np.asarray(closes, dtype=np.float64)
    n = close.size
    high = close + 1.0 if highs is None else np.asarray(highs, dtype=np.float64)
    low = close - 1.0 if lows is None else np.asarray(lows, dtype=np.float64)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 10.0),
        }
    )


def _inputs(
    frame: pd.DataFrame,
    *,
    pivots: tuple[ZigzagPivot, ...] = (),
    atr: np.ndarray | None = None,
    ema: np.ndarray | None = None,
    alpha: np.ndarray | None = None,
) -> SnapshotInputs:
    n = len(frame)
    return SnapshotInputs(
        bars=frame,
        pivots=pivots,
        atr=np.full(n, 2.0) if atr is None else np.asarray(atr, dtype=np.float64),
        ema=np.full(n, np.nan) if ema is None else np.asarray(ema, dtype=np.float64),
        alpha_value=(
            np.full(n, np.nan) if alpha is None else np.asarray(alpha, dtype=np.float64)
        ),
        patterns=(),
        times=frame["time"].to_numpy(dtype=np.int64),
    )


def _pivots() -> tuple[ZigzagPivot, ...]:
    return (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, True, 3),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 5),
        ZigzagPivot(5, None, 95.0, PivotKind.LOW, True, 7),
        ZigzagPivot(7, None, 115.0, PivotKind.HIGH, True, 8),
    )


def _fact(
    price: float,
    kind: KeyLevelKind,
    source: KeyLevelSource = KeyLevelSource.PIVOT,
    *,
    formed_time: int | None = None,
    break_time: int | None = None,
) -> KeyLevelFact:
    return KeyLevelFact(
        price=price,
        kind=kind,
        source=source,
        formed_time=formed_time,
        break_time=break_time,
    )


# ---------------------------------------------------------------------------
# 正常路径 / 突破翻转
# ---------------------------------------------------------------------------


def test_pivot_roles_follow_timeframe_close_side() -> None:
    frame = _frame([100.0] * 12)
    inputs = _inputs(
        frame,
        pivots=_pivots(),
        ema=np.full(12, 98.0),
        alpha=np.full(12, 99.0),
    )

    facts = build_key_level_facts(inputs, as_of_index=9)
    by_key = {(fact.price, fact.source): fact for fact in facts}

    assert len(facts) == 6, "4 个折点 + AlphaValue + EMA200"
    assert by_key[(90.0, KeyLevelSource.PIVOT)].kind is KeyLevelKind.SUPPORT
    assert by_key[(95.0, KeyLevelSource.PIVOT)].kind is KeyLevelKind.SUPPORT
    assert by_key[(110.0, KeyLevelSource.PIVOT)].kind is KeyLevelKind.RESISTANCE
    assert by_key[(115.0, KeyLevelSource.PIVOT)].kind is KeyLevelKind.RESISTANCE
    assert by_key[(90.0, KeyLevelSource.PIVOT)].formed_time == 3600
    assert by_key[(115.0, KeyLevelSource.PIVOT)].formed_time == 7 * 3600
    assert all(fact.break_time is None for fact in facts)

    alpha_fact = by_key[(99.0, KeyLevelSource.ALPHA)]
    assert alpha_fact.kind is KeyLevelKind.SUPPORT
    assert alpha_fact.formed_time == 9 * 3600
    ema_fact = by_key[(98.0, KeyLevelSource.EMA)]
    assert ema_fact.kind is KeyLevelKind.SUPPORT
    assert ema_fact.formed_time == 9 * 3600


def test_broken_high_becomes_potential_support_with_first_close_break_time() -> None:
    frame = _frame([100, 101, 102, 103, 100, 106, 107, 107, 108, 108, 108, 108])
    pivot = ZigzagPivot(2, None, 105.0, PivotKind.HIGH, True, 4)
    facts = build_key_level_facts(
        _inputs(frame, pivots=(pivot,)),
        as_of_index=9,
    )

    assert len(facts) == 1
    fact = facts[0]
    assert fact.kind is KeyLevelKind.POTENTIAL_SUPPORT
    assert fact.price == pytest.approx(105.0)
    assert fact.formed_time == 2 * 3600
    assert fact.break_time == 5 * 3600, "确认后首次收盘越过 105 的是第 5 根"
    assert fact.source is KeyLevelSource.PIVOT


def test_broken_low_becomes_potential_resistance_with_first_close_break_time() -> None:
    frame = _frame([100, 99, 98, 99, 99, 94, 93, 93, 92, 92, 92, 92])
    pivot = ZigzagPivot(2, None, 95.0, PivotKind.LOW, True, 4)
    facts = build_key_level_facts(
        _inputs(frame, pivots=(pivot,)),
        as_of_index=9,
    )

    assert len(facts) == 1
    fact = facts[0]
    assert fact.kind is KeyLevelKind.POTENTIAL_RESISTANCE
    assert fact.price == pytest.approx(95.0)
    assert fact.break_time == 5 * 3600, "确认后首次收盘跌破 95 的是第 5 根"


def test_wick_only_does_not_flip_pivot_level() -> None:
    highs = np.full(12, 101.0)
    highs[5] = 120.0
    frame = _frame([100.0] * 12, highs=highs)
    pivot = ZigzagPivot(2, None, 105.0, PivotKind.HIGH, True, 4)
    facts = build_key_level_facts(
        _inputs(frame, pivots=(pivot,)),
        as_of_index=9,
    )

    assert len(facts) == 1
    assert facts[0].kind is KeyLevelKind.RESISTANCE
    assert facts[0].break_time is None


def test_break_on_confirm_bar_is_counted_from_confirm_time() -> None:
    frame = _frame([100, 101, 102, 103, 106, 107, 108, 108, 108, 108, 108, 108])
    pivot = ZigzagPivot(2, None, 105.0, PivotKind.HIGH, True, 4)
    facts = build_key_level_facts(
        _inputs(frame, pivots=(pivot,)),
        as_of_index=4,
    )

    assert len(facts) == 1
    assert facts[0].kind is KeyLevelKind.POTENTIAL_SUPPORT
    assert facts[0].break_time == 4 * 3600


def test_reclaimed_high_is_invalidated_and_not_revived() -> None:
    # 前高 105 在确认后于第 5 根收盘站上（突破），第 6 根收盘又跌回下方（跌破收回），
    # 之后虽然第 7 根起重新站上 105，该折点已失效，不得再次成为潜在支撑。
    frame = _frame([100, 101, 102, 103, 100, 106, 104, 107, 108, 108, 108, 108])
    pivot = ZigzagPivot(2, None, 105.0, PivotKind.HIGH, True, 4)
    facts = build_key_level_facts(
        _inputs(frame, pivots=(pivot,)),
        as_of_index=9,
    )

    assert facts == (), "翻转后收回原侧的折点永久失效，不复活"


def test_reclaimed_low_is_invalidated_and_not_revived() -> None:
    # 前低 95 在确认后于第 5 根收盘跌破（翻转），第 6 根收盘又涨回上方（收回），
    # 之后第 7 根起再次跌破 95，仍不得再次成为潜在阻力。
    frame = _frame([100, 99, 98, 99, 99, 94, 96, 93, 92, 92, 92, 92])
    pivot = ZigzagPivot(2, None, 95.0, PivotKind.LOW, True, 4)
    facts = build_key_level_facts(
        _inputs(frame, pivots=(pivot,)),
        as_of_index=9,
    )

    assert facts == (), "前低翻转后收回原侧同样永久失效"


def test_visible_pivots_require_confirm_index_at_or_before_as_of() -> None:
    frame = _frame([100.0] * 12)
    pivots = (
        ZigzagPivot(1, None, 90.0, PivotKind.LOW, False, None),
        ZigzagPivot(2, None, 105.0, PivotKind.HIGH, True, 10),
        ZigzagPivot(3, None, 110.0, PivotKind.HIGH, True, 4),
        ZigzagPivot(5, None, 120.0, PivotKind.HIGH, True, 9),
    )
    facts = build_key_level_facts(
        _inputs(frame, pivots=pivots),
        as_of_index=9,
    )

    assert sorted(fact.price for fact in facts) == [110.0, 120.0]
    assert all(fact.kind is KeyLevelKind.RESISTANCE for fact in facts)


def test_alpha_and_ema_roles_and_missing_values() -> None:
    frame = _frame([100.0] * 8)
    alpha = np.full(8, np.nan)
    alpha[5] = 101.0
    ema = np.full(8, np.nan)
    ema[5] = 99.0
    facts = build_key_level_facts(
        _inputs(frame, alpha=alpha, ema=ema),
        as_of_index=5,
    )

    assert len(facts) == 2
    by_source = {fact.source: fact for fact in facts}
    assert by_source[KeyLevelSource.ALPHA].kind is KeyLevelKind.RESISTANCE
    assert by_source[KeyLevelSource.EMA].kind is KeyLevelKind.SUPPORT
    assert by_source[KeyLevelSource.ALPHA].formed_time == 5 * 3600
    assert by_source[KeyLevelSource.ALPHA].break_time is None

    empty = build_key_level_facts(
        _inputs(_frame([100.0] * 8), alpha=np.full(8, np.nan), ema=np.full(8, np.nan)),
        as_of_index=5,
    )
    assert empty == ()


def test_build_key_level_facts_rejects_bad_inputs() -> None:
    frame = _frame([100.0] * 8)
    inputs = _inputs(frame)
    with pytest.raises(ValueError):
        build_key_level_facts(inputs, as_of_index=-1)
    with pytest.raises(ValueError):
        build_key_level_facts(inputs, as_of_index=8)

    bad = SnapshotInputs(
        bars=frame,
        pivots=(),
        atr=np.zeros(2, dtype=np.float64),
        ema=np.full(8, np.nan),
        alpha_value=np.full(8, np.nan),
        patterns=(),
        times=frame["time"].to_numpy(dtype=np.int64),
    )
    with pytest.raises(ValueError):
        build_key_level_facts(bad, as_of_index=5)


# ---------------------------------------------------------------------------
# 跨周期平铺
# ---------------------------------------------------------------------------


def test_aggregate_uses_5m_reference_sorts_and_computes_distances() -> None:
    frames = (
        KeyLevelFrame(
            interval="1h",
            last_price=110.0,
            atr=10.0,
            facts=(
                _fact(90.0, KeyLevelKind.SUPPORT, formed_time=100),
                _fact(
                    101.0,
                    KeyLevelKind.POTENTIAL_SUPPORT,
                    formed_time=200,
                    break_time=250,
                ),
            ),
        ),
        KeyLevelFrame(
            interval="5m",
            last_price=100.0,
            atr=2.0,
            facts=(
                _fact(101.0, KeyLevelKind.RESISTANCE, KeyLevelSource.ALPHA, formed_time=300),
                _fact(98.0, KeyLevelKind.SUPPORT, KeyLevelSource.EMA, formed_time=300),
            ),
        ),
        KeyLevelFrame(
            interval="4h",
            last_price=150.0,
            atr=5.0,
            facts=(
                _fact(103.0, KeyLevelKind.RESISTANCE, formed_time=400),
                _fact(99.0, KeyLevelKind.SUPPORT, formed_time=400),
            ),
        ),
    )

    table = aggregate_key_levels(frames)
    assert table.reference_price == pytest.approx(100.0)
    assert [row.price for row in table.rows] == [99.0, 101.0, 101.0, 98.0, 103.0, 90.0]
    assert [row.interval for row in table.rows] == ["4h", "1h", "5m", "5m", "4h", "1h"]

    first = table.rows[0]
    assert first.distance_pct == pytest.approx(-0.01)
    assert first.distance_atr == pytest.approx(-0.2)

    potential = table.rows[1]
    assert potential.kind is KeyLevelKind.POTENTIAL_SUPPORT
    assert potential.distance_pct == pytest.approx(0.01)
    assert potential.distance_atr == pytest.approx(0.1)
    assert potential.formed_time == 200
    assert potential.break_time == 250

    assert table.rows[3].distance_atr == pytest.approx(-1.0)
    assert table.rows[4].distance_pct == pytest.approx(0.03)


def test_aggregate_without_5m_reference_keeps_rows_with_none_distances() -> None:
    frames = (
        KeyLevelFrame(
            interval="1h",
            last_price=110.0,
            atr=10.0,
            facts=(_fact(101.0, KeyLevelKind.RESISTANCE),),
        ),
        KeyLevelFrame(
            interval="4h",
            last_price=150.0,
            atr=5.0,
            facts=(_fact(99.0, KeyLevelKind.SUPPORT),),
        ),
    )

    table = aggregate_key_levels(frames)
    assert table.reference_price is None
    assert [row.price for row in table.rows] == [99.0, 101.0]
    assert all(row.distance_pct is None for row in table.rows)
    assert all(row.distance_atr is None for row in table.rows)


def test_aggregate_handles_missing_atr_and_empty_frames() -> None:
    frames = (
        KeyLevelFrame(
            interval="5m",
            last_price=100.0,
            atr=None,
            facts=(_fact(101.0, KeyLevelKind.RESISTANCE),),
        ),
    )
    table = aggregate_key_levels(frames)
    assert table.reference_price == pytest.approx(100.0)
    assert table.rows[0].distance_pct == pytest.approx(0.01)
    assert table.rows[0].distance_atr is None

    empty = aggregate_key_levels(())
    assert empty.reference_price is None
    assert empty.rows == ()


def test_aggregate_is_idempotent() -> None:
    frames = (
        KeyLevelFrame(
            interval="5m",
            last_price=100.0,
            atr=2.0,
            facts=(
                _fact(98.0, KeyLevelKind.SUPPORT),
                _fact(101.0, KeyLevelKind.RESISTANCE),
            ),
        ),
    )
    first = aggregate_key_levels(frames)
    second = aggregate_key_levels(frames)
    assert first == second
