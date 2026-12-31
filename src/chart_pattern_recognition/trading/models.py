"""交易层领域对象：落库事实，不是研究派生对象。

字段口径见 `.memory/02-domain-model.md` 的「L6 交易执行」。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ..core.instruments import Instrument, Market
from .enums import (
    AccountKind,
    AccountStatus,
    CommandAction,
    CommandStatus,
    DesiredState,
    ExitReason,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionStatus,
    RunStatus,
)


def utc_now() -> str:
    """当前 UTC 时间（秒级 ISO 字符串）。"""
    return datetime.now(tz=UTC).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def new_account_id() -> str:
    return _new_id("acct")


def new_run_id() -> str:
    return _new_id("run")


def new_order_id() -> str:
    return _new_id("ord")


def new_fill_id() -> str:
    return _new_id("fill")


def new_position_id() -> str:
    return _new_id("pos")


def new_command_id() -> str:
    return _new_id("cmd")


@dataclass(frozen=True, slots=True)
class Account:
    """交易账户；P0 只有本地模拟账户。"""

    id: str
    kind: AccountKind
    venue: str
    market: Market
    label: str
    status: AccountStatus
    initial_balance: float
    balance: float
    credential_ref: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class StrategyRun:
    """策略运行实例：策略定义 × 账户 × 标的 × 周期。"""

    id: str
    account_id: str
    strategy_id: str
    strategy_version: str
    instrument: Instrument
    interval: str
    params: Mapping[str, float] = field(default_factory=dict[str, float])
    per_order_notional: float = 100.0
    qty_step: float = 0.001
    min_notional: float = 5.0
    fee: float = 0.0005
    slippage: float = 0.0002
    max_bars: int = 50_000
    status: RunStatus = RunStatus.RUNNING
    desired_state: DesiredState = DesiredState.RUNNING
    last_bar_time: int | None = None
    last_error: str | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True, slots=True)
class Order:
    """一次下单事实；paper 立即成交或拒绝。"""

    id: str
    account_id: str
    run_id: str
    position_id: str
    instrument: Instrument
    side: OrderSide
    position_side: PositionSide
    type: OrderType
    quantity: float
    reference_price: float
    status: OrderStatus
    reason: str
    signal_bar_time: int
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Fill:
    """一次成交事实；`price` 已包含滑点。"""

    id: str
    order_id: str
    account_id: str
    run_id: str
    position_id: str
    side: OrderSide
    quantity: float
    price: float
    fee: float
    slippage_cost: float
    realized_pnl: float
    ts: int


@dataclass(frozen=True, slots=True)
class Position:
    """逻辑持仓；P0 每次开仓都是全量开、全量平。"""

    id: str
    account_id: str
    run_id: str
    instrument: Instrument
    position_side: PositionSide
    quantity: float
    entry_price: float
    entry_fee: float
    entry_time: int
    status: PositionStatus
    exit_price: float | None
    exit_time: int | None
    exit_reason: ExitReason | None
    realized_pnl: float
    fees: float
    created_at: str
    updated_at: str

    @property
    def is_open(self) -> bool:
        return self.status is PositionStatus.OPEN

    @property
    def direction(self) -> int:
        return self.position_side.direction

    @property
    def entry_notional(self) -> float:
        return self.entry_price * self.quantity

    def unrealized_pnl(self, mark_price: float) -> float:
        """按最新价计算的浮动盈亏；已平仓返回 0。"""
        if not self.is_open:
            return 0.0
        return self.direction * (mark_price - self.entry_price) * self.quantity


@dataclass(frozen=True, slots=True)
class EquitySnapshot:
    """账户权益快照。"""

    account_id: str
    run_id: str
    ts: int
    balance: float
    margin_used: float
    unrealized: float
    equity: float


@dataclass(frozen=True, slots=True)
class Command:
    """控制面命令。"""

    id: str
    account_id: str | None
    run_id: str | None
    action: CommandAction
    status: CommandStatus
    params: Mapping[str, object]
    result: str | None
    idempotency_key: str | None
    requested_at: str
    started_at: str | None
    finished_at: str | None
    updated_at: str


@dataclass(frozen=True, slots=True)
class RuntimeHeartbeat:
    """运行器心跳；API 用它判断 run 是否在线。"""

    run_id: str
    status: RunStatus
    last_bar_time: int | None
    heartbeat_at: str
    last_error: str | None
