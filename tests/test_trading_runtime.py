"""L6 交易运行时：closed-bar 回放、与回测一致性、命令与幂等。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
from pandas import DataFrame

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.strategy.contracts import (
    Barriers,
    ExitKind,
    ExitMode,
    Lifecycle,
    ParamSpec,
    SignalFrame,
)
from chart_pattern_recognition.trading.enums import (
    AccountKind,
    CommandAction,
    ExitReason,
    RunStatus,
)
from chart_pattern_recognition.trading.ledger import TradingLedger
from chart_pattern_recognition.trading.models import StrategyRun
from chart_pattern_recognition.trading.runtime import TradingRuntime

_INSTRUMENT = Instrument(Market.USDM, "BTCUSDT")
_INTERVAL = "1h"
_STEP = 3600
_BASE_TIME = 1_760_000_000


def _frame(closes: list[float]) -> DataFrame:
    close = np.array(closes, dtype=np.float64)
    return DataFrame(
        {
            "time": np.array([_BASE_TIME + i * _STEP for i in range(len(close))], dtype=np.int64),
            "open": close - 0.1,
            "high": close + 0.2,
            "low": close - 0.2,
            "close": close,
            "volume": np.full(len(close), 10.0),
        }
    )


@dataclass(slots=True)
class _TestStrategy:
    """测试策略：在固定下标产出入场/出场与屏障。"""

    id: str = "test_strategy"
    name: str = "测试策略"
    description: str = "固定下标信号"
    version: str = "1"
    family: str = "test"
    hypothesis_id: str = "test"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = (_INTERVAL,)
    params: tuple[ParamSpec, ...] = ()
    requires_htf: bool = False
    exit_mode: ExitMode = ExitMode.HYBRID
    long_entry: int = 5
    short_entry: int | None = None
    exit_long: int | None = None
    stop_offset: float = 2.0
    target_offset: float = 4.0

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del params, htf
        n = len(frame)
        entry_long = np.zeros(n, dtype=np.bool_)
        entry_short = np.zeros(n, dtype=np.bool_)
        exit_long = np.zeros(n, dtype=np.bool_)
        exit_short = np.zeros(n, dtype=np.bool_)
        stop = np.full(n, np.nan, dtype=np.float64)
        target = np.full(n, np.nan, dtype=np.float64)
        deadline = np.full(n, -1, dtype=np.int64)

        if n > self.long_entry:
            entry_long[self.long_entry] = True
            price = float(frame["close"].iloc[self.long_entry])
            stop[self.long_entry] = price - self.stop_offset
            target[self.long_entry] = price + self.target_offset
        if self.short_entry is not None and n > self.short_entry:
            entry_short[self.short_entry] = True
            price = float(frame["close"].iloc[self.short_entry])
            stop[self.short_entry] = price + self.stop_offset
            target[self.short_entry] = price - self.target_offset
        if self.exit_long is not None and n > self.exit_long:
            exit_long[self.exit_long] = True

        return SignalFrame(
            entry_long=entry_long,
            entry_short=entry_short,
            exit_long=exit_long,
            exit_short=exit_short,
            barriers=Barriers(stop=stop, target=target, deadline=deadline),
        )


class _StaticFeed:
    def __init__(self, frame: DataFrame) -> None:
        self._frame = frame

    def closed_bars(
        self, instrument: Instrument, interval: str, limit: int
    ) -> DataFrame:
        del instrument, interval
        return self._frame.tail(limit).reset_index(drop=True)


def _setup(
    tmp_path: Path,
    *,
    strategy: _TestStrategy,
    frame: DataFrame,
    min_bars: int = 2,
    balance: float = 10_000.0,
) -> tuple[TradingLedger, TradingRuntime, StrategyRun, _TestStrategy]:
    ledger = TradingLedger(tmp_path / "trading.db")
    account = ledger.create_account(
        label="paper-a", initial_balance=balance, kind=AccountKind.PAPER
    )
    run = ledger.create_run(
        account_id=account.id,
        strategy_id=strategy.id,
        strategy_version=strategy.version,
        instrument=_INSTRUMENT,
        interval=_INTERVAL,
        params={},
        per_order_notional=100.0,
        qty_step=0.001,
        min_notional=5.0,
        fee=0.0005,
        slippage=0.0002,
        max_bars=10_000,
    )
    runtime = TradingRuntime(
        ledger,
        feed=_StaticFeed(frame),
        strategy_resolver=lambda _strategy_id: strategy,
        min_bars=min_bars,
    )
    return ledger, runtime, run, strategy


def _trend_frame(n: int = 30, *, start: float = 100.0, step: float = 0.5) -> DataFrame:
    return _frame([start + i * step for i in range(n)])


def test_replay_parity_with_backtest_target_exit(tmp_path: Path) -> None:
    strategy = _TestStrategy(exit_long=20)
    frame = _trend_frame()
    ledger, runtime, run, _ = _setup(tmp_path, strategy=strategy, frame=frame)

    from chart_pattern_recognition.strategy.engine import run_backtest

    full_signals = strategy.signals(frame, {})
    expected = run_backtest(frame, full_signals, _INSTRUMENT)
    assert len(expected.trades) == 1
    trade = expected.trades[0]
    assert trade.exit_kind is ExitKind.TARGET

    for i in range(len(frame)):
        runtime.step_run(run, frame.iloc[: i + 1].reset_index(drop=True))

    positions = ledger.list_positions(run_id=run.id)
    assert len(positions) == 1
    closed = positions[0]
    assert closed.exit_reason is ExitReason.TARGET
    assert closed.entry_time == trade.entry_time
    assert closed.exit_time == trade.exit_time
    assert closed.entry_price == pytest.approx(trade.entry_price * 1.0002)
    assert closed.exit_price == pytest.approx(trade.exit_price * 0.9998)

    orders = [order for order in ledger.list_orders(run_id=run.id)]
    assert len(orders) == 2
    reference = {order.reason: order.reference_price for order in orders}
    assert reference["open"] == pytest.approx(trade.entry_price)
    assert reference["target"] == pytest.approx(trade.exit_price)
    ledger.close()


def test_replay_parity_with_backtest_stop_exit(tmp_path: Path) -> None:
    strategy = _TestStrategy(stop_offset=0.5, target_offset=10.0, exit_long=None)
    closes = [100.0, 100.5, 101.0, 101.5, 102.0, 102.5, 102.2, 101.8, 101.5, 101.0, 100.8]
    frame = _frame(closes)
    ledger, runtime, run, _ = _setup(tmp_path, strategy=strategy, frame=frame)

    for i in range(len(frame)):
        runtime.step_run(run, frame.iloc[: i + 1].reset_index(drop=True))

    positions = ledger.list_positions(run_id=run.id)
    assert len(positions) == 1
    assert positions[0].exit_reason is ExitReason.STOP
    assert positions[0].exit_price == pytest.approx(102.0 * 0.9998)
    ledger.close()


def test_replay_reverse_closes_and_opens_opposite(tmp_path: Path) -> None:
    strategy = _TestStrategy(
        short_entry=10,
        exit_long=None,
        stop_offset=1_000_000.0,
        target_offset=1_000_000.0,
    )
    frame = _trend_frame()
    ledger, runtime, run, _ = _setup(tmp_path, strategy=strategy, frame=frame)

    for i in range(len(frame)):
        runtime.step_run(run, frame.iloc[: i + 1].reset_index(drop=True))

    positions = ledger.list_positions(run_id=run.id)
    assert len(positions) == 2
    closed = [p for p in positions if not p.is_open]
    opened = [p for p in positions if p.is_open]
    assert len(closed) == 1
    assert len(opened) == 1
    assert closed[0].exit_reason is ExitReason.REVERSE
    assert opened[0].entry_time == closed[0].exit_time
    ledger.close()


def test_tick_is_idempotent_for_same_bar(tmp_path: Path) -> None:
    strategy = _TestStrategy(exit_long=None, stop_offset=50.0, target_offset=100.0)
    full = _trend_frame()
    entry_frame = full.iloc[:6].reset_index(drop=True)
    ledger, runtime, run, _ = _setup(tmp_path, strategy=strategy, frame=entry_frame)
    runtime.startup()
    now = int(entry_frame["time"].iloc[-1]) + _STEP + 1

    runtime.tick(now=now)
    first_orders = ledger.list_orders(run_id=run.id)
    runtime.tick(now=now)
    second_orders = ledger.list_orders(run_id=run.id)

    assert len(first_orders) == 1
    assert len(second_orders) == 1
    stored = ledger.get_run(run.id)
    assert stored is not None
    assert stored.last_bar_time == int(entry_frame["time"].iloc[-1])
    ledger.close()


def test_pause_and_resume_commands(tmp_path: Path) -> None:
    strategy = _TestStrategy(exit_long=None, stop_offset=50.0, target_offset=100.0)
    frame = _trend_frame().iloc[:6].reset_index(drop=True)
    ledger, runtime, run, _ = _setup(tmp_path, strategy=strategy, frame=frame)
    runtime.startup()
    now = int(frame["time"].iloc[-1]) + _STEP + 1

    ledger.submit_command(
        account_id=run.account_id, run_id=run.id, action=CommandAction.PAUSE
    )
    runtime.tick(now=now)
    paused = ledger.get_run(run.id)
    assert paused is not None
    assert paused.status is RunStatus.PAUSED

    ledger.submit_command(
        account_id=run.account_id, run_id=run.id, action=CommandAction.RESUME
    )
    runtime.tick(now=now)
    resumed = ledger.get_run(run.id)
    assert resumed is not None
    assert resumed.status is RunStatus.RUNNING
    ledger.close()


def test_close_all_command_closes_position_and_pauses(tmp_path: Path) -> None:
    strategy = _TestStrategy(exit_long=None, stop_offset=50.0, target_offset=100.0)
    frame = _trend_frame().iloc[:6].reset_index(drop=True)
    ledger, runtime, run, _ = _setup(tmp_path, strategy=strategy, frame=frame)
    runtime.startup()
    now = int(frame["time"].iloc[-1]) + _STEP + 1
    runtime.tick(now=now)
    assert ledger.get_open_position(run.account_id, _INSTRUMENT) is not None

    ledger.submit_command(
        account_id=run.account_id, run_id=run.id, action=CommandAction.CLOSE_ALL
    )
    runtime.tick(now=now)

    assert ledger.get_open_position(run.account_id, _INSTRUMENT) is None
    closed = ledger.list_positions(run_id=run.id)[0]
    assert closed.exit_reason is ExitReason.COMMAND
    stored = ledger.get_run(run.id)
    assert stored is not None
    assert stored.status is RunStatus.PAUSED
    ledger.close()


def test_insufficient_history_marks_error_after_three_failures(tmp_path: Path) -> None:
    strategy = _TestStrategy()
    frame = _trend_frame(10)
    ledger, runtime, run, _ = _setup(
        tmp_path, strategy=strategy, frame=frame, min_bars=60
    )
    runtime.startup()
    now = int(frame["time"].iloc[-1]) + _STEP + 1

    runtime.tick(now=now)
    runtime.tick(now=now)
    runtime.tick(now=now)

    stored = ledger.get_run(run.id)
    assert stored is not None
    assert stored.status is RunStatus.ERROR
    assert stored.last_error is not None
    assert ledger.list_orders(run_id=run.id) == []
    ledger.close()
