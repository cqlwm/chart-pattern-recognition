"""API 层数据传输对象：策略清单与回测响应（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..core.instruments import Market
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


class AccountConfigDTO(BaseModel):
    """账户模拟展示参数；不进入 `spec_hash`，不影响研究口径。"""

    initial_capital: float = Field(default=100_000.0, gt=0.0)
    sizing: Literal["fixed_notional", "strategy_notional"] = "fixed_notional"
    order_notional: float = Field(default=100_000.0, gt=0.0)
    leverage_long: float = Field(default=1.0, ge=1.0, le=100.0)
    leverage_short: float = Field(default=1.0, ge=1.0, le=100.0)


class BacktestRequest(BaseModel):
    """一次回测请求。

    - `bars`：行情窗口（最近 N 根已收盘 K 线，默认 5000）；
    - `start` / `end`：给出时按闭区间读取，忽略 `bars`；
    - `all_history`：读取本地缓存中该品种周期的全部连续语料，与 `start/end` 互斥；
    - `segment`：在所选窗口内再按 70/30 切训练段 / holdout；
    - `fee` / `slippage`：单边比例（0.0005 = 5bp = 0.05%），填 0
      可查看未扣成本的价格毛收益；
    - `account`：账户模拟展示参数（USDT 金额、回撤、杠杆保证金）。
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
    all_history: bool = False
    marker_start: int | None = None
    marker_end: int | None = None
    acknowledge_holdout: bool = False
    fee: float = Field(default=DEFAULT_COST.fee, ge=0.0, le=0.1)
    slippage: float = Field(default=DEFAULT_COST.slippage, ge=0.0, le=0.1)
    account: AccountConfigDTO = Field(default_factory=AccountConfigDTO)

    @model_validator(mode="after")
    def _validate_all_history(self) -> BacktestRequest:
        if self.all_history and (self.start is not None or self.end is not None):
            raise ValueError("all_history 不能与 start/end 同时给出")
        return self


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
    number: int
    entry_time: int
    exit_time: int
    direction: int
    entry: float
    exit: float
    bars: int
    net: float
    pnl_u: float
    cumulative_net: float
    duration_seconds: int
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
    """帧末仍未平仓的持仓；图表展示用，`pnl_u` 按账户口径估值并扣往返成本。"""

    entry_time: int
    last_time: int
    direction: int
    entry: float
    last: float
    bars: int
    mfe: float
    mae: float
    net: float
    pnl_u: float


class PnlBreakdownDTO(BaseModel):
    """账户口径损益拆分（U）：已实现 + 未实现浮动 = 含浮动总损益。"""

    realized_pnl: float
    unrealized_pnl: float
    total_pnl: float
    realized_count: int
    open_count: int


class EquityPointDTO(BaseModel):
    time: int
    value: float


class CurvePointDTO(BaseModel):
    """账户/分析曲线点；`value=None` 表示该点无定义（如权益非正时的保证金利用率）。"""

    time: int
    value: float | None


class AccountAnalyticsDTO(BaseModel):
    """账户模拟派生层：USDT 金额、权益/回撤/保证金曲线与摘要。"""

    initial_capital: float
    sizing: Literal["fixed_notional", "strategy_notional"]
    order_notional: float
    leverage_long: float
    leverage_short: float
    final_equity: float
    total_pnl: float
    total_return: float
    max_drawdown: float
    max_drawdown_pct: float
    avg_margin_used: float
    margin_efficiency: float | None
    margin_calls: int
    margin_call_bars: int
    total_liquidations: int
    equity_curve: list[CurvePointDTO]
    drawdown_curve: list[CurvePointDTO]
    margin_curve: list[CurvePointDTO]
    margin_utilization_curve: list[CurvePointDTO]


class BenchmarkPointDTO(BaseModel):
    time: int
    strategy_pnl_u: float
    benchmark_pnl_u: float


class BenchmarkPeriodDTO(BaseModel):
    period: str
    strategy_return: float
    benchmark_return: float
    strategy_pnl_u: float
    benchmark_pnl_u: float


class BenchmarkDTO(BaseModel):
    strategy_return: float
    buy_hold_return: float
    excess_return: float
    correlation: dict[str, float | None]
    curves: list[BenchmarkPointDTO]
    periods: dict[str, list[BenchmarkPeriodDTO]]


class PeriodStatsDTO(BaseModel):
    """一个周期的已实现盈亏与有利/不利波动；JSON 字段名用 `return`。"""

    period: str
    pnl_u: float
    period_return: float = Field(serialization_alias="return")
    realized_profit_u: float
    realized_loss_u: float
    favorable_excursion_u: float
    adverse_excursion_u: float


class PeriodicalDTO(BaseModel):
    cagr: float | None
    total_return: float
    sharpe: float | None
    sortino: float | None
    periods: dict[str, list[PeriodStatsDTO]]


class GrowthSegmentDTO(BaseModel):
    kind: Literal["growth", "decline"]
    start_time: int
    end_time: int
    duration_seconds: float
    amplitude_u: float
    amplitude_pct: float


class GrowthDeclineDTO(BaseModel):
    avg_growth_duration_seconds: float | None
    avg_decline_duration_seconds: float | None
    max_drawdown: float
    max_drawdown_pct: float
    current_kind: Literal["growth", "decline"] | None
    current_amplitude_pct: float | None
    growth_max_pct: float | None
    growth_avg_pct: float | None
    growth_current_pct: float | None
    decline_max_pct: float | None
    decline_avg_pct: float | None
    segments: list[GrowthSegmentDTO]


class DistributionBinDTO(BaseModel):
    """直方图箱；JSON 字段名用 `all` / `long` / `short`。"""

    lower: float
    upper: float
    all_count: int = Field(serialization_alias="all")
    long_count: int = Field(serialization_alias="long")
    short_count: int = Field(serialization_alias="short")


class DistributionDTO(BaseModel):
    bin_width: float
    bins: list[DistributionBinDTO]
    expectancy_pct: float
    expectancy_u: float
    outlier_pnl_pct: float
    outlier_pnl_u: float
    break_even: int
    break_even_share: float


class TradeBriefDTO(BaseModel):
    number: int
    entry_time: int
    direction: int
    net: float
    pnl_u: float


class StreakRunDTO(BaseModel):
    kind: Literal["win", "loss"]
    length: int
    start_trade: int
    end_trade: int


class StreaksDTO(BaseModel):
    longest_win: int
    longest_loss: int
    avg_win: float | None
    avg_loss: float | None
    runs: list[StreakRunDTO]
    best_trades: list[TradeBriefDTO]
    worst_trades: list[TradeBriefDTO]


class TimeBucketDTO(BaseModel):
    key: int
    n: int
    net: float
    wins: int
    losses: int
    win_rate: float


class TimePatternsDTO(BaseModel):
    best_entry_hour: int | None
    best_entry_weekday: int | None
    best_entry_month: int | None
    avg_duration_seconds: float
    by_hour: list[TimeBucketDTO]
    by_weekday: list[TimeBucketDTO]
    by_month: list[TimeBucketDTO]


class ExcursionPointDTO(BaseModel):
    number: int
    net: float
    mfe: float
    mae: float


class ExcursionsDTO(BaseModel):
    unit: PathUnit
    max_mfe: float | None
    max_mae: float | None
    mean_mfe: float | None
    mean_mae: float | None
    ratio: float | None
    points: list[ExcursionPointDTO]


class TradeAnalysisDTO(BaseModel):
    distribution: DistributionDTO
    streaks: StreaksDTO
    time_patterns: TimePatternsDTO
    excursions: ExcursionsDTO


class BacktestAnalyticsDTO(BaseModel):
    """回测展示派生分析：账户层、基准、期刊、增长衰退与交易分析。"""

    account: AccountAnalyticsDTO
    benchmark: BenchmarkDTO
    periodical: PeriodicalDTO
    growth_decline: GrowthDeclineDTO
    trade_analysis: TradeAnalysisDTO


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
    pnl_breakdown: PnlBreakdownDTO
    trades_truncated: bool
    ledger: LedgerStatusDTO
    tier: str
    tier_reason: str
    warnings: list[str]
    analytics: BacktestAnalyticsDTO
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
