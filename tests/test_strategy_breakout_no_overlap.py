"""`alpha_breakout_no_overlap` 的几何、信号与集成测试。

冻结规则见 `.memory/22-preregistration-alpha-breakout-no-overlap-v2.md`：
在 AlphaTrend 折点确认根，取最近三条折点腿；三腿没有共同价格区域才入场；
止损放最近确认折点极值，止盈固定 3R；取消反向突破平仓；单仓。

测试优先使用手工折点，避免把指标噪声混进几何判定。
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import (
    PivotKind,
    ZigzagPivot,
    zigzag_indicator,
)
from chart_pattern_recognition.strategy.builtins.alpha_breakout_no_overlap import (
    AlphaBreakoutNoOverlap,
    has_no_common_overlap,
    plan_signals,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    PositionPolicy,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy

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


def _close(
    length: int = _LENGTH,
    *,
    base: float = 1740.0,
    overrides: Mapping[int, float] | None = None,
) -> np.ndarray:
    """构造收盘价序列；用 overrides 精确控制各确认根的入场价。"""
    close = np.full(length, base, dtype=np.float64)
    for index, price in (overrides or {}).items():
        close[index] = price
    return close


def _frame_from_close(close: np.ndarray) -> pd.DataFrame:
    """构造最小 OHLCV 帧；high/low 等于 close，便于直接控制屏障触发。"""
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
# 三腿几何与结构止损
# ---------------------------------------------------------------------------


def test_three_legs_without_common_range_enters_long_at_confirmation() -> None:
    close = _close(overrides={40: 1760.0})
    signals = plan_signals(_example_pivots(), close, require_no_overlap=True)

    assert signals.entry_long[40], "示例三腿无共同区域，应在确认根做多"
    assert not signals.entry_short.any(), "过滤器开启时不应有做空入场"
    assert not signals.entry_long[:40].any(), "不足三条腿前不得入场"
    assert not signals.exit_long.any(), "反向突破平仓已取消"
    assert not signals.exit_short.any(), "反向突破平仓已取消"

    barriers = signals.barriers
    assert barriers is not None, "结构止损必须给出屏障计划"
    assert barriers.stop[40] == pytest.approx(1738.23), "止损取最近确认折点低点"
    assert barriers.target[40] == pytest.approx(
        1760.0 + 3.0 * (1760.0 - 1738.23)
    ), "止盈必须是入场价上方 3R"


def test_common_overlap_skips_entry_without_barrier() -> None:
    close = _close(overrides={40: 1760.0})
    signals = plan_signals(
        _example_pivots(last_low=1725.00), close, require_no_overlap=True
    )

    assert not signals.entry_long[40], "第三腿低点落在第一腿区间内，应跳过"
    assert signals.barriers is not None
    assert np.isnan(signals.barriers.stop[40]), "未入场不得留下止损"


def test_touching_ranges_count_as_overlap() -> None:
    close = _close(overrides={40: 1760.0})
    signals = plan_signals(
        _example_pivots(last_low=1729.30), close, require_no_overlap=True
    )

    assert not signals.entry_long[40], "共同价格点视为重叠，严格大于才通过"


def test_mirror_short_setup_enters_short_at_confirmed_high() -> None:
    close = _close(base=90.0, overrides={40: 88.0})
    signals = plan_signals(_short_pivots(), close, require_no_overlap=True)

    assert signals.entry_short[40], "下跌镜像三腿无共同区域，应在确认根做空"
    assert not signals.entry_long.any()
    assert not signals.exit_long.any(), "反向突破平仓已取消"

    barriers = signals.barriers
    assert barriers is not None
    assert barriers.stop[40] == pytest.approx(95.0), "止损取最近确认折点高点"
    assert barriers.target[40] == pytest.approx(
        88.0 - 3.0 * (95.0 - 88.0)
    ), "止盈必须在入场价下方 3R"


def test_has_no_common_overlap_requires_three_complete_legs() -> None:
    pivots = _example_pivots()

    assert not has_no_common_overlap(pivots, 2), "两个折点只有一条腿"
    assert not has_no_common_overlap(pivots, 1), "折点不足"
    assert has_no_common_overlap(pivots, 3), "四个折点构成三条腿"


# ---------------------------------------------------------------------------
# 开关与方向
# ---------------------------------------------------------------------------


def test_filter_off_enters_at_every_confirmation() -> None:
    close = _close(overrides={10: 1725.0, 20: 1730.0, 30: 1745.0, 40: 1745.0})
    signals = plan_signals(_example_pivots(), close, require_no_overlap=False)

    assert signals.entry_short[10], "HIGH 确认后新段向下"
    assert signals.entry_long[20], "LOW 确认后新段向上"
    assert signals.entry_short[30], "HIGH 确认后新段向下"
    assert signals.entry_long[40], "LOW 确认后新段向上"
    assert signals.barriers is not None
    assert signals.barriers.stop[10] == pytest.approx(1729.30)
    assert signals.barriers.stop[20] == pytest.approx(1719.25)
    assert signals.barriers.stop[30] == pytest.approx(1750.23)
    assert signals.barriers.stop[40] == pytest.approx(1738.23)


def test_invert_flips_direction_and_uses_opposite_pivot_for_stop() -> None:
    close = _close(overrides={40: 1745.0})
    signals = plan_signals(
        _example_pivots(), close, require_no_overlap=True, invert=True
    )

    assert signals.entry_short[40], "反向模式在 LOW 确认根做空"
    assert not signals.entry_long.any()
    assert not signals.exit_long.any()

    barriers = signals.barriers
    assert barriers is not None
    assert barriers.stop[40] == pytest.approx(1750.23), "做空止损取最近确认高点"
    assert barriers.target[40] == pytest.approx(1745.0 - 3.0 * (1750.23 - 1745.0))


def test_custom_risk_reward_scales_long_target() -> None:
    close = _close(overrides={40: 1760.0})
    signals = plan_signals(
        _example_pivots(), close, require_no_overlap=True, risk_reward=2.0
    )

    assert signals.entry_long[40]
    barriers = signals.barriers
    assert barriers is not None
    assert barriers.target[40] == pytest.approx(
        1760.0 + 2.0 * (1760.0 - 1738.23)
    ), "止盈必须按配置的盈亏比缩放"


def test_custom_risk_reward_scales_short_target() -> None:
    close = _close(base=90.0, overrides={40: 88.0})
    signals = plan_signals(
        _short_pivots(), close, require_no_overlap=True, risk_reward=1.5
    )

    assert signals.entry_short[40]
    barriers = signals.barriers
    assert barriers is not None
    assert barriers.target[40] == pytest.approx(
        88.0 - 1.5 * (95.0 - 88.0)
    ), "做空止盈必须按配置的盈亏比缩放"


def test_non_positive_risk_reward_raises() -> None:
    close = _close(overrides={40: 1760.0})

    with pytest.raises(ValueError, match="盈亏比"):
        plan_signals(_example_pivots(), close, risk_reward=0.0)


def test_entry_skipped_when_close_is_on_wrong_side_of_stop() -> None:
    long_close = _close(overrides={40: 1730.0})
    long_signals = plan_signals(_example_pivots(), long_close, require_no_overlap=True)

    assert not long_signals.entry_long[40], "做多收盘已低于折点低点，R <= 0，应跳过"
    assert long_signals.barriers is not None
    assert np.isnan(long_signals.barriers.stop[40])

    short_close = _close(base=90.0, overrides={40: 100.0})
    short_signals = plan_signals(
        _short_pivots(), short_close, require_no_overlap=True
    )

    assert not short_signals.entry_short[40], "做空收盘已高于折点高点，R <= 0，应跳过"
    assert short_signals.barriers is not None
    assert np.isnan(short_signals.barriers.stop[40])


def test_entry_and_exit_arrays_are_prefix_stable() -> None:
    full_close = _close(length=60, overrides={40: 1745.0})
    prefix_close = full_close[:41]
    full = plan_signals(_example_pivots(), full_close, require_no_overlap=True)
    prefix = plan_signals(_example_pivots(), prefix_close, require_no_overlap=True)

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        np.testing.assert_array_equal(
            getattr(prefix, name),
            getattr(full, name)[:41],
            err_msg=f"{name} 在第 41 根之前必须与全帧一致",
        )

    assert prefix.barriers is not None and full.barriers is not None
    for name in ("stop", "target", "deadline"):
        np.testing.assert_array_equal(
            getattr(prefix.barriers, name),
            getattr(full.barriers, name)[:41],
            err_msg=f"barriers.{name} 在第 41 根之前必须与全帧一致",
        )


def test_confirm_index_beyond_length_raises() -> None:
    with pytest.raises(ValueError, match="确认根"):
        plan_signals(_example_pivots(), _close(length=40), require_no_overlap=True)


# ---------------------------------------------------------------------------
# 引擎集成
# ---------------------------------------------------------------------------


def test_engine_exits_long_at_structure_stop() -> None:
    close = _close(length=60, overrides={40: 1745.0, 41: 1730.0})
    frame = _frame_from_close(close)
    signals = plan_signals(_example_pivots(), close, require_no_overlap=True)

    outcome = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(fee=0.0, slippage=0.0),
    )

    assert len(outcome.trades) == 1, "跌破折点低点必须止损出场"
    trade = outcome.trades[0]
    assert (trade.entry_index, trade.exit_index) == (40, 41)
    assert trade.direction == 1
    assert trade.exit_kind is ExitKind.STOP
    assert trade.exit_price == pytest.approx(1738.23)
    assert trade.risk == pytest.approx(1745.0 - 1738.23)
    assert trade.r_net == pytest.approx(-1.0), "零成本下止损即 -1R"
    assert signals.position is PositionPolicy.SINGLE


def test_engine_exits_long_at_three_r_target() -> None:
    close = _close(length=60, overrides={40: 1745.0, 41: 1770.0})
    frame = _frame_from_close(close)
    signals = plan_signals(_example_pivots(), close, require_no_overlap=True)

    outcome = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(fee=0.0, slippage=0.0),
    )

    assert len(outcome.trades) == 1, "触及 3R 必须止盈出场"
    trade = outcome.trades[0]
    assert (trade.entry_index, trade.exit_index) == (40, 41)
    assert trade.exit_kind is ExitKind.TARGET
    assert trade.exit_price == pytest.approx(1745.0 + 3.0 * (1745.0 - 1738.23))
    assert trade.r_net == pytest.approx(3.0), "零成本下止盈即 +3R"


def test_reverse_confirmation_does_not_close_position_without_new_entry() -> None:
    close = _close(length=60, overrides={40: 1745.0})
    close[50:] = 1760.0
    frame = _frame_from_close(close)
    pivots = [*_example_pivots(), _pivot(1760.0, PivotKind.HIGH, 50)]
    signals = plan_signals(pivots, close, require_no_overlap=True)

    assert not signals.entry_short[50], "该确认未通过三线过滤，不应反手"
    assert not signals.exit_long.any(), "反向确认不再无条件平仓"

    outcome = run_backtest(
        frame,
        signals,
        Instrument(Market.SPOT, "TESTUSDT"),
        cost=CostModel(fee=0.0, slippage=0.0),
    )

    assert not outcome.trades, "既未止损也未止盈，不应有已平仓成交"
    assert len(outcome.open_positions) == 1, "持仓应保留到帧末"
    assert outcome.open_positions[0].entry_index == 40


def test_strategy_wrapper_passes_risk_reward_to_barriers() -> None:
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
    params = {
        "atr_period": 8.0,
        "atr_multiple": 1.0,
        "risk_reward": 2.0,
        "require_no_overlap": 0.0,
        "invert": 0.0,
    }

    signals = AlphaBreakoutNoOverlap().signals(frame, params)
    barriers = signals.barriers
    assert barriers is not None
    entries = np.flatnonzero(signals.entry_long | signals.entry_short)
    assert entries.size > 0, "关闭过滤器后应至少产生一笔入场"

    for position in entries:
        stop = barriers.stop[position]
        target = barriers.target[position]
        assert np.isfinite(stop) and np.isfinite(target)
        risk = (
            close[position] - stop
            if signals.entry_long[position]
            else stop - close[position]
        )
        expected = (
            close[position] + 2.0 * risk
            if signals.entry_long[position]
            else close[position] - 2.0 * risk
        )
        assert target == pytest.approx(expected), "包装层必须把 risk_reward 传给屏障"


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
    close = frame["close"].to_numpy(dtype=np.float64)
    direct = plan_signals(
        zigzag_indicator(frame).pivots, close, require_no_overlap=True
    )

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        np.testing.assert_array_equal(
            getattr(wrapped, name),
            getattr(direct, name),
            err_msg=f"{name} 必须与纯函数 plan_signals 一致",
        )

    assert wrapped.barriers is not None and direct.barriers is not None
    for name in ("stop", "target", "deadline"):
        np.testing.assert_array_equal(
            getattr(wrapped.barriers, name),
            getattr(direct.barriers, name),
            err_msg=f"barriers.{name} 必须与纯函数 plan_signals 一致",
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
        "risk_reward": 3.0,
        "require_no_overlap": 1.0,
        "invert": 0.0,
    }
