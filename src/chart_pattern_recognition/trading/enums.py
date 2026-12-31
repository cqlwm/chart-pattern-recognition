"""交易层枚举：账户、运行、订单、持仓、命令与出场原因。

所有落库字段使用枚举值；禁止在仓储与运行时里散布裸字符串。
"""

from __future__ import annotations

from enum import StrEnum

from ..strategy.contracts import ExitKind


class AccountKind(StrEnum):
    """账户类型；P0 只接受 PAPER。"""

    PAPER = "paper"
    TESTNET = "testnet"
    LIVE = "live"


class AccountStatus(StrEnum):
    """账户状态。"""

    ACTIVE = "active"
    ARCHIVED = "archived"


class RunStatus(StrEnum):
    """策略运行状态。"""

    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"

    @property
    def is_active(self) -> bool:
        """运行或暂停中的 run 占用账户标的名额。"""
        return self in (RunStatus.RUNNING, RunStatus.PAUSED)


class DesiredState(StrEnum):
    """重启后期望恢复的运行状态。"""

    RUNNING = "running"
    PAUSED = "paused"


class OrderSide(StrEnum):
    """下单方向。"""

    BUY = "buy"
    SELL = "sell"


class PositionSide(StrEnum):
    """持仓方向。"""

    LONG = "long"
    SHORT = "short"

    @property
    def direction(self) -> int:
        return 1 if self is PositionSide.LONG else -1

    def open_side(self) -> OrderSide:
        """开仓方向。"""
        return OrderSide.BUY if self is PositionSide.LONG else OrderSide.SELL

    def close_side(self) -> OrderSide:
        """平仓方向。"""
        return OrderSide.SELL if self is PositionSide.LONG else OrderSide.BUY

    @classmethod
    def from_direction(cls, direction: int) -> PositionSide:
        if direction == 1:
            return cls.LONG
        if direction == -1:
            return cls.SHORT
        raise ValueError(f"未知持仓方向：{direction}")


class OrderType(StrEnum):
    """订单类型；P0 只产生市价单。"""

    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(StrEnum):
    """订单状态；paper 立即成交或拒绝。"""

    FILLED = "filled"
    REJECTED = "rejected"
    CANCELED = "canceled"


class PositionStatus(StrEnum):
    """持仓状态。"""

    OPEN = "open"
    CLOSED = "closed"


class ExitReason(StrEnum):
    """平仓原因。"""

    SIGNAL = "signal"
    STOP = "stop"
    TARGET = "target"
    TIMEOUT = "timeout"
    REVERSE = "reverse"
    COMMAND = "command"
    RECONCILE = "reconcile"

    @classmethod
    def from_exit_kind(cls, kind: ExitKind) -> ExitReason:
        """把回测出场原因映射为账本出场原因；`OPEN` 不是真实出场。"""
        mapping = {
            ExitKind.SIGNAL: cls.SIGNAL,
            ExitKind.STOP: cls.STOP,
            ExitKind.TARGET: cls.TARGET,
            ExitKind.TIMEOUT: cls.TIMEOUT,
            ExitKind.REVERSE: cls.REVERSE,
        }
        reason = mapping.get(kind)
        if reason is None:
            raise ValueError(f"ExitKind.{kind.value} 不是可记账的平仓原因")
        return reason


class CommandAction(StrEnum):
    """控制面动作。"""

    PAUSE = "pause"
    RESUME = "resume"
    CLOSE_ALL = "close_all"
    KILL_SWITCH = "kill_switch"


class CommandStatus(StrEnum):
    """命令状态机：pending → running → succeeded | failed。"""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

    @property
    def is_finished(self) -> bool:
        return self in (CommandStatus.SUCCEEDED, CommandStatus.FAILED)
