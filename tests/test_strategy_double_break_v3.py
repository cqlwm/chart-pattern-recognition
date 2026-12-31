"""AlphaTrend 二次跌破 V3（`alpha_double_break_v3`）的单元与集成测试。

V3 = V2 全部规则 + 固定盈亏比 1:3，并**关闭 V2 的反向突破出场**：入场时按
「入场收盘到段极值止损」的距离定义 1R，止盈放在 3R。因此 V3 只有两种主动出场
（止损、3R 止盈），另外反向入场会把旧仓按 REVERSE 平掉（单仓模型）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.builtins.alpha_double_break import (
    AlphaDoubleBreakV2,
    AlphaDoubleBreakV3,
)
from chart_pattern_recognition.strategy.contracts import (
    ExitKind,
    FrameEnd,
    PositionPolicy,
    SignalFrame,
)
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    param_defaults,
    resolve_params,
)

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _frame(length: int = 1600, seed: int = 3) -> pd.DataFrame:
    """固定种子的随机游走 + 交替漂移，与 V1/V2 测试同源，便于版本对照。"""
    rng = np.random.default_rng(seed)
    index = np.arange(length, dtype=np.float64)
    drift = 0.0010 * np.sign(np.sin(index / 70.0))
    close = 100.0 * np.exp(np.cumsum(drift + 0.004 * rng.standard_normal(length)))
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.15
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def _target_frame() -> pd.DataFrame:
    """高波动夹具：确定性地产出至少一笔 3R 止盈成交（seed=27 / sigma=1%）。"""
    rng = np.random.default_rng(27)
    index = np.arange(1600, dtype=np.float64)
    drift = 0.0015 * np.sign(np.sin(index / 70.0))
    close = 100.0 * np.exp(np.cumsum(drift + 0.01 * rng.standard_normal(len(index))))
    span = np.abs(np.diff(close, prepend=close[0])) * 0.5 + 0.15
    return pd.DataFrame(
        {
            "time": 1_700_000_000 + index.astype(np.int64) * 3600,
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 10.0 + (index % 7),
        }
    )


def _signals(frame: pd.DataFrame, strategy: AlphaDoubleBreakV3) -> SignalFrame:
    return strategy.signals(frame, resolve_params(strategy, {}))


# ---------------------------------------------------------------------------
# 止盈屏障：3R 口径与版本一致性
# ---------------------------------------------------------------------------


def test_v3_targets_are_three_r_from_entry() -> None:
    frame = _frame()
    strategy = AlphaDoubleBreakV3()
    signals = _signals(frame, strategy)
    barriers = signals.barriers
    assert barriers is not None, "V3 必须带止损/止盈屏障"
    close = frame["close"].to_numpy(dtype=np.float64)
    entries = signals.entry_long | signals.entry_short

    assert entries.any(), "夹具应产出入场"
    assert np.all(np.isnan(barriers.target[~entries])), "非入场根不应有止盈价"
    for i in np.flatnonzero(signals.entry_short):
        index = int(i)
        risk = float(barriers.stop[index]) - close[index]
        assert risk > 0.0
        assert float(barriers.target[index]) == pytest.approx(
            close[index] - 3.0 * risk
        ), "空头止盈 = 入场价 − 3 × (止损 − 入场价)"
    for i in np.flatnonzero(signals.entry_long):
        index = int(i)
        risk = close[index] - float(barriers.stop[index])
        assert risk > 0.0
        assert float(barriers.target[index]) == pytest.approx(
            close[index] + 3.0 * risk
        ), "多头止盈 = 入场价 + 3 × (入场价 − 止损)"


def test_v3_entry_masks_and_stops_are_identical_to_v2() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v3 = AlphaDoubleBreakV3().signals(frame, resolve_params(AlphaDoubleBreakV3(), {}))
    assert v2.barriers is not None and v3.barriers is not None

    assert np.array_equal(v3.entry_long, v2.entry_long), "V3 不应改变入场"
    assert np.array_equal(v3.entry_short, v2.entry_short), "V3 不应改变入场"
    assert np.array_equal(v3.barriers.stop, v2.barriers.stop, equal_nan=True), (
        "V3 不应改变止损"
    )


def test_v3_disables_v2_reverse_breakout_exit() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    v3 = AlphaDoubleBreakV3().signals(frame, resolve_params(AlphaDoubleBreakV3(), {}))

    assert v2.exit_long.any() and v2.exit_short.any(), "V2 仍按反向突破平仓"
    assert not v3.exit_long.any(), "V3 关闭多头反向突破出场"
    assert not v3.exit_short.any(), "V3 关闭空头反向突破出场"


def test_v2_keeps_targets_empty() -> None:
    frame = _frame()
    v2 = AlphaDoubleBreakV2().signals(frame, resolve_params(AlphaDoubleBreakV2(), {}))
    assert v2.barriers is not None

    assert np.all(np.isnan(v2.barriers.target)), "V2 没有固定止盈，target 必须全为 NaN"


# ---------------------------------------------------------------------------
# 引擎：出场原因与 R 倍数
# ---------------------------------------------------------------------------


def test_v3_trades_exit_at_stop_target_or_reverse_breakout() -> None:
    frame = _target_frame()
    strategy = AlphaDoubleBreakV3()
    signals = _signals(frame, strategy)
    barriers = signals.barriers
    assert barriers is not None

    trades = run_backtest(frame, signals, Instrument(Market.SPOT, "TESTUSDT")).trades
    assert trades, "夹具应产出成交"
    kinds = {trade.exit_kind for trade in trades}
    assert kinds <= {ExitKind.STOP, ExitKind.TARGET, ExitKind.REVERSE}, (
        f"关闭反向突破出场后，只允许止损/止盈/反向入场平仓，实际 {kinds}"
    )

    for trade in trades:
        entry = trade.entry_index
        assert trade.r_gross is not None
        if trade.exit_kind is ExitKind.TARGET:
            assert trade.r_gross == pytest.approx(3.0), "止盈必须恰好贡献 +3R（毛）"
            assert trade.exit_price == pytest.approx(float(barriers.target[entry]))
        elif trade.exit_kind is ExitKind.STOP:
            assert trade.r_gross == pytest.approx(-1.0), "止损必须恰好贡献 −1R（毛）"
            assert trade.exit_price == pytest.approx(float(barriers.stop[entry]))
        else:
            assert trade.exit_kind is ExitKind.REVERSE, (
                f"非止损/止盈的出场只能是反向入场平仓，实际 {trade.exit_kind}"
            )


def test_v3_hits_three_r_target_somewhere_in_fixture() -> None:
    """3R 止盈必须真的被触发过，否则前面的 +3R 断言只是空转。"""
    frame = _target_frame()
    strategy = AlphaDoubleBreakV3()
    signals = _signals(frame, strategy)
    trades = run_backtest(frame, signals, Instrument(Market.SPOT, "TESTUSDT")).trades

    targets = [trade for trade in trades if trade.exit_kind is ExitKind.TARGET]
    assert targets, "夹具内应至少有一笔 3R 止盈成交"
    for trade in targets:
        assert trade.net > 0.0, "3R 止盈在扣成本后仍应为正"


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_v3_is_registered_with_v2_semantics_and_all_timeframes() -> None:
    strategy = get_strategy("alpha_double_break_v3")
    v2 = get_strategy("alpha_double_break_v2")

    assert strategy.family == "strategy-alpha-double-break-v3"
    assert strategy.hypothesis_id == "ALPHA_DOUBLE_BREAK_V3"
    assert [spec.name for spec in strategy.params] == ["atr_period", "atr_multiple"]
    assert resolve_params(strategy, {}) == param_defaults(strategy)
    assert strategy.intervals == ("1m", "5m", "15m", "1h", "4h", "1d")
    assert strategy.family != v2.family, "V3 必须是独立 family，台账互不污染"
    assert isinstance(strategy, AlphaDoubleBreakV3)
    signals = strategy.signals(_frame(), resolve_params(strategy, {}))
    assert signals.position is PositionPolicy.SINGLE
    assert signals.frame_end is FrameEnd.DROP
