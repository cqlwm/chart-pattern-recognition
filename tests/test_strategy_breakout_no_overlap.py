"""`alpha_breakout_no_overlap` 的几何、信号与集成测试。

冻结规则见 `.memory/20-preregistration-alpha-breakout-no-overlap.md`：
在 AlphaTrend 折点确认根，取最近三条折点腿；三腿没有共同价格区域才入场；
反向突破平仓；单仓、无止损。

测试优先使用手工折点，避免把指标噪声混进几何判定。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_breakout_no_overlap import (
    AlphaBreakoutNoOverlap,
    has_no_common_overlap,
    plan_signals,
)
from chart_pattern_recognition.strategy.builtins.alpha_flip import AlphaBreakoutFlip
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    PositionPolicy,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy
from chart_pattern_recognition.zigzag import PivotKind, ZigzagPivot, zigzag_indicator

_LENGTH = 80


def _pivot(price: float, kind: PivotKind, confirm: int) -> ZigzagPivot:
    """构造一个已确认折点；极值根固定在确认根前一根。"""
    return ZigzagPivot(
        index=confirm - 1,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=True,
        confirm_index=confirm,
    )


def _example_pivots(last_low: float = 1738.23) -> list[ZigzagPivot]:
    """用户示例的三段：LH → HL → HH → HL。"""
    return [
        _pivot(1729.30, PivotKind.HIGH, 10),
        _pivot(1719.25, PivotKind.LOW, 20),
        _pivot(1750.23, PivotKind.HIGH, 30),
        _pivot(last_low, PivotKind.LOW, 40),
    ]


def _short_pivots(last_high: float = 95.0) -> list[ZigzagPivot]:
    """下跌镜像：LL → LH → LL → LH。"""
    return [
        _pivot(110.0, PivotKind.LOW, 10),
        _pivot(125.0, PivotKind.HIGH, 20),
        _pivot(80.0, PivotKind.LOW, 30),
        _pivot(last_high, PivotKind.HIGH, 40),
    ]


def _frame_from_close(close: np.ndarray) -> pd.DataFrame:
    """构造最小 OHLCV 帧；无止损/止盈时引擎只读 close。"""
    n = int(close.size)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 60,
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": np.full(n, 1.0, dtype=np.float64),
        }
    )


# ---------------------------------------------------------------------------
# 三腿几何
# ---------------------------------------------------------------------------


def test_three_legs_without_common_range_enters_long_at_confirmation() -> None:
    signals = plan_signals(_example_pivots(), _LENGTH, require_no_overlap=True)

    assert signals.entry_long[40], "示例三腿无共同区域，应在确认根做多"
    assert signals.exit_short[40], "同一根是看涨突破，应平空"
    assert not signals.entry_short.any(), "过滤器开启时不应有做空入场"
    assert not signals.entry_long[:40].any(), "不足三条腿前不得入场"


def test_common_overlap_skips_entry_but_still_exits() -> None:
    signals = plan_signals(
        _example_pivots(last_low=1725.00), _LENGTH, require_no_overlap=True
    )

    assert not signals.entry_long[40], "第三腿低点落在第一腿区间内，应跳过"
    assert signals.exit_short[40], "过滤器只影响入场，反向突破仍必须平空"


def test_touching_ranges_count_as_overlap() -> None:
    signals = plan_signals(
        _example_pivots(last_low=1729.30), _LENGTH, require_no_overlap=True
    )

    assert not signals.entry_long[40], "共同价格点视为重叠，严格大于才通过"


def test_mirror_short_setup_enters_short_at_confirmed_high() -> None:
    signals = plan_signals(_short_pivots(), _LENGTH, require_no_overlap=True)

    assert signals.entry_short[40], "下跌镜像三腿无共同区域，应在确认根做空"
    assert signals.exit_long[40], "同一根是看跌突破，应平多"


def test_has_no_common_overlap_requires_three_complete_legs() -> None:
    pivots = _example_pivots()

    assert not has_no_common_overlap(pivots, 2), "两个折点只有一条腿"
    assert not has_no_common_overlap(pivots, 1), "折点不足"
    assert has_no_common_overlap(pivots, 3), "四个折点构成三条腿"


# ---------------------------------------------------------------------------
# 开关与方向
# ---------------------------------------------------------------------------


def test_filter_off_enters_at_every_confirmation() -> None:
    signals = plan_signals(_example_pivots(), _LENGTH, require_no_overlap=False)

    assert signals.entry_short[10], "HIGH 确认后新段向下"
    assert signals.entry_long[20], "LOW 确认后新段向上"
    assert signals.entry_short[30], "HIGH 确认后新段向下"
    assert signals.entry_long[40], "LOW 确认后新段向上"


def test_invert_flips_entries_and_exits() -> None:
    signals = plan_signals(
        _example_pivots(), _LENGTH, require_no_overlap=True, invert=True
    )

    assert signals.entry_short[40], "反向模式在 LOW 确认根做空"
    assert signals.exit_long[40], "反向模式在 LOW 确认根平多"
    assert not signals.entry_long.any()
    assert not signals.exit_short[40]


def test_entry_and_exit_arrays_are_prefix_stable() -> None:
    full = plan_signals(_example_pivots(), 60, require_no_overlap=True)
    prefix = plan_signals(_example_pivots(), 41, require_no_overlap=True)

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        assert np.array_equal(getattr(prefix, name), getattr(full, name)[:41]), (
            f"{name} 在第 41 根之前必须与全帧一致"
        )


def test_confirm_index_beyond_length_raises() -> None:
    with pytest.raises(ValueError, match="确认根"):
        plan_signals(_example_pivots(), 40, require_no_overlap=True)


# ---------------------------------------------------------------------------
# 引擎集成
# ---------------------------------------------------------------------------


def test_engine_enters_at_confirmation_close_and_exits_at_next_reverse() -> None:
    close = np.full(60, 1700.0, dtype=np.float64)
    close[40:50] = 1740.0
    close[50:] = 1800.0
    frame = _frame_from_close(close)
    pivots = [*_example_pivots(), _pivot(1800.0, PivotKind.HIGH, 50)]
    signals = plan_signals(pivots, len(frame), require_no_overlap=True)

    trades = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(fee=0.0, slippage=0.0),
    ).trades

    assert len(trades) == 1
    trade = trades[0]
    assert (trade.entry_index, trade.exit_index) == (40, 50)
    assert trade.direction == 1
    assert trade.entry_price == pytest.approx(1740.0)
    assert trade.exit_price == pytest.approx(1800.0)
    assert trade.exit_kind is ExitKind.SIGNAL
    assert signals.position is PositionPolicy.SINGLE


def test_filter_off_matches_base_from_first_confirmation() -> None:
    n = 400
    index = np.arange(n, dtype=np.float64)
    close = 100.0 + 6.0 * np.sin(index / 5.0) + index * 0.02
    frame = pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 300,
            "open": close,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": np.full(n, 10.0, dtype=np.float64),
        }
    )
    ours = AlphaBreakoutNoOverlap().signals(
        frame,
        {
            "atr_period": 8.0,
            "atr_multiple": 1.0,
            "require_no_overlap": 0.0,
            "invert": 0.0,
        },
    )
    base = AlphaBreakoutFlip().signals(
        frame, {"atr_period": 8.0, "atr_multiple": 1.0, "invert": 0.0}
    )
    pivots = zigzag_indicator(frame).pivots
    first = next(
        pivot.confirm_index for pivot in pivots if pivot.confirm_index is not None
    )

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        assert np.array_equal(
            getattr(ours, name)[first:], getattr(base, name)[first:]
        ), f"{name} 从首个确认根起必须与 base invert=0 一致"


def test_strategy_wrapper_reports_same_signals_as_plan() -> None:
    frame = pd.DataFrame(
        {
            "time": np.arange(_LENGTH, dtype=np.int64) * 60,
            "open": 100.0 + np.arange(_LENGTH, dtype=np.float64),
            "high": 101.0 + np.arange(_LENGTH, dtype=np.float64),
            "low": 99.0 + np.arange(_LENGTH, dtype=np.float64),
            "close": 100.0 + np.arange(_LENGTH, dtype=np.float64),
            "volume": np.full(_LENGTH, 10.0, dtype=np.float64),
        }
    )
    params = {
        "atr_period": 8.0,
        "atr_multiple": 1.0,
        "require_no_overlap": 1.0,
        "invert": 0.0,
    }

    wrapped = AlphaBreakoutNoOverlap().signals(frame, params)
    pivots = zigzag_indicator(frame).pivots
    direct = plan_signals(pivots, len(frame), require_no_overlap=True)

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        assert np.array_equal(getattr(wrapped, name), getattr(direct, name)), (
            f"{name} 必须与纯函数 plan_signals 一致"
        )


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registry_exposes_strategy_defaults() -> None:
    strategy = get_strategy("alpha_breakout_no_overlap")

    assert isinstance(strategy, AlphaBreakoutNoOverlap)
    assert strategy.family == "strategy-alpha-breakout-no-overlap"
    assert strategy.hypothesis_id == "ALPHA_BREAKOUT_NO_OVERLAP"
    assert strategy.requires_htf is False
    assert {spec.name: spec.default for spec in strategy.params} == {
        "atr_period": 8.0,
        "atr_multiple": 1.0,
        "require_no_overlap": 1.0,
        "invert": 0.0,
    }
