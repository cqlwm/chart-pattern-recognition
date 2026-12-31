"""Tier 1 诊断：候选策略的净 R 里有多少是市场 beta。

要回答的问题
------------
现有候选（AlphaTrend 4h 翻转、4h BOS 空头、4h 对称三角形、边界动量）
的净 R 是正的时候，究竟来自"策略自身的残差"，还是仅仅因为同期市场
朝交易方向走了？本模块把每笔交易与"同窗口持有市场篮子"对齐，做
``strategy_R ~ α + β · benchmark_R``，报告 β、残差 α 与 R²。

口径（一次冻结，不在样本上反复调整）
------------------------------------
- 基准：8 主流（BTC/ETH/SOL/BNB/XRP/DOGE/ADA/LINK）等权篮子，另有 BTC 单列；
  同一"入场 K 线 → 出场 K 线"窗口的收盘收益。
- R 对齐：``benchmark_R = direction × 市场收益 / risk_frac``，
  ``risk_frac = 风险价格距离 / 入场价``；因此 1R 的基准收益与 1R 的策略收益
  处在同一风险单位上。方向取交易方向：做空时市场下跌记为基准正收益。
- 交易净 R 沿用各候选自己的成本口径（翻转/三角 14bp，BOS 含资金费）。
- 回归：带截距 OLS；置信区间用 30 天时间块重采样 2000 次（允许跨品种重叠，
  不把每笔当独立观测）。
- 判定（冻结）：``α 的 95% CI 下界 > 0`` 且 ``β 的 95% CI 上界 < 1`` 才算
  ``RESIDUAL_ALPHA``；否则记为 ``BETA``；``n < 30`` 记 ``INSUFFICIENT``。

前向状态
--------
前向 n 只来自各候选自己的前向台账，绝不把回测里"预注册之后"的 K 线算作
前向样本——那些仍然是已看窗口。没有台账的候选前向 n 记 0。

本模块是诊断：不写 evidence、不改 Tier、不产候选。

产物：``.data/trade-review/CANDIDATE_BETA_AUDIT.md`` / ``.json``。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.alpha_trend_indicator import alpha_trend_indicator
from ..core.atr import atr_series
from ..core.instruments import Instrument, Market
from ..research.perp_bos_forward import REGISTERED_AT as BOS_REGISTERED_AT
from ..research.perp_bos_forward import load_ledger as load_bos_ledger
from ..strategy.engine import run_backtest
from ..strategy.registry import get_strategy, resolve_params
from .alpha_breakout_5m import flip_trades
from .boundary_momentum import PREREGISTERED_AT as BOUNDARY_PREREGISTERED_AT
from .boundary_momentum import load_ledger as load_boundary_ledger
from .corpus import market_path
from .perp_bos_funding_report import load_samples

_MAJORS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "CANDIDATE_BETA_AUDIT"

_FEE = 0.0005
_SLIPPAGE = 0.0002
_COST = 2.0 * (_FEE + _SLIPPAGE)

_ALPHA_PERIOD = 8
_ALPHA_MULTIPLE = 1.0
# 与 ALPHA_FLIP_CONTEXT 的 ContextSpec.min_index 对齐（最长滚动窗口 501）。
_ALPHA_MIN_INDEX = 501
_BAR_SECONDS_4H = 4 * 3_600

#: 块重采样窗口：30 天，足够覆盖同类行情的聚集，又保留足够多的块。
BLOCK_SECONDS = 30 * 86_400
N_BOOT = 2_000
SEED = 20261210
MIN_N = 30

SYMMETRIC_TRIANGLE_REGISTERED_AT = int(pd.Timestamp("2026-12-03", tz="UTC").timestamp())

Benchmark = dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]]
Observation = tuple["Trade", float, float]

__all__ = [
    "BLOCK_SECONDS",
    "MAJORS",
    "MIN_N",
    "N_BOOT",
    "OLS",
    "SEED",
    "BetaRow",
    "CandidateReport",
    "ForwardStatus",
    "Trade",
    "alpha_flip_trades",
    "attach_benchmark",
    "basket_market_return",
    "benchmark_r",
    "bootstrap_ols",
    "build_report",
    "fit_ols",
    "flip_r_trades",
    "load_benchmark",
    "main",
    "perp_bos_short_trades",
    "render_markdown",
    "summarize_group",
    "symmetric_triangle_trades",
    "verdict",
    "window_return",
]

MAJORS = _MAJORS


@dataclass(frozen=True, slots=True)
class Trade:
    """一笔候选交易；风险以 ``risk_frac = 风险距离 / 入场价`` 归一。"""

    candidate: str
    symbol: str
    direction: int
    entry_time: int
    exit_time: int
    risk_frac: float
    r_net: float


@dataclass(frozen=True, slots=True)
class OLS:
    """带截距的一元回归。"""

    alpha: float
    beta: float
    r2: float


@dataclass(frozen=True, slots=True)
class BetaRow:
    """一个候选 × 方向口径的回归结果。"""

    candidate: str
    scope: str
    n: int
    missing: int
    mean_r: float
    mean_basket_r: float
    mean_btc_r: float
    alpha: float
    alpha_low: float
    alpha_high: float
    beta: float
    beta_low: float
    beta_high: float
    r2: float
    verdict: str
    #: (年份, n, 原始净 R 均值, 篮子基准 R 均值)
    by_year: tuple[tuple[int, int, float, float], ...]


@dataclass(frozen=True, slots=True)
class ForwardStatus:
    """候选的前向 paper 状态；只统计真实台账。"""

    candidate: str
    registered_at: int | None
    settled: int
    note: str


@dataclass(frozen=True, slots=True)
class CandidateReport:
    """一个候选的数据集、回归行与前向状态。"""

    candidate: str
    sample: str
    rows: tuple[BetaRow, ...]
    forward: ForwardStatus


def fit_ols(x: NDArray[np.float64], y: NDArray[np.float64]) -> OLS:
    """带截距最小二乘；x 无波动时 β=0、α=均值。"""
    if x.size != y.size:
        raise ValueError(f"x/y 长度不一致：{x.size} vs {y.size}")
    if x.size == 0:
        return OLS(alpha=0.0, beta=0.0, r2=0.0)
    x_mean = float(x.mean())
    y_mean = float(y.mean())
    dx = x - x_mean
    sxx = float(np.dot(dx, dx))
    if sxx <= 0.0:
        return OLS(alpha=y_mean, beta=0.0, r2=0.0)
    beta = float(np.dot(dx, y - y_mean) / sxx)
    alpha = y_mean - beta * x_mean
    residual = y - (alpha + beta * x)
    ss_res = float(np.dot(residual, residual))
    ss_tot = float(np.dot(y - y_mean, y - y_mean))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0.0 else 0.0
    return OLS(alpha=alpha, beta=beta, r2=r2)


def bootstrap_ols(
    times: NDArray[np.int64],
    x: NDArray[np.float64],
    y: NDArray[np.float64],
    *,
    block_seconds: int = BLOCK_SECONDS,
    n_boot: int = N_BOOT,
    seed: int = SEED,
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """按时间块重采样 OLS，返回 (α 区间, β 区间)；不足两个块时返回 None。"""
    if block_seconds <= 0:
        raise ValueError("block_seconds 必须为正")
    blocks = times // block_seconds
    keys = np.unique(blocks)
    if keys.size < 2:
        return None
    groups = [np.flatnonzero(blocks == key) for key in keys]
    rng = np.random.default_rng(seed)
    alphas = np.empty(n_boot, dtype=np.float64)
    betas = np.empty(n_boot, dtype=np.float64)
    for draw in range(n_boot):
        picks = rng.integers(0, keys.size, size=keys.size)
        indices = np.concatenate([groups[int(pick)] for pick in picks])
        fit = fit_ols(x[indices], y[indices])
        alphas[draw] = fit.alpha
        betas[draw] = fit.beta
    return (
        (float(np.quantile(alphas, 0.025)), float(np.quantile(alphas, 0.975))),
        (float(np.quantile(betas, 0.025)), float(np.quantile(betas, 0.975))),
    )


def window_return(
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    entry_time: int,
    exit_time: int,
) -> float | None:
    """同一窗口的收盘收益；两个时间戳都必须精确落在 K 线上。"""
    entry_index = int(np.searchsorted(times, entry_time))
    exit_index = int(np.searchsorted(times, exit_time))
    if entry_index >= times.size or exit_index >= times.size:
        return None
    if int(times[entry_index]) != entry_time or int(times[exit_index]) != exit_time:
        return None
    entry = float(close[entry_index])
    exit_value = float(close[exit_index])
    if not (isfinite(entry) and isfinite(exit_value) and entry > 0.0):
        return None
    return exit_value / entry - 1.0


def basket_market_return(
    benchmark: Mapping[str, tuple[NDArray[np.int64], NDArray[np.float64]]],
    entry_time: int,
    exit_time: int,
    *,
    symbols: Sequence[str] = _MAJORS,
) -> tuple[float, float] | None:
    """返回 (等权篮子收益, BTC 收益)；BTC 窗口缺失时无法定义基准。"""
    btc = benchmark.get("BTCUSDT")
    if btc is None:
        return None
    btc_return = window_return(btc[0], btc[1], entry_time, exit_time)
    if btc_return is None:
        return None
    values: list[float] = []
    for symbol in symbols:
        pair = benchmark.get(symbol)
        if pair is None:
            continue
        value = window_return(pair[0], pair[1], entry_time, exit_time)
        if value is not None:
            values.append(value)
    if not values:
        return None
    return float(np.mean(values)), btc_return


def benchmark_r(direction: int, market_return: float, risk_frac: float) -> float:
    """把市场收益按本笔风险折算成 R，并用交易方向定符号。"""
    if not (isfinite(risk_frac) and risk_frac > 0.0):
        raise ValueError(f"risk_frac 必须为正，实际 {risk_frac}")
    return direction * market_return / risk_frac


def attach_benchmark(
    trades: Sequence[Trade],
    benchmark: Mapping[str, tuple[NDArray[np.int64], NDArray[np.float64]]],
) -> tuple[list[Observation], int]:
    """给每笔交易配基准 R；时间不齐或风险无效的交易计入 missing。"""
    observations: list[Observation] = []
    missing = 0
    for trade in trades:
        if not (isfinite(trade.risk_frac) and trade.risk_frac > 0.0):
            missing += 1
            continue
        result = basket_market_return(benchmark, trade.entry_time, trade.exit_time)
        if result is None:
            missing += 1
            continue
        basket, btc = result
        if not (isfinite(basket) and isfinite(btc)):
            missing += 1
            continue
        observations.append(
            (
                trade,
                benchmark_r(trade.direction, basket, trade.risk_frac),
                benchmark_r(trade.direction, btc, trade.risk_frac),
            )
        )
    return observations, missing


def verdict(
    n: int,
    alpha_low: float,
    beta_high: float,
    *,
    min_n: int = MIN_N,
) -> str:
    """冻结判定：残差 alpha 必须同时满足 α 下界 > 0 与 β 上界 < 1。"""
    if n < min_n:
        return "INSUFFICIENT"
    if alpha_low > 0.0 and beta_high < 1.0:
        return "RESIDUAL_ALPHA"
    return "BETA"


def flip_r_trades(
    symbol: str,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    breakout: NDArray[np.bool_],
    trend: NDArray[np.int64],
    *,
    cost: float,
    min_index: int,
    candidate: str = "alpha_flip_4h",
) -> list[Trade]:
    """把翻转序列转成以入场 ATR 为 1R 的候选交易。"""
    trades: list[Trade] = []
    for raw in flip_trades(symbol, times, close, breakout, trend, cost=cost):
        if raw.entry_index < min_index:
            continue
        risk_price = float(atr[raw.entry_index])
        entry = float(raw.entry_price)
        if not (isfinite(risk_price) and risk_price > 0.0 and isfinite(entry) and entry > 0.0):
            continue
        trades.append(
            Trade(
                candidate=candidate,
                symbol=symbol,
                direction=raw.direction,
                entry_time=raw.entry_time,
                exit_time=raw.exit_time,
                risk_frac=risk_price / entry,
                r_net=(raw.gross - cost) * entry / risk_price,
            )
        )
    return trades


def _load_frame(market: Market, symbol: str, interval: str) -> pd.DataFrame:
    path = market_path(symbol, interval, market)
    return pd.read_parquet(path).reset_index(drop=True)


def load_benchmark(
    market: Market,
    interval: str,
    *,
    symbols: Sequence[str] = _MAJORS,
) -> Benchmark:
    """读取基准品种的收盘序列；缺失文件直接跳过。"""
    benchmark: Benchmark = {}
    for symbol in symbols:
        try:
            frame = _load_frame(market, symbol, interval)
        except FileNotFoundError:
            continue
        benchmark[symbol] = (
            frame["time"].to_numpy(dtype=np.int64),
            frame["close"].to_numpy(dtype=np.float64),
        )
    return benchmark


def alpha_flip_trades() -> list[Trade]:
    """USDM 4h AlphaTrend 翻转（与 ALPHA_FLIP_CONTEXT 同口径）。"""
    trades: list[Trade] = []
    for symbol in _MAJORS:
        frame = _load_frame(Market.USDM, symbol, "4h")
        high = frame["high"].to_numpy(dtype=np.float64)
        low = frame["low"].to_numpy(dtype=np.float64)
        close = frame["close"].to_numpy(dtype=np.float64)
        indicator = alpha_trend_indicator(
            frame, atr_multiple=_ALPHA_MULTIPLE, period=_ALPHA_PERIOD
        )
        trades.extend(
            flip_r_trades(
                symbol,
                frame["time"].to_numpy(dtype=np.int64),
                close,
                atr_series(high, low, close, period=_ALPHA_PERIOD),
                indicator["is_breakout"].to_numpy(dtype=np.bool_),
                indicator["trend"].to_numpy(dtype=np.int64),
                cost=_COST,
                min_index=_ALPHA_MIN_INDEX,
            )
        )
    return trades


def perp_bos_short_trades() -> list[Trade]:
    """USDM 4h BOS 空头（含真实资金费，仅已结算样本）。"""
    samples, _ = load_samples()
    trades: list[Trade] = []
    for sample in samples:
        if sample.direction != -1:
            continue
        trades.append(
            Trade(
                candidate="perp_bos_short_4h",
                symbol=sample.symbol,
                direction=sample.direction,
                entry_time=sample.time,
                exit_time=sample.time + sample.bars_held * _BAR_SECONDS_4H,
                risk_frac=sample.risk_pct,
                r_net=sample.r_net,
            )
        )
    return trades


def _spot_triangle_symbols() -> tuple[str, ...]:
    directory = Path(".data/klines/spot")
    symbols: list[str] = []
    for path in sorted(directory.glob("*_4h.parquet")):
        symbol = path.name.split("_")[0]
        if symbol.endswith("USDT"):
            symbols.append(symbol)
    return tuple(symbols)


def symmetric_triangle_trades() -> list[Trade]:
    """Spot 4h 对称三角形（33 个 USDT 品种，策略默认参数）。"""
    strategy = get_strategy("symmetric_triangle_breakout")
    params = resolve_params(strategy, {})
    trades: list[Trade] = []
    for symbol in _spot_triangle_symbols():
        frame = _load_frame(Market.SPOT, symbol, "4h")
        outcome = run_backtest(
            frame,
            strategy.signals(frame, params),
            Instrument.spot(symbol),
        )
        for trade in outcome.trades:
            entry = float(trade.entry_price)
            risk = trade.risk
            if trade.r_net is None or risk is None:
                continue
            if not (isfinite(entry) and entry > 0.0 and isfinite(risk) and risk > 0.0):
                continue
            trades.append(
                Trade(
                    candidate="symmetric_triangle_4h",
                    symbol=symbol,
                    direction=trade.direction,
                    entry_time=trade.entry_time,
                    exit_time=trade.exit_time,
                    risk_frac=risk / entry,
                    r_net=float(trade.r_net),
                )
            )
    return trades


def _mean(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def summarize_group(
    candidate: str,
    scope: str,
    observations: Sequence[Observation],
    *,
    missing: int = 0,
    block_seconds: int = BLOCK_SECONDS,
    n_boot: int = N_BOOT,
    seed: int = SEED,
    min_n: int = MIN_N,
) -> BetaRow:
    """一个候选 × 方向口径的 β/α 汇总。"""
    n = len(observations)
    if n == 0:
        return BetaRow(
            candidate=candidate,
            scope=scope,
            n=0,
            missing=missing,
            mean_r=0.0,
            mean_basket_r=0.0,
            mean_btc_r=0.0,
            alpha=0.0,
            alpha_low=0.0,
            alpha_high=0.0,
            beta=0.0,
            beta_low=0.0,
            beta_high=0.0,
            r2=0.0,
            verdict="INSUFFICIENT",
            by_year=(),
        )
    times = np.asarray([trade.entry_time for trade, _, _ in observations], dtype=np.int64)
    basket = np.asarray([value for _, value, _ in observations], dtype=np.float64)
    btc = np.asarray([value for _, _, value in observations], dtype=np.float64)
    r_net = np.asarray([trade.r_net for trade, _, _ in observations], dtype=np.float64)
    ols = fit_ols(basket, r_net)
    interval = bootstrap_ols(
        times,
        basket,
        r_net,
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )
    if interval is None:
        alpha_low = alpha_high = ols.alpha
        beta_low = beta_high = ols.beta
    else:
        (alpha_low, alpha_high), (beta_low, beta_high) = interval

    years: dict[int, list[tuple[float, float]]] = {}
    for trade, value, _ in observations:
        year = datetime.fromtimestamp(trade.entry_time, tz=UTC).year
        years.setdefault(year, []).append((trade.r_net, value))
    by_year = tuple(
        (
            year,
            len(values),
            _mean([item[0] for item in values]),
            _mean([item[1] for item in values]),
        )
        for year, values in sorted(years.items())
    )

    return BetaRow(
        candidate=candidate,
        scope=scope,
        n=n,
        missing=missing,
        mean_r=float(r_net.mean()),
        mean_basket_r=float(basket.mean()),
        mean_btc_r=float(btc.mean()),
        alpha=ols.alpha,
        alpha_low=alpha_low,
        alpha_high=alpha_high,
        beta=ols.beta,
        beta_low=beta_low,
        beta_high=beta_high,
        r2=ols.r2,
        verdict=verdict(n, alpha_low, beta_high, min_n=min_n),
        by_year=by_year,
    )


def _rows_for(
    candidate: str,
    trades: Sequence[Trade],
    benchmark: Benchmark,
    scopes: Sequence[tuple[str, frozenset[int] | None]],
) -> tuple[BetaRow, ...]:
    rows: list[BetaRow] = []
    for scope, directions in scopes:
        subset = [
            trade for trade in trades if directions is None or trade.direction in directions
        ]
        observations, missing = attach_benchmark(subset, benchmark)
        rows.append(
            summarize_group(candidate, scope, observations, missing=missing)
        )
    return tuple(rows)


def _span(trades: Sequence[Trade]) -> str:
    if not trades:
        return "无样本"
    start = datetime.fromtimestamp(
        min(trade.entry_time for trade in trades), tz=UTC
    ).strftime("%Y-%m")
    end = datetime.fromtimestamp(
        max(trade.exit_time for trade in trades), tz=UTC
    ).strftime("%Y-%m")
    return f"{start}→{end}（已看窗口，不能当作前向）"


def _forward_statuses() -> dict[str, ForwardStatus]:
    bos_records = load_bos_ledger()
    bos_settled = sum(
        1
        for record in bos_records.values()
        if record.funding_status == "settled" and record.net_r is not None
    )
    boundary_records = load_boundary_ledger()
    boundary_settled = sum(
        1
        for record in boundary_records.values()
        if record.status in ("stop", "target", "timeout") and record.net_r is not None
    )
    return {
        "alpha_flip_4h": ForwardStatus(
            candidate="alpha_flip_4h",
            registered_at=None,
            settled=0,
            note="无前向预注册/台账；表中样本全部是已看窗口。",
        ),
        "perp_bos_short_4h": ForwardStatus(
            candidate="perp_bos_short_4h",
            registered_at=BOS_REGISTERED_AT,
            settled=bos_settled,
            note=(
                f"前向冻结 2026-12-07；台账 {len(bos_records)} 条、已结算 {bos_settled}。"
                "207 笔回测样本属于已看窗口。"
            ),
        ),
        "symmetric_triangle_4h": ForwardStatus(
            candidate="symmetric_triangle_4h",
            registered_at=SYMMETRIC_TRIANGLE_REGISTERED_AT,
            settled=0,
            note="2026-12-03 预注册通过；paper 未启动，前向 0 笔。",
        ),
        "boundary_momentum_1h": ForwardStatus(
            candidate="boundary_momentum_1h",
            registered_at=BOUNDARY_PREREGISTERED_AT,
            settled=boundary_settled,
            note=(
                f"2026-11-02 预注册；台账 {len(boundary_records)} 条、"
                f"已结算 {boundary_settled}。"
            ),
        ),
    }


def build_report() -> list[CandidateReport]:
    """构建全部候选的回归行与前向状态。"""
    forward = _forward_statuses()

    alpha_trades = alpha_flip_trades()
    alpha_report = CandidateReport(
        candidate="alpha_flip_4h",
        sample=f"USDM 4h · 8 majors · {_span(alpha_trades)}",
        rows=_rows_for(
            "alpha_flip_4h",
            alpha_trades,
            load_benchmark(Market.USDM, "4h"),
            (("多", frozenset({1})), ("空", frozenset({-1})), ("合计", None)),
        ),
        forward=forward["alpha_flip_4h"],
    )

    bos_trades = perp_bos_short_trades()
    bos_report = CandidateReport(
        candidate="perp_bos_short_4h",
        sample=f"USDM 4h · 8 majors · {_span(bos_trades)}",
        rows=_rows_for(
            "perp_bos_short_4h",
            bos_trades,
            load_benchmark(Market.USDM, "4h"),
            (("空", None),),
        ),
        forward=forward["perp_bos_short_4h"],
    )

    triangle_trades = symmetric_triangle_trades()
    triangle_report = CandidateReport(
        candidate="symmetric_triangle_4h",
        sample=f"Spot 4h · 33 USDT · {_span(triangle_trades)}",
        rows=_rows_for(
            "symmetric_triangle_4h",
            triangle_trades,
            load_benchmark(Market.SPOT, "4h"),
            (("多", frozenset({1})), ("空", frozenset({-1})), ("合计", None)),
        ),
        forward=forward["symmetric_triangle_4h"],
    )

    boundary_report = CandidateReport(
        candidate="boundary_momentum_1h",
        sample="USDM 1h · 8 majors · 预注册后（前向台账）",
        rows=_rows_for(
            "boundary_momentum_1h",
            (),
            load_benchmark(Market.USDM, "1h"),
            (("合计", None),),
        ),
        forward=forward["boundary_momentum_1h"],
    )

    return [alpha_report, bos_report, triangle_report, boundary_report]


def _fmt(value: float, digits: int = 3) -> str:
    return f"{value:+.{digits}f}"


def _ci(low: float, high: float) -> str:
    return f"[{low:+.3f}, {high:+.3f}]"


def render_markdown(
    reports: Sequence[CandidateReport],
    *,
    generated_at: str,
) -> str:
    """渲染诊断报告。"""
    lines = [
        "# 候选 Beta 归因与前向状态（Tier 1 诊断）",
        "",
        "- 问题：候选的净 R 是残差 alpha，还是同期市场 beta？",
        (
            "- 基准：同一入场→出场 K 线窗口，8 主流等权篮子；按本笔 "
            "`risk_frac` 折算成 R，并用交易方向定符号。"
        ),
        (
            "- 回归：`strategy_R ~ α + β · benchmark_R`；CI 为 30 天块重采样 "
            f"{N_BOOT} 次的 2.5%/97.5% 分位。"
        ),
        (
            "- 判定（冻结）：α 的 95% CI 下界 > 0 且 β 的 95% CI 上界 < 1 → "
            "`RESIDUAL_ALPHA`；否则 `BETA`；n < 30 → `INSUFFICIENT`。"
        ),
        "- 本报告是诊断：不写 evidence、不改 Tier、不产候选。",
        f"- 生成于：{generated_at}",
        "",
        "## 总表",
        "",
        "| 候选 | 口径 | n | 缺基准 | 原始净 R | 篮子基准 R | α（95% CI） | β（95% CI） | R² | 结论 |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |",
    ]
    for report in reports:
        for row in report.rows:
            lines.append(
                f"| {row.candidate} | {row.scope} | {row.n} | {row.missing} | "
                f"{_fmt(row.mean_r)} | {_fmt(row.mean_basket_r)} | "
                f"{_fmt(row.alpha)} {_ci(row.alpha_low, row.alpha_high)} | "
                f"{_fmt(row.beta)} {_ci(row.beta_low, row.beta_high)} | "
                f"{row.r2:.3f} | {row.verdict} |"
            )

    lines.extend(
        [
            "",
            "## 数据集与前向 paper 状态",
            "",
            "| 候选 | 数据集 | 预注册 / 冻结 | 台账已结算 | 说明 |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )
    for report in reports:
        status = report.forward
        registered = (
            "—"
            if status.registered_at is None
            else datetime.fromtimestamp(status.registered_at, tz=UTC).strftime("%Y-%m-%d")
        )
        lines.append(
            f"| {report.candidate} | {report.sample} | {registered} | "
            f"{status.settled} | {status.note} |"
        )

    lines.extend(["", "## 分年（原始净 R / 篮子基准 R）", ""])
    for report in reports:
        for row in report.rows:
            if row.scope != "合计" and len(report.rows) > 1:
                continue
            if not row.by_year:
                lines.append(f"- {report.candidate}：无样本。")
                continue
            parts = [
                f"{year}（n={count}）{_fmt(mean_r)} / {_fmt(mean_basket)}"
                for year, count, mean_r, mean_basket in row.by_year
            ]
            lines.append(f"- {report.candidate}： " + "；".join(parts))

    lines.extend(
        [
            "",
            "## 边界",
            "",
            (
                "- 基准是持有收益，不含无需交易的成本；它衡量的是方向暴露，"
                "不是可交易组合。"
            ),
            (
                "- 回归把每笔交易的风险归一成 1R，但不同候选的 R 定义不同："
                "翻转/三角按 ATR 或结构止损，BOS 含资金费。"
            ),
            (
                "- 时间块重采样只吸收部分重叠相关性；跨品种同涨同跌仍会让 CI 偏窄，"
                "因此不能把 `RESIDUAL_ALPHA` 当作上线许可。"
            ),
            (
                "- 前向 n 只来自真实台账；回测里预注册之后的 K 线仍属于已看窗口，"
                "不计入前向。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="候选策略 Beta 归因诊断")
    parser.parse_args(list(argv) if argv is not None else None)
    reports = build_report()
    generated_at = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": generated_at,
        "freeze": {
            "benchmark": "8 majors equal weight, same entry->exit bar window",
            "risk_unit": "risk_frac = risk_price / entry_price",
            "block_seconds": BLOCK_SECONDS,
            "n_boot": N_BOOT,
            "seed": SEED,
            "min_n": MIN_N,
            "verdict": "alpha_low > 0 and beta_high < 1 -> RESIDUAL_ALPHA else BETA",
        },
        "candidates": [asdict(report) for report in reports],
    }
    json_path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown_path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    markdown_path.write_text(
        render_markdown(reports, generated_at=generated_at), encoding="utf-8"
    )
    for report in reports:
        for row in report.rows:
            print(
                f"{row.candidate:<24} {row.scope:<2} n={row.n:>4} "
                f"R={row.mean_r:+.3f} bench={row.mean_basket_r:+.3f} "
                f"alpha={row.alpha:+.3f} [{row.alpha_low:+.3f},{row.alpha_high:+.3f}] "
                f"beta={row.beta:+.3f} [{row.beta_low:+.3f},{row.beta_high:+.3f}] "
                f"r2={row.r2:.2f} -> {row.verdict}"
            )
    print(f"written: {markdown_path}")


if __name__ == "__main__":
    main()
