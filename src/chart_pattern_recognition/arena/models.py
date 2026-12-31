"""竞技场领域对象：落库事实与演示数据集。

字段口径见 `.memory/58-game-arena.md` 与 `.memory/02-domain-model.md` 的 L7 章节。
时间戳统一 UTC epoch 秒。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from ..trading.enums import OrderSide, OrderType, PositionSide
from .enums import (
    AgentStatus,
    ArenaDataMode,
    ArenaExitReason,
    ArenaOrderStatus,
    DecisionAction,
    EventKind,
    LeaderboardPeriod,
    ReviewPeriod,
    WorkJob,
    WorkRequestStatus,
)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def new_order_id() -> str:
    return _new_id("ord")


def new_trade_id() -> str:
    return _new_id("trade")


def new_decision_id() -> str:
    return _new_id("dec")


def new_review_id() -> str:
    return _new_id("rev")


def new_work_request_id() -> str:
    return _new_id("work")


@dataclass(frozen=True, slots=True)
class MarketBar:
    """一根已收盘 1m K 线；`ts` 为 bar 开盘时间（UTC 秒）。"""

    symbol: str
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(frozen=True, slots=True)
class ArenaState:
    """live 游戏库运行状态；`data_mode` 区分演示与实盘。"""

    data_mode: ArenaDataMode
    world_time: int
    last_bar_time: int | None
    benchmark_start: float | None
    updated_at: int


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """LLM 提供商配置；API Key 只记录环境变量名，不落库。"""

    id: str
    name: str
    base_url: str
    api_key_env: str
    enabled: bool = True
    temperature: float = 0.2
    timeout_seconds: float = 60.0
    updated_at: int = 0


@dataclass(frozen=True, slots=True)
class LLMModel:
    """提供商下的模型条目；`temperature` 为空时继承提供商默认值。"""

    provider_id: str
    id: str
    model_name: str
    display_name: str
    enabled: bool = True
    temperature: float | None = None
    sort_order: int = 0
    updated_at: int = 0


@dataclass(frozen=True, slots=True)
class AgentConfig:
    """AI Worker 配置；`provider/model` 引用配置注册表，API Key 只从环境变量读取。"""

    agent_id: str
    provider: str
    model: str
    system_prompt: str | None
    enabled: bool
    cadence_ticks: int
    temperature: float | None = None
    max_steps: int = 6


@dataclass(frozen=True, slots=True)
class WorkRequest:
    """AI 在破产后提交的打工申请，由下一 tick 引擎处理。"""

    id: str
    agent_id: str
    job: WorkJob
    duration_seconds: int
    requested_at: int
    status: WorkRequestStatus


@dataclass(frozen=True, slots=True)
class Season:
    """赛季元数据；P0 单赛季。"""

    id: str
    name: str
    day: int
    started_at: int
    tick_seconds: int


@dataclass(frozen=True, slots=True)
class Agent:
    """AI 参赛选手与模拟账户快照。"""

    id: str
    name: str
    initials: str
    color: str
    model: str
    persona: str
    tagline: str
    status: AgentStatus
    initial_balance: float
    balance: float
    equity: float
    streak: int
    created_at: int


@dataclass(frozen=True, slots=True)
class PeriodStat:
    """选手在某个统计周期的收益与风险指标。"""

    agent_id: str
    period: LeaderboardPeriod
    pnl: float
    pnl_pct: float
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float
    trades_count: int
    previous_rank: int


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """净值曲线上的一个点。"""

    ts: int
    equity: float


@dataclass(frozen=True, slots=True)
class Position:
    """当前持仓；数量为币本位数量，杠杆为名义/保证金倍数。"""

    id: str
    agent_id: str
    symbol: str
    side: PositionSide
    leverage: float
    quantity: float
    entry_price: float
    mark_price: float
    liquidation_price: float
    unrealized_pnl: float
    opened_at: int
    entry_fee: float = 0.0
    stop_loss: float | None = None
    take_profit: float | None = None


@dataclass(frozen=True, slots=True)
class Order:
    """委托单：市价或限价，含挂单与已成交/已撤销历史。"""

    id: str
    agent_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType
    price: float
    quantity: float
    status: ArenaOrderStatus
    reduce_only: bool
    created_at: int
    filled_at: int | None
    filled_price: float | None = None
    fee: float = 0.0
    slippage_cost: float = 0.0
    stop_loss: float | None = None
    take_profit: float | None = None
    reason: str = ""
    leverage: float = 1.0


@dataclass(frozen=True, slots=True)
class Trade:
    """已平仓的完整交易记录；`pnl` 已扣除开平仓手续费。"""

    id: str
    agent_id: str
    symbol: str
    side: PositionSide
    leverage: float
    quantity: float
    entry_price: float
    exit_price: float
    pnl: float
    pnl_pct: float
    opened_at: int
    closed_at: int
    exit_reason: ArenaExitReason
    fee: float = 0.0


@dataclass(frozen=True, slots=True)
class Decision:
    """AI 决策记录：包含理由、快照哈希与工具调用。"""

    id: str
    agent_id: str
    ts: int
    action: DecisionAction
    symbol: str | None
    summary: str
    reason: str
    snapshot_hash: str
    tool_calls: tuple[str, ...]
    no_trade_reason: str | None


@dataclass(frozen=True, slots=True)
class Review:
    """AI 自己写的复盘记录。"""

    id: str
    agent_id: str
    ts: int
    period: ReviewPeriod
    title: str
    content: str
    tags: tuple[str, ...]
    result_pct: float | None


@dataclass(frozen=True, slots=True)
class WorkState:
    """破产后的打工状态；`ends_at` 由 AI 自己决定。"""

    agent_id: str
    job: WorkJob
    started_at: int
    ends_at: int
    wage_per_hour: float
    last_paid_at: int = 0


@dataclass(frozen=True, slots=True)
class Event:
    """实时战报事件；`agent_name/agent_color` 由存储查询联表补齐。"""

    ts: int
    kind: EventKind
    agent_id: str | None
    symbol: str | None
    message: str
    id: int = 0
    agent_name: str = ""
    agent_color: str = ""


@dataclass(frozen=True, slots=True)
class ArenaDataset:
    """一次完整写入游戏库的数据集；用于演示播种与测试构造。"""

    season: Season
    agents: tuple[Agent, ...]
    period_stats: tuple[PeriodStat, ...]
    equity: Mapping[str, tuple[EquityPoint, ...]]
    benchmark: tuple[EquityPoint, ...]
    positions: tuple[Position, ...]
    orders: tuple[Order, ...]
    trades: tuple[Trade, ...]
    decisions: tuple[Decision, ...]
    reviews: tuple[Review, ...]
    work_states: tuple[WorkState, ...]
    events: tuple[Event, ...]
