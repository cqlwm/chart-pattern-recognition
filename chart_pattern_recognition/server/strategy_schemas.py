"""API 层数据传输对象：策略清单与回测响应（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..instruments import Market
from ..strategy.contracts import DEFAULT_COST, ExitKind, ExitMode, PathShape, PathUnit


class StrategyParamDTO(BaseModel):
    """策略参数的元数据；bool 用 0/1 表示。"""

    name: str
    label: str
    kind: Literal["int", "float", "bool"]
    default: float
    min: float
    max: float
    step: float


class StrategyRowDTO(BaseModel):
    """`/api/strategies` 的一项。"""

    id: str
    name: str
    description: str
    version: str
    family: str
    intervals: list[str]
    requires_htf: bool
    exit_mode: ExitMode
    params: list[StrategyParamDTO]


class StrategyListResponse(BaseModel):
    strategies: list[StrategyRowDTO]


class BacktestRequest(BaseModel):
    """一次回测请求。

    - `bars`：行情窗口（最近 N 根已收盘 K 线，默认 5000）；
    - `start` / `end`：给出时按闭区间读取，忽略 `bars`；
    - `segment`：在所选窗口内再按 70/30 切训练段 / holdout；
    - `fee` / `slippage`：单边比例（0.0005 = 5bp = 0.05%），填 0
      可查看未扣成本的价格毛收益。
    """

    strategy_id: str
    symbol: str
    interval: str
    market: Market
    params: dict[str, float] = {}
    bars: int = 5000
    segment: Literal["full", "train", "holdout"] = "full"
    start: str | None = None
    end: str | None = None
    marker_start: int | None = None
    marker_end: int | None = None
    acknowledge_holdout: bool = False
    fee: float = Field(default=DEFAULT_COST.fee, ge=0.0, le=0.1)
    slippage: float = Field(default=DEFAULT_COST.slippage, ge=0.0, le=0.1)


class BacktestWindowDTO(BaseModel):
    """统计窗口与图表窗口分离。"""

    stats_start: str
    stats_end: str
    bars: int
    split: str
    split_time: str
    chart_start: int | None
    chart_end: int | None


class BacktestStatsDTO(BaseModel):
    n: int
    wins: int
    losses: int
    win_rate: float
    total_net: float
    mean_net: float
    median_net: float
    ci_low: float
    ci_high: float
    profit_factor: float | None
    max_drawdown: float
    avg_bars: float
    n_long: int
    n_short: int
    gross_profit: float
    gross_loss: float
    avg_win: float
    avg_loss: float
    largest_win: float
    largest_loss: float
    fee_cost: float
    slippage_cost: float
    net_long: float
    net_short: float
    win_rate_long: float
    win_rate_short: float
    mean_r: float | None
    median_r: float | None
    ci_r_low: float | None
    ci_r_high: float | None
    total_r: float | None
    n_stop: int
    n_target: int
    n_timeout: int
    n_open: int
    path_unit: PathUnit
    n_path: int
    mean_mae: float | None
    median_mae: float | None
    p90_mae: float | None
    mean_mfe: float | None
    median_mfe: float | None
    p90_mfe: float | None
    mean_capture: float | None
    median_capture: float | None
    mean_giveback: float | None
    median_giveback: float | None
    winner_mean_mae: float | None
    winner_p90_mae: float | None
    loser_mean_mae: float | None
    loser_p90_mae: float | None
    mean_bars_to_mfe: float | None
    mean_bars_to_mae: float | None
    n_favorable_first: int
    n_adverse_first: int
    n_same_bar: int
    n_favorable_only: int
    n_adverse_only: int
    n_flat_path: int


class BacktestTradeDTO(BaseModel):
    entry_time: int
    exit_time: int
    direction: int
    entry: float
    exit: float
    bars: int
    net: float
    mfe: float
    mae: float
    mfe_pct: float
    mae_pct: float
    mfe_r: float | None
    mae_r: float | None
    r_net: float | None
    capture: float | None
    giveback_r: float | None
    bars_to_mfe: int | None
    bars_to_mae: int | None
    path_shape: PathShape
    exit_kind: ExitKind


class BacktestOpenPositionDTO(BaseModel):
    """帧末仍未平仓的持仓；只用于图表展示，不计入已实现统计。"""

    entry_time: int
    last_time: int
    direction: int
    entry: float
    last: float
    bars: int
    mfe: float
    mae: float
    net: float


class EquityPointDTO(BaseModel):
    time: int
    value: float


class AccountStatsDTO(BaseModel):
    """单标的账户模拟：每笔风险 = 当前权益的 risk_pct%。"""

    initial_capital: float
    risk_pct: float
    n: int
    final: float
    low: float
    high: float
    max_drawdown: float
    total_return: float
    worst_trade: float


class LedgerStatusDTO(BaseModel):
    spec_hash: str
    family: str
    attempts: int
    budget: int
    holdout_consumed: bool
    recorded: bool
    trial_id: str | None


class BacktestResponse(BaseModel):
    strategy_id: str
    strategy_name: str
    symbol: str
    interval: str
    market: Market
    segment: str
    params: dict[str, float]
    window: BacktestWindowDTO
    metrics: BacktestStatsDTO
    equity: list[EquityPointDTO]
    trades: list[BacktestTradeDTO]
    open_positions: list[BacktestOpenPositionDTO]
    trades_truncated: bool
    ledger: LedgerStatusDTO
    tier: str
    tier_reason: str
    warnings: list[str]
    account: AccountStatsDTO | None = None


class StrategyDeskRowDTO(BaseModel):
    """研究台的一行：策略 + 状态 + 最新证据摘要。"""

    id: str
    hypothesis_id: str
    name: str
    description: str
    version: str
    family: str
    lifecycle: str
    intervals: list[str]
    requires_htf: bool
    params: list[StrategyParamDTO]
    status: str
    status_reason: str
    tier: str | None
    tier_reason: str | None
    n: int | None
    mean: float | None
    win_rate: float | None
    ci_low: float | None
    ci_high: float | None
    spec_hash: str | None
    data_start: str | None
    data_end: str | None
    attempts: int
    last_trial_at: str | None


class StrategyDeskResponse(BaseModel):
    as_of: str
    strategies: list[StrategyDeskRowDTO]
