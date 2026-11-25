"""L6 closed-bar 交易运行时：回放、执行意图对账、命令与心跳。

P0 的执行口径：每个已收盘 bar 用完整可用历史重跑
`strategy.signals + engine.run_backtest`，取最后一根的目标持仓状态作为意图。
这样 paper 与回测共用同一信号函数与出场状态机，不存在第二套实现。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from pandas import DataFrame

from ..instruments import Instrument
from ..intervals import interval_seconds
from ..strategy.contracts import (
    CostModel,
    ExitKind,
    OpenPosition,
    Strategy,
    StrategyTrade,
)
from ..strategy.engine import run_backtest
from ..strategy.errors import InvalidParamsError, UnknownStrategyError
from ..strategy.registry import get_strategy
from .enums import (
    CommandAction,
    CommandStatus,
    DesiredState,
    ExitReason,
    PositionSide,
    RunStatus,
)
from .errors import (
    TradingConflict,
    TradingNotFound,
    TradingValidationError,
)
from .ledger import TradingLedger
from .models import Command, Position, StrategyRun
from .paper import AccountEquity, PaperBroker

logger = logging.getLogger(__name__)

_REQUIRED_COLUMNS = ("time", "open", "high", "low", "close", "volume")
_DEFAULT_MIN_BARS = 60
_DEFAULT_POLL_SECONDS = 2.0
_MAX_FAILURES = 3


class MarketDataFeed(Protocol):
    """交易运行时只依赖这一条行情接缝；测试用静态 DataFrame 替身。"""

    def closed_bars(
        self, instrument: Instrument, interval: str, limit: int
    ) -> DataFrame: ...


@dataclass(frozen=True, slots=True)
class RunEvaluation:
    """一次 bar 评估的结果；用于日志、测试与 API 回显。"""

    run_id: str
    last_bar_time: int
    actions: tuple[str, ...]
    warnings: tuple[str, ...]
    position: Position | None
    equity: AccountEquity


class TradingRuntime:
    """单进程交易运行时；账本唯一写者。"""

    def __init__(
        self,
        ledger: TradingLedger,
        *,
        feed: MarketDataFeed,
        broker: PaperBroker | None = None,
        strategy_resolver: Callable[[str], Strategy] = get_strategy,
        clock: Callable[[], int] | None = None,
        min_bars: int = _DEFAULT_MIN_BARS,
        poll_seconds: float = _DEFAULT_POLL_SECONDS,
    ) -> None:
        self._ledger = ledger
        self._feed = feed
        self._broker = broker if broker is not None else PaperBroker(ledger)
        self._strategy_resolver = strategy_resolver
        self._clock = clock if clock is not None else (lambda: int(time.time()))
        self._min_bars = min_bars
        self._poll_seconds = poll_seconds
        self._failures: dict[str, int] = {}

    def startup(self) -> None:
        """恢复运行意图；上次进程遗留的 running 命令标记失败。"""
        self._ledger.reset_stale_commands()
        for run in self._ledger.list_runs(
            statuses=(RunStatus.RUNNING, RunStatus.PAUSED)
        ):
            if run.status is RunStatus.RUNNING and run.desired_state is DesiredState.PAUSED:
                self._ledger.update_run_state(run.id, status=RunStatus.PAUSED)
            elif run.status is RunStatus.PAUSED and run.desired_state is DesiredState.RUNNING:
                self._ledger.update_run_state(run.id, status=RunStatus.RUNNING)

    def tick(self, *, now: int | None = None) -> None:
        """一轮：执行命令，然后评估所有 running run。"""
        current = now if now is not None else self._clock()
        for command in self._ledger.claim_pending_commands(limit=20):
            self.execute_command(command)

        for run in self._ledger.list_runs(statuses=(RunStatus.RUNNING,)):
            try:
                self.evaluate_run(run, current)
            except Exception as exc:  # noqa: BLE001 - 单 run 失败不得终止进程
                self._handle_failure(run, exc)

        for run in self._ledger.list_runs(
            statuses=(RunStatus.RUNNING, RunStatus.PAUSED)
        ):
            fresh = self._ledger.get_run(run.id)
            if fresh is None:
                continue
            self._ledger.upsert_heartbeat(
                run_id=fresh.id,
                status=fresh.status,
                last_bar_time=fresh.last_bar_time,
                last_error=fresh.last_error,
            )

    def evaluate_run(self, run: StrategyRun, now: int) -> RunEvaluation | None:
        """读取行情并推进一根 bar；同一 bar 幂等跳过。"""
        frame = self._feed.closed_bars(run.instrument, run.interval, run.max_bars)
        self._validate_frame(frame)
        if len(frame) < self._min_bars:
            raise TradingValidationError(
                "INSUFFICIENT_HISTORY",
                f"{run.instrument.key} {run.interval} 只有 {len(frame)} 根，"
                f"至少需要 {self._min_bars} 根",
            )
        last_time = int(frame["time"].iloc[-1])
        step = interval_seconds(run.interval)
        if last_time + step > now:
            return None
        if run.last_bar_time is not None and last_time <= run.last_bar_time:
            return None

        evaluation = self.step_run(run, frame)
        self._ledger.update_run_state(
            run.id, last_bar_time=last_time, last_error=""
        )
        self._failures.pop(run.id, None)
        return evaluation

    def step_run(self, run: StrategyRun, frame: DataFrame) -> RunEvaluation:
        """对给定已收盘窗口执行一次回放；不做 `last_bar_time` 推进。"""
        self._validate_frame(frame)
        strategy = self._strategy_resolver(run.strategy_id)
        if strategy.requires_htf:
            raise TradingValidationError(
                "HTF_UNSUPPORTED", f"P0 不支持需要上位周期的策略：{strategy.id}"
            )

        signals = strategy.signals(frame, dict(run.params))
        outcome = run_backtest(
            frame,
            signals,
            run.instrument,
            cost=CostModel(fee=run.fee, slippage=run.slippage),
        )
        last_index = len(frame) - 1
        last_time = int(frame["time"].iloc[last_index])
        last_close = float(frame["close"].iloc[last_index])

        actions: list[str] = []
        warnings: list[str] = []
        current = self._ledger.get_open_position(run.account_id, run.instrument)
        if current is not None and current.run_id != run.id:
            raise TradingConflict(
                "POSITION_SCOPE_MISMATCH",
                f"账户 {run.account_id} 的 {run.instrument.key} 持仓不属于该运行",
            )

        exit_trade = _find_exit_trade(outcome.trades, last_index)
        new_entry = _find_new_entry(outcome.open_positions, last_index)
        still_open = _find_still_open(outcome.open_positions, current)

        if current is not None:
            close_reason: ExitReason | None = None
            close_price = last_close
            if (
                exit_trade is not None
                and exit_trade.direction == current.direction
                and exit_trade.entry_time == current.entry_time
            ):
                close_reason = ExitReason.from_exit_kind(exit_trade.exit_kind)
                close_price = exit_trade.exit_price
            elif still_open is None:
                close_reason = ExitReason.RECONCILE
                close_price = last_close
            if close_reason is not None:
                result = self._broker.close_position(
                    run=run,
                    position=current,
                    reference_price=close_price,
                    signal_bar_time=last_time,
                    exit_reason=close_reason,
                )
                if result.accepted:
                    actions.append(
                        f"close {current.position_side.value} @ {close_price:.6f} ({close_reason.value})"
                    )
                    current = None
                else:
                    warnings.append(f"close rejected: {result.reason}")

        if current is None and new_entry is not None:
            result = self._broker.open_position(
                run=run,
                position_side=PositionSide.from_direction(new_entry.direction),
                reference_price=new_entry.entry_price,
                signal_bar_time=new_entry.entry_time,
            )
            if result.accepted:
                actions.append(
                    f"open {PositionSide.from_direction(new_entry.direction).value} "
                    f"@ {new_entry.entry_price:.6f}"
                )
                current = result.position
            else:
                warnings.append(f"open rejected: {result.reason}")

        older_open = next(
            (
                position
                for position in outcome.open_positions
                if position.entry_index < last_index
            ),
            None,
        )
        if current is None and older_open is not None and new_entry is None:
            warnings.append(
                f"missed entry {older_open.direction} @ {older_open.entry_time}；"
                "等待下一次开仓信号"
            )

        equity = self._broker.equity(
            account_id=run.account_id,
            mark_prices={run.instrument.key: last_close},
        )
        self._ledger.append_equity(
            account_id=run.account_id,
            run_id=run.id,
            ts=last_time,
            balance=equity.balance,
            margin_used=equity.margin_used,
            unrealized=equity.unrealized,
            equity=equity.equity,
        )
        if current is not None:
            current = self._ledger.get_position(current.id)
        return RunEvaluation(
            run_id=run.id,
            last_bar_time=last_time,
            actions=tuple(actions),
            warnings=tuple(warnings),
            position=current,
            equity=equity,
        )

    def execute_command(self, command: Command) -> None:
        """执行一条已认领命令；失败写 failed，不抛给调用方。"""
        try:
            result = self._dispatch_command(command)
        except Exception as exc:
            logger.exception("交易命令执行失败: %s", command.id)
            self._ledger.finish_command(
                command.id,
                status=CommandStatus.FAILED,
                result=f"{type(exc).__name__}: {exc}",
            )
            return
        self._ledger.finish_command(
            command.id, status=CommandStatus.SUCCEEDED, result=result
        )

    def run_forever(self, *, stop: Callable[[], bool] | None = None) -> None:
        """阻塞循环；CLI 用 KeyboardInterrupt 或 stop 回调退出。"""
        self.startup()
        while stop is None or not stop():
            self.tick()
            time.sleep(self._poll_seconds)

    def _dispatch_command(self, command: Command) -> str:
        if command.action is CommandAction.PAUSE:
            run = self._require_run(command.run_id)
            self._ledger.update_run_state(
                run.id, status=RunStatus.PAUSED, desired_state=DesiredState.PAUSED
            )
            return f"paused {run.id}"
        if command.action is CommandAction.RESUME:
            run = self._require_run(command.run_id)
            self._ledger.update_run_state(
                run.id,
                status=RunStatus.RUNNING,
                desired_state=DesiredState.RUNNING,
                last_error="",
            )
            self._failures.pop(run.id, None)
            return f"resumed {run.id}"
        if command.action is CommandAction.CLOSE_ALL:
            run = self._require_run(command.run_id)
            message = self._close_run(run, ExitReason.COMMAND)
            self._ledger.update_run_state(
                run.id, status=RunStatus.PAUSED, desired_state=DesiredState.PAUSED
            )
            return message
        if command.action is CommandAction.KILL_SWITCH:
            return self._kill_switch(command)
        raise TradingValidationError(
            "COMMAND_UNSUPPORTED", f"未知命令：{command.action.value}"
        )

    def _kill_switch(self, command: Command) -> str:
        if command.run_id is not None:
            run = self._require_run(command.run_id)
            message = self._close_run(run, ExitReason.COMMAND)
            self._ledger.update_run_state(
                run.id, status=RunStatus.PAUSED, desired_state=DesiredState.PAUSED
            )
            return message
        if command.account_id is None:
            raise TradingValidationError(
                "COMMAND_SCOPE_MISSING", "kill_switch 需要 account_id 或 run_id"
            )
        positions = self._ledger.list_positions(
            account_id=command.account_id, open_only=True, limit=10_000
        )
        messages: list[str] = []
        for position in positions:
            run = self._ledger.get_run(position.run_id)
            if run is None:
                messages.append(f"skip {position.id}: run missing")
                continue
            messages.append(self._close_run(run, ExitReason.COMMAND))
        for run in self._ledger.list_runs(
            account_id=command.account_id,
            statuses=(RunStatus.RUNNING, RunStatus.PAUSED),
        ):
            self._ledger.update_run_state(
                run.id, status=RunStatus.PAUSED, desired_state=DesiredState.PAUSED
            )
        return "; ".join(messages) if messages else "no open positions"

    def _close_run(self, run: StrategyRun, reason: ExitReason) -> str:
        position = self._ledger.get_open_position(run.account_id, run.instrument)
        if position is None:
            return "no open position"
        frame = self._feed.closed_bars(run.instrument, run.interval, run.max_bars)
        self._validate_frame(frame)
        if frame.empty:
            raise TradingValidationError(
                "MARKET_DATA_UNAVAILABLE", f"{run.instrument.key} 没有可用行情"
            )
        last_time = int(frame["time"].iloc[-1])
        last_close = float(frame["close"].iloc[-1])
        result = self._broker.close_position(
            run=run,
            position=position,
            reference_price=last_close,
            signal_bar_time=last_time,
            exit_reason=reason,
        )
        if not result.accepted:
            raise TradingConflict("CLOSE_REJECTED", f"平仓被拒：{result.reason}")
        equity = self._broker.equity(
            account_id=run.account_id,
            mark_prices={run.instrument.key: last_close},
        )
        self._ledger.append_equity(
            account_id=run.account_id,
            run_id=run.id,
            ts=last_time,
            balance=equity.balance,
            margin_used=equity.margin_used,
            unrealized=equity.unrealized,
            equity=equity.equity,
        )
        return f"closed {position.quantity} @ {last_close:.6f} ({reason.value})"

    def _handle_failure(self, run: StrategyRun, exc: Exception) -> None:
        permanent = isinstance(exc, (UnknownStrategyError, InvalidParamsError)) or (
            isinstance(exc, TradingValidationError)
            and exc.code in {"HTF_UNSUPPORTED", "STRATEGY_NOT_FOUND"}
        )
        failures = self._failures.get(run.id, 0) + 1
        self._failures[run.id] = failures
        message = f"{type(exc).__name__}: {exc}"
        status = (
            RunStatus.ERROR
            if permanent or failures >= _MAX_FAILURES
            else run.status
        )
        self._ledger.update_run_state(run.id, status=status, last_error=message)
        self._ledger.upsert_heartbeat(
            run_id=run.id,
            status=status,
            last_bar_time=run.last_bar_time,
            last_error=message,
        )
        logger.warning("交易 run 评估失败 %s (%s): %s", run.id, failures, message)

    def _require_run(self, run_id: str | None) -> StrategyRun:
        if run_id is None:
            raise TradingValidationError("RUN_ID_MISSING", "命令缺少 run_id")
        run = self._ledger.get_run(run_id)
        if run is None:
            raise TradingNotFound("RUN_NOT_FOUND", f"运行不存在：{run_id}")
        return run

    @staticmethod
    def _validate_frame(frame: DataFrame) -> None:
        missing = [name for name in _REQUIRED_COLUMNS if name not in frame.columns]
        if missing:
            raise TradingValidationError(
                "FRAME_INVALID", f"行情缺少字段：{', '.join(missing)}"
            )
        if frame.empty:
            raise TradingValidationError("FRAME_EMPTY", "行情为空")
        times = frame["time"].to_numpy(dtype=np.int64)
        if len(times) > 1 and not bool(np.all(np.diff(times) > 0)):
            raise TradingValidationError("FRAME_INVALID", "行情时间必须严格递增")


def _find_exit_trade(
    trades: tuple[StrategyTrade, ...], last_index: int
) -> StrategyTrade | None:
    for trade in reversed(trades):
        if trade.exit_index == last_index and trade.exit_kind is not ExitKind.OPEN:
            return trade
    return None


def _find_new_entry(
    positions: tuple[OpenPosition, ...], last_index: int
) -> OpenPosition | None:
    for position in positions:
        if position.entry_index == last_index:
            return position
    return None


def _find_still_open(
    positions: tuple[OpenPosition, ...], current: Position | None
) -> OpenPosition | None:
    if current is None:
        return None
    for position in positions:
        if (
            position.direction == current.direction
            and position.entry_time == current.entry_time
        ):
            return position
    return None
