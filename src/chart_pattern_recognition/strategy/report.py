"""L4.7 策略证据：把一次回测汇总成 `EvidenceRecord` 并落盘。

口径：

- 均值/中位数/CI 一律用 R 倍数；没有风险单位（无止损）时退回百分比并标注。
- `baseline_* / lift / p_value / p_adjusted` 留 `None`（不可识别不是 0），
  对照与 FDR 是 P2 的对照组工作，不能凭空补数。
- 每个策略一行，`hypothesis_id = strategy.hypothesis_id`；spec 级历史在 `trials.jsonl`。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..research.evidence import EvidenceFile, EvidenceRecord, save_evidence
from ..research.stats import StatsConfig
from .contracts import Strategy, StrategyTrade
from .engine import run_backtest
from .registry import resolve_params
from .stats import BacktestStats, classify_strategy, summarize_trades

DEFAULT_EVIDENCE_PATH = Path("evidence/strategies.json")
_ENGINE_VERSION = "2"
_STATS = StatsConfig()
_TRAIN_SHARE = 0.7


@dataclass(frozen=True, slots=True)
class SuiteResult:
    """跨数据集跑一遍的结果。"""

    all_stats: BacktestStats
    train_stats: BacktestStats
    holdout_stats: BacktestStats
    market: Market
    datasets: tuple[tuple[str, str], ...] = field(default_factory=tuple)


def run_suite(
    strategy: Strategy,
    datasets: Sequence[tuple[Instrument, str, DataFrame]],
    params: Mapping[str, float],
) -> SuiteResult:
    """在同一批 `(instrument, interval, frame)` 上跑策略，并按 70/30 汇总。"""
    resolved = resolve_params(strategy, params)
    markets = {instrument.market for instrument, _, _ in datasets}
    if len(markets) > 1:
        raise ValueError(f"同一次 suite 不能混用市场：{sorted(item.value for item in markets)}")
    market = next(iter(markets)) if markets else Market.SPOT
    all_trades: list[StrategyTrade] = []
    train_trades: list[StrategyTrade] = []
    holdout_trades: list[StrategyTrade] = []
    labels: list[tuple[str, str]] = []

    for instrument, interval, frame in datasets:
        labels.append((instrument.key, interval))
        signals = strategy.signals(frame, resolved)
        trades = run_backtest(frame, signals, instrument).trades
        all_trades.extend(trades)

        split = max(1, min(len(frame) - 1, int(len(frame) * _TRAIN_SHARE)))
        split_time = int(frame["time"].to_numpy(dtype="int64")[split])
        train_trades.extend(t for t in trades if t.exit_time < split_time)
        holdout_trades.extend(t for t in trades if t.entry_time >= split_time)

    return SuiteResult(
        all_stats=summarize_trades(tuple(all_trades)),
        train_stats=summarize_trades(tuple(train_trades)),
        holdout_stats=summarize_trades(tuple(holdout_trades)),
        market=market,
        datasets=tuple(labels),
    )


def record_for(
    strategy: Strategy,
    result: SuiteResult,
    *,
    spec_hash: str,
    data_start: str,
    data_end: str,
    params: Mapping[str, float],
) -> EvidenceRecord:
    """把一次 suite 汇总成证据行。"""
    stats = result.all_stats
    tier, reason = classify_strategy(stats)
    mean, median, ci_low, ci_high = _headline(stats)

    return EvidenceRecord(
        hypothesis_id=strategy.hypothesis_id,
        version=strategy.version,
        family=strategy.family,
        market=result.market,
        tier=tier,
        reason=reason,
        spec_hash=spec_hash,
        data_start=data_start,
        data_end=data_end,
        n=stats.n,
        mean=mean,
        median=median,
        win_rate=stats.win_rate,
        ci_low=ci_low,
        ci_high=ci_high,
        baseline_n=None,
        baseline_mean=None,
        lift=None,
        p_value=None,
        p_adjusted=None,
        direction_hit=None,
        train_mean=result.train_stats.mean_r if result.train_stats.mean_r is not None else result.train_stats.mean_net,
        holdout_mean=result.holdout_stats.mean_r
        if result.holdout_stats.mean_r is not None
        else result.holdout_stats.mean_net,
        positive_symbols=None,
        total_symbols=None,
        timeframe_consistent=None,
        extras={
            "strategy_id": strategy.id,
            "spec_hash": spec_hash,
            "corpus": [f"{symbol}:{interval}" for symbol, interval in result.datasets],
            "params": {name: float(params[name]) for name in sorted(params)},
            "engine_version": _ENGINE_VERSION,
            "r_based": stats.mean_r is not None,
            "exit_counts": {
                "stop": stats.n_stop,
                "target": stats.n_target,
                "timeout": stats.n_timeout,
                "open": stats.n_open,
            },
        },
    )


def write_strategy_evidence(
    records: Sequence[EvidenceRecord],
    *,
    data_start: str,
    data_end: str,
    path: Path = DEFAULT_EVIDENCE_PATH,
    generated_at: str | None = None,
) -> Path:
    """写成统一 schema 的证据文件；`research.py` 会把它当成普通证据读取。"""
    stamp = generated_at or datetime.now(tz=UTC).isoformat(timespec="seconds")
    save_evidence(
        path,
        EvidenceFile(
            generated_at=stamp,
            data_start=data_start,
            data_end=data_end,
            config={"engine_version": _ENGINE_VERSION, "sizing": "unit_arithmetic"},
            records=tuple(records),
        ),
    )
    return path


def _headline(stats: BacktestStats) -> tuple[float, float, float, float]:
    """R 优先，没有 R 时退回百分比。"""
    if stats.mean_r is not None:
        median = stats.median_r if stats.median_r is not None else stats.median_net
        ci_low = stats.ci_r_low if stats.ci_r_low is not None else stats.ci_low
        ci_high = stats.ci_r_high if stats.ci_r_high is not None else stats.ci_high
        return stats.mean_r, median, ci_low, ci_high
    return stats.mean_net, stats.median_net, stats.ci_low, stats.ci_high
