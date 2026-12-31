"""HTF Pullback V3：HTF 摆动止损 + 浮盈条件结构出场。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import PivotKind, ZigzagPivot
from chart_pattern_recognition.strategy.builtins.htf_pullback import (
    HtfPullbackV3,
    widen_stop_with_htf,
)
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    ExitKind,
    FrameEnd,
    SignalFrame,
    StrategyTrade,
)
from chart_pattern_recognition.strategy.data import load_corpus
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.htf import (
    htf_swing_levels,
    swing_level_series,
)
from chart_pattern_recognition.strategy.registry import get_strategy, resolve_params

_CACHE = Path(".data/klines/usdm")


def _pivot(index: int, price: float, kind: PivotKind, confirm: int | None) -> ZigzagPivot:
    return ZigzagPivot(
        index=index,
        datetime=None,
        price=price,
        kind=kind,
        confirmed=confirm is not None,
        confirm_index=confirm,
    )


def _engine_frame(exit_close: float, exit_high: float, exit_low: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": np.arange(5, dtype=np.int64) * 60,
            "open": [100.0, 100.0, 100.0, 99.0, exit_close],
            "high": [101.0, 101.0, 101.0, exit_high, exit_high],
            "low": [99.0, 99.0, 98.0, exit_low, exit_low],
            "close": [100.0, 100.0, 99.0, exit_close, exit_close],
            "volume": np.full(5, 10.0),
        }
    )


def _signal_frame(*, direction: int, stop: float, require_profit: bool) -> SignalFrame:
    length = 5
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_short = np.zeros(length, dtype=np.bool_)
    exit_long = np.zeros(length, dtype=np.bool_)
    exit_short = np.zeros(length, dtype=np.bool_)
    if direction > 0:
        entry_long[1] = True
        exit_long[3] = True
    else:
        entry_short[1] = True
        exit_short[3] = True
    stop_arr = np.full(length, np.nan, dtype=np.float64)
    stop_arr[1] = stop
    barriers = Barriers(
        stop=stop_arr,
        target=np.full(length, np.nan, dtype=np.float64),
        deadline=np.full(length, -1, dtype=np.int64),
    )
    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=exit_long,
        exit_short=exit_short,
        barriers=barriers,
        frame_end=FrameEnd.DROP,
        exit_requires_profit=require_profit,
    )


def _run(frame: pd.DataFrame, signals: SignalFrame) -> tuple[StrategyTrade, ...]:
    instrument = Instrument(symbol="BTCUSDT", market=Market.SPOT)
    return run_backtest(frame, signals, instrument).trades


# ---------- 引擎：浮盈条件出场 ----------


def test_long_structure_exit_in_loss_is_ignored() -> None:
    frame = _engine_frame(96.0, 100.0, 95.0)
    signals = _signal_frame(direction=1, stop=90.0, require_profit=True)

    trades = _run(frame, signals)

    assert trades == (), "浮亏时的结构出场应被忽略，继续持有"


def test_long_structure_exit_in_profit_closes() -> None:
    frame = _engine_frame(102.0, 103.0, 98.0)
    signals = _signal_frame(direction=1, stop=90.0, require_profit=True)

    trades = _run(frame, signals)

    assert len(trades) == 1, "浮盈时应按结构信号平仓"
    assert trades[0].exit_price == pytest.approx(102.0)
    assert trades[0].exit_kind is ExitKind.SIGNAL


def test_short_structure_exit_in_loss_is_ignored() -> None:
    frame = _engine_frame(104.0, 105.0, 99.0)
    signals = _signal_frame(direction=-1, stop=110.0, require_profit=True)

    trades = _run(frame, signals)

    assert trades == (), "空头浮亏时的结构出场应被忽略"


def test_short_structure_exit_in_profit_closes() -> None:
    frame = _engine_frame(98.0, 101.0, 97.0)
    signals = _signal_frame(direction=-1, stop=110.0, require_profit=True)

    trades = _run(frame, signals)

    assert len(trades) == 1, "空头浮盈时应按结构信号平仓"
    assert trades[0].exit_price == pytest.approx(98.0)


def test_loss_still_exits_at_hard_stop() -> None:
    frame = _engine_frame(95.0, 99.0, 95.0)
    signals = _signal_frame(direction=1, stop=95.0, require_profit=True)

    trades = _run(frame, signals)

    assert len(trades) == 1, "浮亏可以持有，但不能越过硬止损"
    assert trades[0].exit_kind is ExitKind.STOP
    assert trades[0].exit_price == pytest.approx(95.0)


def test_default_keeps_unconditional_exit() -> None:
    frame = _engine_frame(96.0, 100.0, 95.0)
    signals = _signal_frame(direction=1, stop=90.0, require_profit=False)

    trades = _run(frame, signals)

    assert len(trades) == 1, "默认行为不变：结构出场不看盈亏"
    assert trades[0].exit_price == pytest.approx(96.0)


# ---------- HTF 摆动点因果序列 ----------


def test_swing_level_series_respects_confirmation_time() -> None:
    pivots = [
        _pivot(5, 100.0, PivotKind.LOW, 10),
        _pivot(8, 110.0, PivotKind.HIGH, 12),
        _pivot(20, 105.0, PivotKind.LOW, 25),
        _pivot(22, 108.0, PivotKind.HIGH, 27),
    ]
    times = np.arange(40, dtype=np.int64)

    lows = swing_level_series(pivots, times, times, kind=PivotKind.LOW)
    highs = swing_level_series(pivots, times, times, kind=PivotKind.HIGH)

    assert np.isnan(lows[10]), "confirm 根本身不可见，下一根开盘才可见"
    assert lows[11] == pytest.approx(100.0)
    assert lows[25] == pytest.approx(100.0)
    assert lows[26] == pytest.approx(105.0)
    assert np.isnan(highs[12])
    assert highs[13] == pytest.approx(110.0)
    assert highs[27] == pytest.approx(110.0)
    assert highs[28] == pytest.approx(108.0)


def test_unconfirmed_swing_is_ignored() -> None:
    pivots = [_pivot(5, 100.0, PivotKind.LOW, None)]
    times = np.arange(20, dtype=np.int64)

    lows = swing_level_series(pivots, times, times, kind=PivotKind.LOW)

    assert np.isnan(lows).all(), "未确认折点不得进入止损序列"


# ---------- 止损取宽 ----------


def test_widen_long_stop_takes_lower_of_exec_and_htf() -> None:
    length = 4
    stop = np.full(length, np.nan)
    stop[0] = 98.0
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_long[0] = True
    close = np.full(length, 100.0)
    swing_low = np.full(length, np.nan)
    swing_low[0] = 96.0
    swing_high = np.full(length, np.nan)

    result = widen_stop_with_htf(
        stop=stop,
        entry_long=entry_long,
        entry_short=np.zeros(length, dtype=np.bool_),
        close=close,
        swing_low=swing_low,
        swing_high=swing_high,
    )

    assert result[0] == pytest.approx(96.0), "HTF 摆动低更宽，应取 96"


def test_widen_long_stop_ignores_tighter_or_invalid_htf() -> None:
    length = 4
    stop = np.full(length, np.nan)
    stop[0] = 98.0
    entry_long = np.zeros(length, dtype=np.bool_)
    entry_long[0] = True
    close = np.full(length, 100.0)
    swing_low = np.full(length, np.nan)
    swing_low[0] = 99.5
    swing_high = np.full(length, np.nan)

    tighter = widen_stop_with_htf(
        stop=stop,
        entry_long=entry_long,
        entry_short=np.zeros(length, dtype=np.bool_),
        close=close,
        swing_low=swing_low,
        swing_high=swing_high,
    )
    swing_low[0] = 101.0
    invalid = widen_stop_with_htf(
        stop=stop,
        entry_long=entry_long,
        entry_short=np.zeros(length, dtype=np.bool_),
        close=close,
        swing_low=swing_low,
        swing_high=swing_high,
    )

    assert tighter[0] == pytest.approx(98.0), "HTF 更紧时不收紧原止损"
    assert invalid[0] == pytest.approx(98.0), "HTF 摆动点在入场价上方时无效，沿用原止损"


def test_widen_short_stop_takes_higher_of_exec_and_htf() -> None:
    length = 4
    stop = np.full(length, np.nan)
    stop[0] = 102.0
    entry_short = np.zeros(length, dtype=np.bool_)
    entry_short[0] = True
    close = np.full(length, 100.0)
    swing_high = np.full(length, np.nan)
    swing_high[0] = 104.0

    result = widen_stop_with_htf(
        stop=stop,
        entry_long=np.zeros(length, dtype=np.bool_),
        entry_short=entry_short,
        close=close,
        swing_low=np.full(length, np.nan),
        swing_high=swing_high,
    )

    assert result[0] == pytest.approx(104.0), "HTF 摆动高更宽，应取 104"


# ---------- 策略注册与装配 ----------


def test_v3_is_registered_with_v1_entry_rules() -> None:
    strategy = get_strategy("htf_pullback_v3")
    specs = {spec.name: spec for spec in strategy.params}

    assert isinstance(strategy, HtfPullbackV3)
    assert strategy.version == "3.0.0"
    assert strategy.family == "strategy-htf-pullback-v3"
    assert strategy.requires_htf is True
    assert {"htf_minutes", "atr_period", "atr_multiple", "target_median_multiple"} <= set(specs)
    assert "min_reward_risk" not in specs, "V3 不是 V2 的闸变体"


def test_v3_exposes_account_risk_default_one_percent() -> None:
    strategy = get_strategy("htf_pullback_v3")
    specs = {spec.name: spec for spec in strategy.params}

    assert specs["risk_pct"].default == 1.0, "前端默认每笔风险 1%"
    assert specs["risk_pct"].min == 0.1
    assert specs["risk_pct"].max == 5.0


@pytest.mark.skipif(
    not (_CACHE / "ETHUSDT_5m.parquet").exists(),
    reason="需要本地 ETHUSDT 5m/15m 语料",
)
def test_v3_only_widens_stops_and_sets_profit_condition() -> None:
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
    v1 = get_strategy("htf_pullback")
    v3 = get_strategy("htf_pullback_v3")
    v1_signals = v1.signals(frame, resolve_params(v1, {}), htf=htf)
    v3_signals = v3.signals(frame, resolve_params(v3, {}), htf=htf)

    assert v3_signals.exit_requires_profit is True
    assert np.array_equal(v1_signals.entry_long, v3_signals.entry_long)
    assert np.array_equal(v1_signals.entry_short, v3_signals.entry_short)
    assert np.array_equal(v1_signals.exit_long, v3_signals.exit_long)
    assert np.array_equal(v1_signals.exit_short, v3_signals.exit_short)
    assert v1_signals.barriers is not None
    assert v3_signals.barriers is not None

    close = frame["close"].to_numpy(dtype=np.float64)
    long_idx = np.flatnonzero(v3_signals.entry_long)
    short_idx = np.flatnonzero(v3_signals.entry_short)
    assert np.all(v3_signals.barriers.stop[long_idx] <= v1_signals.barriers.stop[long_idx]), (
        "多头止损只能放宽，不能收紧"
    )
    assert np.all(v3_signals.barriers.stop[short_idx] >= v1_signals.barriers.stop[short_idx]), (
        "空头止损只能放宽，不能收紧"
    )
    assert np.all(v3_signals.barriers.stop[long_idx] < close[long_idx])
    assert np.all(v3_signals.barriers.stop[short_idx] > close[short_idx])


@pytest.mark.skipif(
    not (_CACHE / "ETHUSDT_15m.parquet").exists(),
    reason="需要本地 ETHUSDT 15m/1h 语料",
)
def test_htf_swing_levels_are_finite_after_warmup() -> None:
    instrument = Instrument(symbol="ETHUSDT", market=Market.USDM)
    frame = load_corpus(instrument, "15m").tail(2000).reset_index(drop=True)
    htf = load_corpus(instrument, "1h").tail(2000).reset_index(drop=True)

    lows, highs = htf_swing_levels(frame, htf, atr_period=8, atr_multiple=1.0)

    assert len(lows) == len(frame)
    assert len(highs) == len(frame)
    assert np.isfinite(lows).any(), "预热后应至少有一个已确认 HTF 摆动低"
    assert np.isfinite(highs).any(), "预热后应至少有一个已确认 HTF 摆动高"
