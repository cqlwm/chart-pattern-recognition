"""L4.10 逐根回放的 API 传输对象。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.instruments import Market
from ..replay import ReplayMode
from ..strategy.contracts import DEFAULT_COST, ExitKind
from .overview_schemas import MarketSnapshotDTO


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReplaySessionRequest(_Request):
    """创建回放会话。

    - `mode`：`manual` 手动交易 / `strategy` 策略自动推进（需 `strategy_id`）；
    - `start` / `end`：UTC 秒闭区间，用来把回放窗口钉在图表已加载的范围上；
      都不给时取最近 `bars` 根；
    - `account_notional`：策略成交固定 1 单位名义，按它换算成 U。
    """

    symbol: str
    market: Market
    interval: str
    mode: ReplayMode
    strategy_id: str | None = None
    params: dict[str, float] = Field(default_factory=dict)
    account_notional: float = Field(default=10_000.0, gt=0.0)
    bars: int = Field(default=5000, ge=50, le=20_000)
    start: int | None = None
    end: int | None = None
    fee: float = Field(default=DEFAULT_COST.fee, ge=0.0, le=0.1)
    slippage: float = Field(default=DEFAULT_COST.slippage, ge=0.0, le=0.1)


class ReplaySessionResponse(BaseModel):
    session_id: str
    symbol: str
    market: Market
    interval: str
    mode: ReplayMode
    strategy_id: str | None
    account_notional: float
    length: int
    first_time: int
    last_time: int


class ReplayManualAction(_Request):
    """手动动作；`open_*` 需要 `notional`（U），`set_*` 必须显式给出 `price`（null 撤销）。"""

    type: Literal[
        "open_long",
        "open_short",
        "close_long",
        "close_short",
        "close_all",
        "set_stop",
        "set_target",
    ]
    notional: float | None = None
    stop: float | None = None
    target: float | None = None
    price: float | None = None


class ReplayStepRequest(_Request):
    """推进：给 `index` 则前进到该根（不能回退）；否则推进一根并应用 `manual`。"""

    session_id: str
    index: int | None = Field(default=None, ge=0)
    manual: list[ReplayManualAction] = Field(default_factory=list[ReplayManualAction])


class ReplayPositionDTO(BaseModel):
    direction: int
    entry_index: int
    entry_time: int
    entry_price: float
    notional: float
    stop: float | None
    target: float | None
    pnl: float
    pnl_pct: float


class ReplayFillDTO(BaseModel):
    direction: int
    entry_index: int
    entry_time: int
    exit_index: int
    exit_time: int
    entry_price: float
    exit_price: float
    pnl: float
    exit_kind: ExitKind


class ReplayAccountDTO(BaseModel):
    index: int
    realized: float
    unrealized: float
    equity: float
    positions: list[ReplayPositionDTO]
    opened: list[ReplayPositionDTO]
    closed: list[ReplayFillDTO]


class ReplayFrameResponse(BaseModel):
    """一帧 = 这一根收盘时能看到的市场 + 此时账户状态。"""

    session_id: str
    index: int
    time: int
    finished: bool
    snapshot: MarketSnapshotDTO
    account: ReplayAccountDTO
