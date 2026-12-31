"""交易 API 传输对象；只做 DTO，不承载业务逻辑。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ..core.instruments import Market
from ..trading.enums import (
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


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateAccountRequest(_Request):
    label: str = Field(min_length=1, max_length=64)
    initial_balance: float = Field(gt=0.0)
    kind: AccountKind = AccountKind.PAPER
    market: Market = Market.USDM


class CreateRunRequest(_Request):
    account_id: str = Field(min_length=1)
    strategy_id: str = Field(min_length=1)
    symbol: str = Field(min_length=5, max_length=20)
    interval: str = Field(default="1h")
    market: Market = Market.USDM
    params: dict[str, float] = Field(default_factory=dict[str, float])
    per_order_notional: float = Field(default=100.0, gt=0.0)
    qty_step: float = Field(default=0.001, gt=0.0)
    min_notional: float = Field(default=5.0, gt=0.0)
    fee: float = Field(default=0.0005, ge=0.0, lt=0.1)
    slippage: float = Field(default=0.0002, ge=0.0, lt=0.1)
    max_bars: int = Field(default=50_000, ge=60)


class SubmitCommandRequest(_Request):
    action: CommandAction
    idempotency_key: str | None = Field(default=None, max_length=128)


class KillSwitchRequest(_Request):
    idempotency_key: str | None = Field(default=None, max_length=128)


class AccountDTO(BaseModel):
    id: str
    kind: AccountKind
    venue: str
    market: Market
    label: str
    status: AccountStatus
    initial_balance: float
    balance: float
    available: float
    margin_used: float
    equity: float
    created_at: str
    updated_at: str


class AccountListResponse(BaseModel):
    accounts: list[AccountDTO]


class RunDTO(BaseModel):
    id: str
    account_id: str
    strategy_id: str
    strategy_version: str
    market: Market
    symbol: str
    interval: str
    params: dict[str, float]
    per_order_notional: float
    qty_step: float
    min_notional: float
    fee: float
    slippage: float
    max_bars: int
    status: RunStatus
    desired_state: DesiredState
    last_bar_time: int | None
    last_error: str | None
    online: bool
    created_at: str
    updated_at: str


class RunListResponse(BaseModel):
    runs: list[RunDTO]


class PositionDTO(BaseModel):
    id: str
    account_id: str
    run_id: str
    market: Market
    symbol: str
    position_side: PositionSide
    quantity: float
    entry_price: float
    entry_time: int
    status: PositionStatus
    exit_price: float | None
    exit_time: int | None
    exit_reason: ExitReason | None
    realized_pnl: float
    fees: float
    unrealized: float | None
    created_at: str
    updated_at: str


class PositionListResponse(BaseModel):
    positions: list[PositionDTO]


class OrderDTO(BaseModel):
    id: str
    account_id: str
    run_id: str
    market: Market
    symbol: str
    side: OrderSide
    position_side: PositionSide
    type: OrderType
    quantity: float
    reference_price: float
    status: OrderStatus
    reason: str
    signal_bar_time: int
    created_at: str


class OrderListResponse(BaseModel):
    orders: list[OrderDTO]


class EquityPointDTO(BaseModel):
    ts: int
    balance: float
    margin_used: float
    unrealized: float
    equity: float


class EquityResponse(BaseModel):
    account_id: str
    run_id: str | None
    points: list[EquityPointDTO]


class CommandDTO(BaseModel):
    id: str
    account_id: str | None
    run_id: str | None
    action: CommandAction
    status: CommandStatus
    result: str | None
    idempotency_key: str | None
    requested_at: str
    started_at: str | None
    finished_at: str | None


class CommandListResponse(BaseModel):
    commands: list[CommandDTO]


class TradingOverviewResponse(BaseModel):
    accounts: list[AccountDTO]
    runs: list[RunDTO]
    positions: list[PositionDTO]
    recent_orders: list[OrderDTO]
    recent_commands: list[CommandDTO]
    online_runs: int
    server_time: str


class TradingHealthResponse(BaseModel):
    db_exists: bool
    online_runs: int
    server_time: str
