"""L4.7 回测编排：加载语料 → 70/30 切分 → 跑引擎 → 统计 → 台账。

不 import FastAPI：`server/app.py` 负责把这里的 dataclass 转成 DTO。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pandas import DataFrame

from ..core.evidence_tier import EvidenceTier
from ..core.instruments import Instrument
from ..research.evidence import spec_hash_of
from ..research.ledger import DEFAULT_FAMILY_BUDGET, TrialLedger, TrialRecord
from .account import (
    DEFAULT_ACCOUNT,
    AccountConfig,
    AccountCurve,
    PnLBreakdown,
    build_account_curve,
    build_pnl_breakdown,
)
from .analytics import BacktestAnalytics, build_analytics
from .contracts import (
    DEFAULT_COST,
    CostModel,
    OpenPosition,
    Strategy,
    StrategyTrade,
    validate_exit_mode,
)
from .data import frame_bounds, load_corpus, split_index
from .engine import run_backtest
from .errors import HoldoutRejectedError
from .registry import get_strategy, resolve_params
from .stats import (
    BacktestStats,
    EquityPoint,
    classify_strategy,
    equity_curve,
    summarize_trades,
)

Segment = Literal["full", "train", "holdout"]

_ENGINE_VERSION = "3"
_SIZING = "unit_arithmetic"
_MAX_TRADE_ROWS = 2000
_MIN_BARS = 60
_LEDGER_PATH = Path("evidence/trials.jsonl")


@dataclass(frozen=True, slots=True)
class BacktestQuery:
    """一次回测请求（API 请求体一一对应）。"""

    strategy_id: str
    instrument: Instrument
    interval: str
    params: Mapping[str, float] = field(default_factory=dict[str, float])
    segment: Segment = "full"
    start: datetime | None = None
    end: datetime | None = None
    marker_start: int | None = None
    marker_end: int | None = None
    acknowledge_holdout: bool = False
    fee: float = DEFAULT_COST.fee
    slippage: float = DEFAULT_COST.slippage
    account: AccountConfig = DEFAULT_ACCOUNT
    all_history: bool = False

    def __post_init__(self) -> None:
        if self.all_history and (self.start is not None or self.end is not None):
            raise ValueError("all_history 不能与 start/end 同时给出")

    @property
    def cost(self) -> CostModel:
        """单边成本口径；往返成本由引擎按 `2 × (fee + slippage)` 计算。"""
        return CostModel(fee=self.fee, slippage=self.slippage)


@dataclass(frozen=True, slots=True)
class BacktestWindow:
    """统计窗口与图表窗口分离。"""

    stats_start: str
    stats_end: str
    bars: int
    split: str
    split_time: str
    chart_start: int | None
    chart_end: int | None


@dataclass(frozen=True, slots=True)
class LedgerStatus:
    """台账回显；普通回测不写盘，`recorded=False`。"""

    spec_hash: str
    family: str
    attempts: int
    budget: int
    holdout_consumed: bool
    recorded: bool
    trial_id: str | None


@dataclass(frozen=True, slots=True)
class BacktestRun:
    """一次回测的完整结果。"""

    strategy: Strategy
    query: BacktestQuery
    params: Mapping[str, float]
    stats: BacktestStats
    account: AccountCurve
    analytics: BacktestAnalytics
    equity: tuple[EquityPoint, ...]
    trades: tuple[StrategyTrade, ...]
    trade_offset: int
    trade_cumulative_net: tuple[float, ...]
    open_positions: tuple[OpenPosition, ...]
    pnl_breakdown: PnLBreakdown
    trades_truncated: bool
    window: BacktestWindow
    ledger: LedgerStatus
    tier: EvidenceTier
    tier_reason: str
    warnings: tuple[str, ...]


def spec_payload(
    strategy: Strategy,
    params: Mapping[str, float],
    query: BacktestQuery,
    span: tuple[str, str],
) -> dict[str, object]:
    """可序列化、可哈希的规格；改参数或改窗口即新 spec。"""
    return {
        "kind": "strategy_backtest",
        "strategy_id": strategy.id,
        "version": strategy.version,
        "params": {name: float(params[name]) for name in sorted(params)},
        "market": query.instrument.market.value,
        "symbol": query.instrument.symbol,
        "interval": query.interval,
        "cost": {"fee": query.fee, "slippage": query.slippage},
        "sizing": _SIZING,
        "data_start": span[0],
        "data_end": span[1],
        "engine_version": _ENGINE_VERSION,
    }


def spec_hash_for(
    strategy: Strategy,
    params: Mapping[str, float],
    query: BacktestQuery,
    span: tuple[str, str],
) -> str:
    return spec_hash_of(spec_payload(strategy, params, query, span))


def _day(value: datetime) -> str:
    return value.astimezone(UTC).date().isoformat()


def _segment_frame(frame: DataFrame, segment: Segment) -> tuple[DataFrame, int]:
    split = split_index(len(frame))
    if segment == "train":
        return frame.iloc[:split].reset_index(drop=True), split
    if segment == "holdout":
        return frame.iloc[split:].reset_index(drop=True), split
    return frame, split


def run_query(
    query: BacktestQuery,
    *,
    frame: DataFrame | None = None,
    data_dir: Path = Path(".data/klines"),
    ledger_path: Path = _LEDGER_PATH,
    htf_frame: DataFrame | None = None,
) -> BacktestRun:
    """执行一次回测；只有 holdout 会写台账。

    Raises
    ------
    CorpusNotFoundError
        本地缺该 (symbol, interval) 的语料。
    InvalidParamsError
        参数非法。
    HoldoutRejectedError
        holdout 未确认或该 spec 已被消费。
    LedgerBudgetExceeded
        该 family 的尝试预算耗尽。
    """
    strategy = get_strategy(query.strategy_id)
    params = resolve_params(strategy, query.params)
    # API 传入已由行情层裁好的 frame；CLI / 验收测试不传，回落到离线语料。
    source = (
        frame
        if frame is not None
        else load_corpus(
            query.instrument,
            query.interval,
            start=query.start,
            end=query.end,
            data_dir=data_dir,
        )
    )
    frame = source
    if len(frame) < _MIN_BARS:
        raise ValueError(
            f"{query.instrument.key} {query.interval} 的语料只有 {len(frame)} 根，至少需要 {_MIN_BARS} 根"
        )

    full_start, full_end = frame_bounds(frame)
    span = (_day(full_start), _day(full_end))
    spec_hash = spec_hash_for(strategy, params, query, span)

    segment_frame, split = _segment_frame(frame, query.segment)
    signals = strategy.signals(segment_frame, params, htf=htf_frame)
    validate_exit_mode(strategy.exit_mode, signals)
    outcome = run_backtest(segment_frame, signals, query.instrument, cost=query.cost)
    trades = outcome.trades
    stats = summarize_trades(trades, cost=query.cost)
    account = build_account_curve(trades, segment_frame, query.account)
    pnl_breakdown = build_pnl_breakdown(trades, outcome.open_positions, query.account)
    analytics = build_analytics(trades, segment_frame, stats, account, query.account)
    equity = equity_curve(trades)

    seg_start, seg_end = frame_bounds(segment_frame)
    split_time = datetime.fromtimestamp(int(frame["time"].to_numpy()[min(split, len(frame) - 1)]), tz=UTC)

    ledger = TrialLedger(ledger_path)
    consumed = ledger.has_spec(spec_hash)
    recorded = False
    trial_id: str | None = None

    if query.segment == "holdout":
        if not query.acknowledge_holdout:
            raise HoldoutRejectedError("holdout 需要显式确认（acknowledge_holdout=true）")
        if consumed:
            raise HoldoutRejectedError("该 spec 的 holdout 已被消费，不能重复查看")
        ledger.guard_new_attempt(spec_hash, strategy.family)
        record = TrialRecord(
            trial_id=TrialRecord.trial_id_for(spec_hash, _day(seg_end)),
            spec_hash=spec_hash,
            hypothesis_id=f"{strategy.family}:{strategy.id}:{spec_hash[:8]}",
            family=strategy.family,
            version=strategy.version,
            market=query.instrument.market,
            tier=classify_strategy(stats)[0],
            n=stats.n,
            mean=_headline_mean(stats),
            ci_low=stats.ci_r_low if stats.ci_r_low is not None else stats.ci_low,
            ci_high=stats.ci_r_high if stats.ci_r_high is not None else stats.ci_high,
            p_adjusted=None,
            data_start=_day(seg_start),
            data_end=_day(seg_end),
            recorded_at=datetime.now(tz=UTC).isoformat(timespec="seconds"),
            params=dict(params),
            note=f"holdout/{query.instrument.market.value}/{query.instrument.symbol}/{query.interval}",
        )
        recorded = ledger.append([record]) > 0
        trial_id = record.trial_id

    tier, reason = classify_strategy(stats)
    warnings: list[str] = []
    if query.segment == "full":
        warnings.append("full 区间包含 holdout，结果只用于展示，不作为证据")
    if query.segment == "train":
        warnings.append("train 区间不含 holdout；holdout 需在面板显式确认后单独运行")

    rows, truncated = _trade_rows(trades)
    trade_offset = len(trades) - len(rows)
    running = 0.0
    cumulative: list[float] = []
    for trade in trades:
        running += trade.net
        cumulative.append(running)
    trade_cumulative_net = tuple(cumulative[trade_offset:])

    return BacktestRun(
        strategy=strategy,
        query=query,
        params=params,
        stats=stats,
        account=account,
        analytics=analytics,
        equity=equity,
        trades=rows,
        trade_offset=trade_offset,
        trade_cumulative_net=trade_cumulative_net,
        open_positions=outcome.open_positions,
        pnl_breakdown=pnl_breakdown,
        trades_truncated=truncated,
        window=BacktestWindow(
            stats_start=_day(seg_start),
            stats_end=_day(seg_end),
            bars=len(segment_frame),
            split=query.segment,
            split_time=split_time.isoformat(timespec="seconds"),
            chart_start=query.marker_start,
            chart_end=query.marker_end,
        ),
        ledger=LedgerStatus(
            spec_hash=spec_hash,
            family=strategy.family,
            attempts=ledger.attempts(strategy.family),
            budget=DEFAULT_FAMILY_BUDGET,
            holdout_consumed=consumed or recorded,
            recorded=recorded,
            trial_id=trial_id,
        ),
        tier=tier,
        tier_reason=reason,
        warnings=tuple(warnings),
    )


def _headline_mean(stats: BacktestStats) -> float:
    """台账摘要优先写 R 均值；没有风险单位时退回百分比均值。"""
    return stats.mean_r if stats.mean_r is not None else stats.mean_net


def _trade_rows(
    trades: tuple[StrategyTrade, ...],
) -> tuple[tuple[StrategyTrade, ...], bool]:
    """交易清单取最近 `_MAX_TRADE_ROWS` 笔；图表标注由前端按已加载 K 线再筛。"""
    if len(trades) <= _MAX_TRADE_ROWS:
        return trades, False
    return trades[-_MAX_TRADE_ROWS:], True
