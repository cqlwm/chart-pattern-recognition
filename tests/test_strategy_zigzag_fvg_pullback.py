"""`alpha_zigzag_fvg_pullback` 的纯函数与集成测试。

冻结规则见 `.memory/19-preregistration-alpha-zigzag-fvg-pullback.md`：
段确认后做已确认段方向；段内首个同向 FVG 近端挂限价，首触成交；
止盈放回调段首个反向 FVG；无 FVG 回退反转根收盘；下一反转收盘出场。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.fvg import Fvg, FvgSide
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import (
    PivotKind,
    ZigzagPivot,
    ZigzagSegment,
    zigzag_indicator,
)
from chart_pattern_recognition.strategy.builtins.alpha_flip import AlphaBreakoutFlip
from chart_pattern_recognition.strategy.builtins.alpha_zigzag_fvg_pullback import (
    AlphaZigzagFvgPullback,
    plan_signals,
)
from chart_pattern_recognition.strategy.contracts import (
    CostModel,
    ExitKind,
    PositionPolicy,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy

_SPOT = Instrument(Market.SPOT, "BTCUSDT")
_PARAMS = {
    "atr_period": 8.0,
    "atr_multiple": 1.0,
    "entry_fvg": 1.0,
    "exit_fvg": 1.0,
}


def _segment(
    start: int,
    end: int,
    pivot_index: int,
    price: float,
    kind: PivotKind,
    confirm: int | None,
) -> ZigzagSegment:
    pivot = ZigzagPivot(
        index=pivot_index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )
    return ZigzagSegment(start_index=start, end_index=end, pivot=pivot)


def _fvg(
    side: FvgSide,
    formed: int,
    expires: int,
    gap_low: float,
    gap_high: float,
) -> Fvg:
    return Fvg(
        side=side,
        formed_index=formed,
        expires_index=expires,
        gap_low=gap_low,
        gap_high=gap_high,
        height_atr=1.0,
    )


def _arrays(
    n: int,
    *,
    close: dict[int, float] | None = None,
    high: dict[int, float] | None = None,
    low: dict[int, float] | None = None,
    close_default: float = 100.0,
    high_default: float = 101.0,
    low_default: float = 99.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    close_arr = np.full(n, close_default, dtype=np.float64)
    high_arr = np.full(n, high_default, dtype=np.float64)
    low_arr = np.full(n, low_default, dtype=np.float64)
    for index, value in (close or {}).items():
        close_arr[index] = value
    for index, value in (high or {}).items():
        high_arr[index] = value
    for index, value in (low or {}).items():
        low_arr[index] = value
    return high_arr, low_arr, close_arr


def _up_down_up(n: int = 30) -> list[ZigzagSegment]:
    return [
        _segment(0, 9, 5, 120.0, PivotKind.HIGH, 10),
        _segment(10, 19, 15, 90.0, PivotKind.LOW, 20),
        _segment(20, n - 1, 25, 130.0, PivotKind.HIGH, None),
    ]


# ---------------------------------------------------------------------------
# 入场：段内首个同向 FVG 的近端限价
# ---------------------------------------------------------------------------


def test_up_leg_places_long_limit_at_first_bullish_fvg_near_edge() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low={12: 104.0}, high={20: 130.0}, low_default=110.0)
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),
        _fvg(FvgSide.BEARISH, 11, 30, 112.0, 116.0),
    )

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )

    assert not signals.entry_long[10], "有可用 FVG 时不在确认根市价入场"
    assert signals.limits is not None
    assert signals.limits.long[12], "第 12 根 low=104 首次触及 105，必须成交"
    assert signals.limits.long_price[12] == pytest.approx(105.0)
    assert signals.barriers is not None
    assert signals.barriers.target[12] == pytest.approx(112.0), "止盈取回调段首个看跌 FVG 下沿"
    assert signals.exit_long[20], "下一次确认（看涨突破）平多"


def test_down_leg_places_short_limit_at_first_bearish_fvg_near_edge() -> None:
    high, low, close = _arrays(30, close={10: 100.0}, high={13: 111.0}, low={20: 80.0})
    segments = [
        _segment(0, 9, 5, 80.0, PivotKind.LOW, 10),
        _segment(10, 19, 15, 120.0, PivotKind.HIGH, 20),
        _segment(20, 29, 25, 70.0, PivotKind.LOW, None),
    ]
    fvgs = (
        _fvg(FvgSide.BEARISH, 4, 30, 110.0, 115.0),
        _fvg(FvgSide.BULLISH, 12, 30, 95.0, 98.0),
    )

    signals = plan_signals(
        segments, fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )

    assert not signals.entry_short[10]
    assert signals.limits is not None
    assert signals.limits.short[13]
    assert signals.limits.short_price[13] == pytest.approx(110.0)
    assert signals.barriers is not None
    assert signals.barriers.target[13] == pytest.approx(98.0)
    assert signals.exit_short[20]


def test_first_fvg_must_be_active_at_confirmation_bar() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low={12: 104.0}, low_default=110.0)
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 10, 100.0, 105.0),  # 在 B 时已失效
        _fvg(FvgSide.BULLISH, 6, 30, 106.0, 108.0),
    )

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=False
    )

    assert signals.limits is not None
    assert signals.limits.long[12]
    assert signals.limits.long_price[12] == pytest.approx(108.0), "失效的首个缺口应跳过"


def test_no_touch_before_next_reversal_leaves_leg_without_trade() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low_default=110.0)
    fvgs = (_fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),)

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=False
    )

    assert not signals.entry_long.any()
    assert signals.limits is None, "未触及限价不得生成成交事件"


def test_limit_on_wrong_side_of_confirmation_close_falls_back_to_market() -> None:
    high, low, close = _arrays(30, close={10: 112.0}, low={12: 104.0}, low_default=110.0)
    fvgs = (_fvg(FvgSide.BULLISH, 3, 30, 110.0, 115.0),)  # 近端 115 已在收盘上方

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=False
    )

    assert signals.entry_long[10], "FVG 不在回撤侧，退回确认根收盘市价"
    assert signals.limits is None


# ---------------------------------------------------------------------------
# 回退：无 FVG / 关闭 entry_fvg
# ---------------------------------------------------------------------------


def test_no_fvg_in_leg_falls_back_to_confirmation_close() -> None:
    high, low, close = _arrays(30, close={10: 110.0})
    fvgs = (_fvg(FvgSide.BEARISH, 10, 30, 115.0, 120.0),)

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )

    assert signals.entry_long[10]
    assert signals.limits is None
    assert signals.barriers is not None
    assert signals.barriers.target[10] == pytest.approx(115.0), "回退入场也能用确认根当根的 FVG 止盈"


def test_entry_fvg_off_always_enters_at_confirmation_close() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low={12: 104.0}, low_default=110.0)
    fvgs = (_fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),)

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=False, exit_fvg=False
    )

    assert signals.entry_long[10]
    assert signals.limits is None or not signals.limits.long.any()


# ---------------------------------------------------------------------------
# 止盈的因果与失效
# ---------------------------------------------------------------------------


def test_take_profit_only_uses_fvg_known_before_fill_bar() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low={12: 104.0}, low_default=110.0)
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),
        _fvg(FvgSide.BEARISH, 12, 30, 112.0, 116.0),  # 与成交根同根，不能用
    )

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )

    assert signals.limits is not None and signals.limits.long[12]
    assert signals.barriers is not None
    assert np.isnan(signals.barriers.target[12]), "成交根只能用到 t-1 的收盘"


def test_take_profit_must_be_on_profit_side() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low={12: 104.0}, low_default=110.0)
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),
        _fvg(FvgSide.BEARISH, 11, 30, 100.0, 104.0),  # gap_low 在成交价 105 下方
    )

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )

    assert signals.barriers is not None
    assert np.isnan(signals.barriers.target[12])


def test_exit_fvg_off_leaves_all_targets_nan() -> None:
    high, low, close = _arrays(30, close={10: 118.0}, low={12: 104.0}, low_default=110.0)
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),
        _fvg(FvgSide.BEARISH, 11, 30, 112.0, 116.0),
    )

    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=False
    )

    assert signals.barriers is not None
    assert np.isnan(signals.barriers.target).all()


# ---------------------------------------------------------------------------
# 撤单与下一段重挂
# ---------------------------------------------------------------------------


def test_unfilled_order_expires_at_next_reversal_and_new_leg_replaces_it() -> None:
    high, low, close = _arrays(40, close={10: 118.0, 20: 100.0}, high={22: 111.0})
    segments = [
        _segment(0, 9, 5, 120.0, PivotKind.HIGH, 10),
        _segment(10, 19, 15, 90.0, PivotKind.LOW, 20),
        _segment(20, 29, 25, 130.0, PivotKind.HIGH, 30),
        _segment(30, 39, 35, 70.0, PivotKind.LOW, None),
    ]
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 40, 95.0, 96.0),  # 第 1 段：11..19 的 low=99，未触及
        _fvg(FvgSide.BEARISH, 11, 40, 110.0, 115.0),  # 第 2 段：第 22 根 high=111 成交
    )

    signals = plan_signals(
        segments, fvgs, high, low, close, entry_fvg=True, exit_fvg=False
    )

    assert signals.limits is not None
    assert not signals.limits.long.any(), "第 1 段未触及，不得成交"
    assert signals.limits.short[22], "第 2 段在新确认后重新挂单并首触"
    assert not signals.limits.short[20], "确认根当根不成交，从下一根起挂"


# ---------------------------------------------------------------------------
# 与 base invert=1 的对照
# ---------------------------------------------------------------------------


def _triangle_frame(n: int = 240) -> pd.DataFrame:
    i = np.arange(n, dtype=np.float64)
    phase = np.mod(i, 12.0)
    close = 100.0 + np.where(phase <= 6.0, phase * 2.0, (12.0 - phase) * 2.0)
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "datetime": pd.date_range("2026-01-01", periods=n, freq="h"),
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": np.full(n, 1000.0),
        }
    )


def test_market_only_arm_matches_base_invert_one_after_first_breakout() -> None:
    frame = _triangle_frame()
    ours = AlphaZigzagFvgPullback().signals(
        frame, {**_PARAMS, "entry_fvg": 0.0, "exit_fvg": 0.0}
    )
    base = AlphaBreakoutFlip().signals(
        frame, {"atr_period": 8.0, "atr_multiple": 1.0, "invert": 1.0}
    )
    segments = zigzag_indicator(frame).segments
    first_confirmation = segments[1].start_index

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        assert np.array_equal(
            getattr(ours, name)[first_confirmation:],
            getattr(base, name)[first_confirmation:],
        ), f"{name} 从首个确认根起必须与 base invert=1 一致"


def test_planner_is_prefix_stable_with_limit_fill() -> None:
    full_segments = [
        _segment(0, 19, 10, 120.0, PivotKind.HIGH, 20),
        _segment(20, 39, 30, 90.0, PivotKind.LOW, 40),
        _segment(40, 59, 50, 130.0, PivotKind.HIGH, None),
    ]
    prefix_segments = [
        _segment(0, 19, 10, 120.0, PivotKind.HIGH, 20),
        _segment(20, 29, 25, 90.0, PivotKind.LOW, None),
    ]
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 60, 100.0, 105.0),
        _fvg(FvgSide.BEARISH, 21, 60, 112.0, 116.0),
    )
    high, low, close = _arrays(
        60,
        close={20: 118.0},
        low={22: 104.0},
        high={40: 130.0},
        low_default=110.0,
    )
    full = plan_signals(
        full_segments, fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )
    cut = 30
    prefix = plan_signals(
        prefix_segments,
        fvgs,
        high[:cut],
        low[:cut],
        close[:cut],
        entry_fvg=True,
        exit_fvg=True,
    )

    for name in ("entry_long", "entry_short", "exit_long", "exit_short"):
        assert np.array_equal(getattr(prefix, name), getattr(full, name)[:cut])
    assert full.limits is not None and prefix.limits is not None
    for name in ("long", "short"):
        assert np.array_equal(
            getattr(prefix.limits, name), getattr(full.limits, name)[:cut]
        )
    for name in ("long_price", "short_price"):
        assert np.allclose(
            getattr(prefix.limits, name),
            getattr(full.limits, name)[:cut],
            equal_nan=True,
        )
    assert full.barriers is not None and prefix.barriers is not None
    assert np.allclose(
        prefix.barriers.target, full.barriers.target[:cut], equal_nan=True
    )


# ---------------------------------------------------------------------------
# 引擎集成与注册
# ---------------------------------------------------------------------------


def test_engine_fills_limit_and_targets_first_pullback_fvg() -> None:
    high, low, close = _arrays(
        30,
        close={10: 118.0, 19: 115.0, 20: 125.0},
        low={12: 104.0},
        high={19: 130.0, 20: 130.0},
        low_default=110.0,
    )
    fvgs = (
        _fvg(FvgSide.BULLISH, 3, 30, 100.0, 105.0),
        _fvg(FvgSide.BEARISH, 11, 30, 112.0, 116.0),
    )
    signals = plan_signals(
        _up_down_up(), fvgs, high, low, close, entry_fvg=True, exit_fvg=True
    )
    frame = pd.DataFrame(
        {
            "time": np.arange(30, dtype=np.int64) * 3600,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(30, 1000.0),
        }
    )

    trades = run_backtest(
        frame, signals, _SPOT, cost=CostModel(fee=0.0, slippage=0.0)
    ).trades

    assert len(trades) == 1
    trade = trades[0]
    assert (trade.entry_index, trade.entry_price) == (12, 105.0)
    assert (trade.exit_index, trade.exit_price) == (19, 112.0)
    assert trade.exit_kind is ExitKind.TARGET
    assert signals.position is PositionPolicy.SINGLE


def test_registry_exposes_strategy_defaults() -> None:
    strategy = get_strategy("alpha_zigzag_fvg_pullback")

    assert isinstance(strategy, AlphaZigzagFvgPullback)
    assert strategy.family == "strategy-alpha-zigzag-fvg-pullback"
    assert strategy.hypothesis_id == "ALPHA_ZIGZAG_FVG_PULLBACK"
    assert strategy.intervals == ("15m", "1h", "4h", "1d")
    assert strategy.requires_htf is False
    assert {spec.name: spec.default for spec in strategy.params} == {
        "atr_period": 8.0,
        "atr_multiple": 1.0,
        "entry_fvg": 1.0,
        "exit_fvg": 1.0,
    }
