"""小资金滚仓前沿：风险恒定加仓 / 浮盈加仓 / 单层 / 随机对照。

描述性实验，规格见 `.memory/49-preregistration-roll-pyramid.md`
（`roll-pyramid-v1`，指纹 `4e1777ba0a0d62bd`）。

它回答的不是"这个策略能不能赚钱"，而是三个结构问题：

1. 加仓后把止损抬到均价（风险恒定）与止损不动（风险叠加）相比，单轮 R 的形状差多少？
2. 在同样的单轮风险 `f` 下，金字塔能否提高"先到 2x"的概率？
3. "一年十倍"需要多大的 `f`，代价是多大的先腰斩概率？

所有结果都是单仓位、4h、含成本与资金费的描述性统计，不进入 `evidence/`，
不消费 holdout 台账，不产出候选。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.atr import atr_series, ema_series
from .corpus import usdm_path

__all__ = [
    "SPEC_FINGERPRINT",
    "Arm",
    "ArmStats",
    "Campaign",
    "Frame",
    "FrontierCell",
    "PathResult",
    "Spec",
    "arm_stats",
    "bootstrap_frontier",
    "evaluate",
    "load_frame",
    "main",
    "render_markdown",
    "run_symbol",
    "simulate_account",
]

SPEC_FINGERPRINT = "4e1777ba0a0d62bd"

SYMBOLS: Final[tuple[str, ...]] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)

OUTPUT_DIR: Final[Path] = Path(".data/trade-review")
OUTPUT_STEM: Final[str] = "ROLL_PYRAMID"


class Arm(StrEnum):
    """四个对照臂。"""

    CAPPED = "capped"
    ADDITIVE = "additive"
    SINGLE = "single"
    CONTROL = "control"


@dataclass(frozen=True, slots=True)
class Spec:
    """冻结规格；改动任一字段都必须换指纹并重写预注册。"""

    interval: str = "4h"
    ema_period: int = 200
    breakout_bars: int = 20
    atr_period: int = 8
    stop_atr: float = 2.0
    add_step_r: float = 1.0
    max_layers: int = 4
    fee: float = 0.0005
    slippage: float = 0.0002
    start: str = "2021-01-01"
    end: str = "2026-12-01"
    symbols: tuple[str, ...] = SYMBOLS
    risk_levels: tuple[float, ...] = (0.005, 0.01, 0.02, 0.03, 0.05, 0.10)
    targets: tuple[float, ...] = (2.0, 5.0, 10.0)
    ruin_level: float = 0.5
    bootstrap_paths: int = 1_000
    bootstrap_horizon: int = 400
    bootstrap_block: int = 10
    seed: int = 20261208

    def fingerprint(self) -> str:
        """规格的稳定指纹。"""
        payload = "|".join(
            [
                "roll-pyramid-v1",
                self.interval,
                f"{self.start}..{self.end}",
                f"ema{self.ema_period}",
                f"donchian{self.breakout_bars}",
                f"atr{self.atr_period}",
                f"stop{self.stop_atr}",
                f"add{self.add_step_r}R",
                f"layers{self.max_layers}",
                f"fee{self.fee * 10_000:g}bp",
                f"slip{self.slippage * 10_000:g}bp",
                "funding=actual",
                "slot=single",
                f"f={self.risk_levels[0]:.3f}..{self.risk_levels[-1]:.2f}",
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class Frame:
    """一个品种的 4h 数组；指标在切片前算好，避免 warmup 被截断。"""

    symbol: str
    times: NDArray[np.int64]
    open: NDArray[np.float64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    atr: NDArray[np.float64]
    ema: NDArray[np.float64]
    prev_high: NDArray[np.float64]
    prev_low: NDArray[np.float64]
    funding: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class Campaign:
    """一轮：首层入场到全部平仓。R 以入场时风险为 1。"""

    symbol: str
    direction: int
    entry_index: int
    entry_time: int
    exit_index: int
    exit_time: int
    layers: int
    r_gross: float
    cost_r: float
    funding_r: float
    r_net: float
    exit_reason: str
    entry_price: float
    exit_price: float
    stop_price: float


@dataclass(frozen=True, slots=True)
class PathResult:
    """单仓位、风险 f 的复利路径。"""

    risk: float
    terminal: float
    max_drawdown: float
    taken: int
    skipped: int
    ruined: bool


@dataclass(frozen=True, slots=True)
class FrontierCell:
    """某臂、某 f、某目标的首达统计。"""

    risk: float
    target: float
    hit_rate: float
    ruin_rate: float
    median_steps: float | None


@dataclass(frozen=True, slots=True)
class ArmStats:
    """单轮 R 的分布与账户摘要（f = 1% 的单仓位路径）。"""

    arm: str
    n: int
    mean: float
    ci_low: float
    ci_high: float
    median: float
    win_rate: float
    profit_factor: float | None
    max_drawdown: float
    breadth: int
    concentration: float | None
    cost_mean: float
    funding_mean: float
    clusters: int
    layers: dict[int, int]
    exits: dict[str, int]
    yearly: dict[int, float]


def _finite(*values: float) -> bool:
    return all(math.isfinite(v) for v in values)


def _entry_direction(frame: Frame, index: int) -> int | None:
    """收盘同时满足趋势侧与 20 根突破才给方向。"""
    close = float(frame.close[index])
    ema = float(frame.ema[index])
    atr = float(frame.atr[index])
    high = float(frame.prev_high[index])
    low = float(frame.prev_low[index])
    if not _finite(close, ema, atr, high, low) or atr <= 0.0:
        return None
    if close > ema and close > high:
        return 1
    if close < ema and close < low:
        return -1
    return None


def _simulate_from(
    frame: Frame,
    entry_index: int,
    direction: int,
    spec: Spec,
    arm: Arm,
) -> tuple[Campaign, int]:
    """从 entry_index 收盘开首层，返回本轮结果与出场根。"""
    atr = float(frame.atr[entry_index])
    risk_unit = spec.stop_atr * atr
    qty = 1.0 / risk_unit
    entry_price = float(frame.close[entry_index])
    stop = entry_price - direction * risk_unit
    initial_stop = stop
    last_fill = entry_price
    layer_prices: list[float] = [entry_price]
    layer_qty = [qty]
    layers = 1
    funding_r = 0.0
    n = len(frame.close)

    exit_index = n - 1
    exit_price = float(frame.close[-1])
    reason = "end"

    for i in range(entry_index + 1, n):
        open_price = float(frame.open[i])
        high = float(frame.high[i])
        low = float(frame.low[i])
        close = float(frame.close[i])

        # 1) 跳空越过止损：按开盘价成交
        if direction > 0 and open_price < stop:
            exit_index, exit_price, reason = i, open_price, "gap"
            break
        if direction < 0 and open_price > stop:
            exit_index, exit_price, reason = i, open_price, "gap"
            break

        # 2) 资金费：多头付正费率，空头收正费率
        funding_r += -direction * float(frame.funding[i]) * layers * qty * close

        # 3) 盘中触及止损
        if direction > 0 and low <= stop:
            exit_index, exit_price, reason = i, stop, "stop"
            break
        if direction < 0 and high >= stop:
            exit_index, exit_price, reason = i, stop, "stop"
            break

        # 4) 收盘穿越 EMA：趋势结束
        ema = float(frame.ema[i])
        if _finite(ema):
            if direction > 0 and close < ema:
                exit_index, exit_price, reason = i, close, "trend"
                break
            if direction < 0 and close > ema:
                exit_index, exit_price, reason = i, close, "trend"
                break

        # 5) 加仓：相对上一笔成交价再走满 1R
        if (
            arm is not Arm.SINGLE
            and arm is not Arm.CONTROL
            and layers < spec.max_layers
            and direction * (close - last_fill) >= spec.add_step_r * risk_unit
        ):
            layer_prices.append(close)
            layer_qty.append(qty)
            layers += 1
            last_fill = close
            if arm is Arm.CAPPED:
                stop = float(np.mean(layer_prices))

    gross = direction * sum(
        q * (exit_price - price) for q, price in zip(layer_qty, layer_prices, strict=True)
    )
    entry_notional = sum(q * price for q, price in zip(layer_qty, layer_prices, strict=True))
    exit_notional = sum(layer_qty) * exit_price
    cost = (spec.fee + spec.slippage) * (entry_notional + exit_notional)
    campaign = Campaign(
        symbol=frame.symbol,
        direction=direction,
        entry_index=entry_index,
        entry_time=int(frame.times[entry_index]),
        exit_index=exit_index,
        exit_time=int(frame.times[exit_index]),
        layers=layers,
        r_gross=gross,
        cost_r=cost,
        funding_r=funding_r,
        r_net=gross - cost + funding_r,
        exit_reason=reason,
        entry_price=entry_price,
        exit_price=exit_price,
        stop_price=initial_stop,
    )
    return campaign, exit_index


def run_symbol(frame: Frame, spec: Spec, arm: Arm) -> list[Campaign]:
    """逐品种扫描；同一品种同时只持有一轮，平仓后下一根才允许再入场。"""
    campaigns: list[Campaign] = []
    index = 0
    n = len(frame.close)
    while index < n:
        direction = _entry_direction(frame, index)
        if direction is None:
            index += 1
            continue
        campaign, exit_index = _simulate_from(frame, index, direction, spec, arm)
        campaigns.append(campaign)
        index = exit_index + 1
    return campaigns


def control_campaigns(
    frame: Frame,
    spec: Spec,
    directions: list[int],
    lo: int,
    hi: int,
    rng: np.random.Generator,
) -> list[Campaign]:
    """与实测入场同数量、同方向分布的随机入场（单层）。"""
    if not directions or hi <= lo:
        return []
    out: list[Campaign] = []
    for direction in directions:
        index = int(rng.integers(lo, hi))
        atr = float(frame.atr[index])
        if not _finite(atr) or atr <= 0.0:
            continue
        campaign, _ = _simulate_from(frame, index, direction, spec, Arm.CONTROL)
        out.append(campaign)
    return out


def simulate_account(campaigns: list[Campaign], risk: float) -> PathResult:
    """单仓位复利：按入场时间排序，未平仓时跳过新信号。"""
    ordered = sorted(campaigns, key=lambda c: (c.entry_time, c.symbol))
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    free_at = -1
    taken = 0
    skipped = 0
    ruined = False
    for campaign in ordered:
        if campaign.entry_time < free_at:
            skipped += 1
            continue
        equity *= 1.0 + risk * campaign.r_net
        taken += 1
        free_at = campaign.exit_time
        if equity <= 0.0:
            ruined = True
            equity = 0.0
            break
        peak = max(peak, equity)
        max_dd = max(max_dd, 1.0 - equity / peak)
    return PathResult(
        risk=risk,
        terminal=equity,
        max_drawdown=max_dd,
        taken=taken,
        skipped=skipped,
        ruined=ruined,
    )


def _block_sample(
    values: NDArray[np.float64],
    rng: np.random.Generator,
    horizon: int,
    block: int,
) -> NDArray[np.float64]:
    """循环块重采样，保留一部分顺序结构。"""
    n = int(values.size)
    need = max(1, math.ceil(horizon / block))
    starts = rng.integers(0, n, size=need)
    offsets = np.arange(block)
    picks = (starts[:, None] + offsets[None, :]) % n
    return values[picks.reshape(-1)[:horizon]]


def bootstrap_frontier(
    values: NDArray[np.float64],
    spec: Spec,
    *,
    risk: float,
    target: float,
    rng: np.random.Generator,
    paths: int | None = None,
) -> FrontierCell:
    """块重采样后跑单仓位复利，统计先到目标 vs 先跌破 ruin。"""
    horizon = spec.bootstrap_horizon
    total = spec.bootstrap_paths if paths is None else paths
    if values.size == 0:
        return FrontierCell(
            risk=risk,
            target=target,
            hit_rate=0.0,
            ruin_rate=0.0,
            median_steps=None,
        )
    hits = 0
    ruins = 0
    steps: list[int] = []
    for _ in range(total):
        sample = _block_sample(values, rng, horizon, spec.bootstrap_block)
        equity = 1.0
        for step, value in enumerate(sample, start=1):
            equity *= 1.0 + risk * float(value)
            if equity <= spec.ruin_level:
                ruins += 1
                break
            if equity >= target:
                hits += 1
                steps.append(step)
                break
    median = float(np.median(steps)) if steps else None
    return FrontierCell(
        risk=risk,
        target=target,
        hit_rate=hits / total,
        ruin_rate=ruins / total,
        median_steps=median,
    )


def _quarter(timestamp: int) -> tuple[int, int]:
    moment = datetime.fromtimestamp(timestamp, tz=UTC)
    return moment.year, (moment.month - 1) // 3 + 1


def _cluster_ci(
    campaigns: list[Campaign],
    *,
    iterations: int = 2_000,
    seed: int = 7,
) -> tuple[float, float, int]:
    """按季度聚类的 bootstrap 95% 区间。

    8 个品种在同一周一起突破，逐轮独立会把有效样本高估一个数量级；
    以季度为簇重采样，至少把"同一段趋势里的多轮"算作一个观测。
    """
    groups: dict[tuple[int, int], list[float]] = {}
    for campaign in campaigns:
        groups.setdefault(_quarter(campaign.entry_time), []).append(campaign.r_net)
    keys = sorted(groups)
    if not keys:
        return 0.0, 0.0, 0
    rng = np.random.default_rng(seed)
    means = np.empty(iterations, dtype=np.float64)
    for i in range(iterations):
        picks = rng.integers(0, len(keys), size=len(keys))
        pooled = [
            value
            for pick in picks
            for value in groups[keys[int(pick)]]
        ]
        means[i] = float(np.mean(pooled))
    return (
        float(np.percentile(means, 2.5)),
        float(np.percentile(means, 97.5)),
        len(keys),
    )


def taken_campaigns(campaigns: list[Campaign]) -> list[Campaign]:
    """单仓位实际会做的那些轮（跳过持仓期内的新信号）。"""
    ordered = sorted(campaigns, key=lambda c: (c.entry_time, c.symbol))
    out: list[Campaign] = []
    free_at = -1
    for campaign in ordered:
        if campaign.entry_time < free_at:
            continue
        out.append(campaign)
        free_at = campaign.exit_time
    return out


def arm_stats(
    campaigns: list[Campaign],
    *,
    risk: float,
    arm: Arm,
) -> ArmStats:
    """单轮分布 + f 的单仓位账户摘要。"""
    values = np.asarray([c.r_net for c in campaigns], dtype=np.float64)
    by_symbol: dict[str, float] = {}
    by_year: dict[int, list[float]] = {}
    for campaign in campaigns:
        by_symbol[campaign.symbol] = by_symbol.get(campaign.symbol, 0.0) + campaign.r_net
        year = datetime.fromtimestamp(campaign.entry_time, tz=UTC).year
        by_year.setdefault(year, []).append(campaign.r_net)
    ordered = np.sort(values)[::-1]
    top_n = max(1, math.ceil(values.size * 0.05)) if values.size else 0
    positive = float(values[values > 0.0].sum())
    negative = float(-values[values < 0.0].sum())
    concentration = (
        float(ordered[:top_n].sum()) / float(values.sum())
        if values.sum() > 0.0 and top_n > 0
        else None
    )
    path = simulate_account(campaigns, risk)
    low, high, clusters = _cluster_ci(campaigns)
    return ArmStats(
        arm=arm.value,
        n=int(values.size),
        mean=float(values.mean()) if values.size else 0.0,
        ci_low=low,
        ci_high=high,
        median=float(np.median(values)) if values.size else 0.0,
        win_rate=float((values > 0.0).mean()) if values.size else 0.0,
        profit_factor=positive / negative if negative > 0.0 else None,
        max_drawdown=path.max_drawdown,
        breadth=sum(1 for value in by_symbol.values() if value > 0.0),
        concentration=concentration,
        cost_mean=float(np.mean([c.cost_r for c in campaigns])) if campaigns else 0.0,
        funding_mean=float(np.mean([c.funding_r for c in campaigns])) if campaigns else 0.0,
        clusters=clusters,
        layers=dict(sorted(Counter(c.layers for c in campaigns).items())),
        exits=dict(sorted(Counter(c.exit_reason for c in campaigns).items())),
        yearly={
            year: float(np.mean(items)) for year, items in sorted(by_year.items())
        },
    )


def _funding_per_bar(
    times: NDArray[np.int64],
    symbol: str,
    *,
    data_dir: Path = Path(".data"),
) -> NDArray[np.float64]:
    """把 8h 资金费累加到每根 4h bar 的 (上一根, 本根] 区间。"""
    path = data_dir / "funding" / f"{symbol}.parquet"
    if not path.exists():
        return np.zeros(times.size, dtype=np.float64)
    frame = pd.read_parquet(path)
    f_times = frame["time"].to_numpy(dtype=np.int64)
    rates = frame["rate"].to_numpy(dtype=np.float64)
    cumulative = np.zeros(rates.size + 1, dtype=np.float64)
    np.cumsum(rates, out=cumulative[1:])
    upper = np.searchsorted(f_times, times, side="right")
    lower = np.zeros(times.size, dtype=np.intp)
    lower[1:] = np.searchsorted(f_times, times[:-1], side="right")
    return cumulative[upper] - cumulative[lower]


def load_frame(symbol: str, spec: Spec) -> Frame | None:
    """读全量历史、先算指标再按窗口切片，保证 EMA200 的 warmup 正确。"""
    path = usdm_path(symbol, spec.interval)
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    if raw.empty:
        return None
    times = raw["time"].to_numpy(dtype=np.int64)
    open_ = raw["open"].to_numpy(dtype=np.float64)
    high = raw["high"].to_numpy(dtype=np.float64)
    low = raw["low"].to_numpy(dtype=np.float64)
    close = raw["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, spec.atr_period)
    ema = ema_series(close, spec.ema_period)
    prev_high = (
        pd.Series(high).rolling(spec.breakout_bars).max().shift(1).to_numpy(dtype=np.float64)
    )
    prev_low = (
        pd.Series(low).rolling(spec.breakout_bars).min().shift(1).to_numpy(dtype=np.float64)
    )
    funding = _funding_per_bar(times, symbol)
    start = int(pd.Timestamp(spec.start, tz=UTC).timestamp())
    end = int(pd.Timestamp(spec.end, tz=UTC).timestamp())
    mask = (times >= start) & (times < end)
    if int(mask.sum()) < 500:
        return None
    return Frame(
        symbol=symbol,
        times=times[mask],
        open=open_[mask],
        high=high[mask],
        low=low[mask],
        close=close[mask],
        atr=atr[mask],
        ema=ema[mask],
        prev_high=prev_high[mask],
        prev_low=prev_low[mask],
        funding=funding[mask],
    )


def _frontier(
    campaigns: list[Campaign],
    spec: Spec,
) -> dict[float, dict[float, FrontierCell]]:
    """每档 f：真实路径 + 每个目标的首达概率。"""
    values = np.asarray(
        [c.r_net for c in taken_campaigns(campaigns)], dtype=np.float64
    )
    out: dict[float, dict[float, FrontierCell]] = {}
    for risk in spec.risk_levels:
        rng = np.random.default_rng(spec.seed + int(risk * 1_000_000))
        cells: dict[float, FrontierCell] = {}
        for target in spec.targets:
            cells[target] = bootstrap_frontier(
                values, spec, risk=risk, target=target, rng=rng
            )
        out[risk] = cells
    return out


@dataclass(frozen=True, slots=True)
class Experiment:
    """完整结果，供渲染与 JSON 复用。"""

    spec: Spec
    window: tuple[str, str]
    stats: dict[str, ArmStats]
    paths: dict[str, dict[float, PathResult]]
    frontier: dict[str, dict[float, dict[float, FrontierCell]]]
    took: dict[str, int]


def evaluate(spec: Spec | None = None) -> Experiment:
    """跑四个臂并返回全部结果。"""
    active = Spec() if spec is None else spec
    frames: dict[str, Frame] = {}
    for symbol in active.symbols:
        frame = load_frame(symbol, active)
        if frame is not None:
            frames[symbol] = frame
    if not frames:
        raise RuntimeError("没有可用的 4h 数据")

    campaigns: dict[str, list[Campaign]] = {}
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE):
        pooled: list[Campaign] = []
        for frame in frames.values():
            pooled.extend(run_symbol(frame, active, arm))
        campaigns[arm.value] = sorted(pooled, key=lambda c: (c.entry_time, c.symbol))

    rng = np.random.default_rng(active.seed)
    single = campaigns[Arm.SINGLE.value]
    controls: list[Campaign] = []
    for symbol, frame in frames.items():
        subset = [c for c in single if c.symbol == symbol]
        if not subset:
            continue
        lo = max(0, min(c.entry_index for c in subset) - 200)
        hi = min(len(frame.close) - 2, max(c.entry_index for c in subset) + 200)
        controls.extend(
            control_campaigns(
                frame,
                active,
                [c.direction for c in subset],
                lo,
                hi,
                rng,
            )
        )
    campaigns[Arm.CONTROL.value] = sorted(
        controls, key=lambda c: (c.entry_time, c.symbol)
    )

    stats = {
        arm: arm_stats(items, risk=0.01, arm=Arm(arm))
        for arm, items in campaigns.items()
    }
    paths = {
        arm: {
            risk: simulate_account(items, risk)
            for risk in active.risk_levels
        }
        for arm, items in campaigns.items()
    }
    frontier = {
        arm: _frontier(items, active) for arm, items in campaigns.items()
    }
    window = (active.start, active.end)
    return Experiment(
        spec=active,
        window=window,
        stats=stats,
        paths=paths,
        frontier=frontier,
        took={arm: len(items) for arm, items in campaigns.items()},
    )


def _fmt(value: float | None, digits: int = 2) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value:.{digits}f}"


def render_markdown(result: Experiment) -> str:
    """渲染报告；只陈述数字，不写结论。"""
    lines: list[str] = [
        "# 小资金滚仓前沿（roll-pyramid-v1）",
        "",
        "> 描述性实验，不是证据：全样本 2021–2026，不消费 holdout，不产出候选。",
        f"> 规格指纹 `{result.spec.fingerprint()}`；窗口 {result.window[0]} → {result.window[1]}。",
        "",
        "## 口径",
        "",
        "- 4h、8 个 USDM 永续；EMA200 定方向，20 根突破入场；止损 2×ATR(8)。",
        (
            "- 加仓间距 1R（= 2×ATR），最多 4 层；`capped` 加仓后止损抬到均价，"
            "`additive` 止损不动，`single` 不加仓，`control` 随机入场。"
        ),
        "- 成本单边 7bp（5bp 手续费 + 2bp 滑点）；资金费按实际 8h 费率逐根结算。",
        "- 单仓位复利：按入场时间排序，持仓期间跳过新信号；`f` 为每轮风险占权益。",
        "- 回撤按已实现权益计算，不含浮盈回吐；本模拟没有保证金/强平模型，高 `f` 的真实路径更差。",
        "- 置信区间按季度聚类 bootstrap（8 个品种常在同一周一起突破，逐轮独立会高估样本）。",
        (
            "- 首达概率来自块 bootstrap（块 = 10 轮，1,000 条路径 × 400 轮），"
            "样本为单仓位实际会做的那些轮；失败定义为先跌破起始权益的 50%。"
        ),
        "- 400 轮 ≈ 12.7 年（按 single 实际 189 轮 / 6 年折算），不是 6 年结果。",
        "",
        "## 单轮结果（f = 1% 账户）",
        "",
        "| 臂 | n | 季度簇 | 均值R | 95% CI | 中位R | 胜率 | PF | 已实现回撤 | 广度 | 前5%占净利 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE, Arm.CONTROL):
        stat = result.stats[arm.value]
        lines.append(
            f"| {arm.value} | {stat.n} | {stat.clusters} | {stat.mean:+.3f} | "
            f"[{stat.ci_low:+.3f}, {stat.ci_high:+.3f}] | {stat.median:+.3f} | "
            f"{stat.win_rate:.1%} | {_fmt(stat.profit_factor)} | "
            f"{stat.max_drawdown:.1%} | {stat.breadth}/8 | "
            f"{_fmt(stat.concentration, 3)} |"
        )

    lines += [
        "",
        "| 臂 | 均摊成本R | 均摊资金费R |",
        "| --- | ---: | ---: |",
    ]
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE, Arm.CONTROL):
        stat = result.stats[arm.value]
        lines.append(f"| {arm.value} | {stat.cost_mean:.3f} | {stat.funding_mean:+.3f} |")

    lines += [
        "",
        "## 分年均值 R",
        "",
        "| 臂 | " + " | ".join(str(year) for year in range(2021, 2027)) + " |",
        "| --- | " + " | ".join("---:" for _ in range(2021, 2027)) + " |",
    ]
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE, Arm.CONTROL):
        stat = result.stats[arm.value]
        cells = " | ".join(
            f"{stat.yearly.get(year, float('nan')):+.2f}" for year in range(2021, 2027)
        )
        lines.append(f"| {arm.value} | {cells} |")

    lines += ["", "## 层数与出场", "", "| 臂 | 层数分布 | 出场原因 |", "| --- | --- | --- |"]
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE, Arm.CONTROL):
        stat = result.stats[arm.value]
        layers = " / ".join(f"{k}层 {v}" for k, v in stat.layers.items())
        exits = " / ".join(f"{k} {v}" for k, v in stat.exits.items())
        lines.append(f"| {arm.value} | {layers} | {exits} |")

    lines += [
        "",
        "## 单仓位真实路径（按时间顺序，已实现权益）",
        "",
        "| 臂 | f | 期末倍数 | 最大回撤 | 开仓 | 跳过 | 权益≤0 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE, Arm.CONTROL):
        for risk in result.spec.risk_levels:
            path = result.paths[arm.value][risk]
            lines.append(
                f"| {arm.value} | {risk:.1%} | {path.terminal:.2f}x | "
                f"{path.max_drawdown:.1%} | {path.taken} | {path.skipped} | "
                f"{'是' if path.ruined else '否'} |"
            )

    lines += [
        "",
        "## 首达概率（块 bootstrap）",
        "",
        "| 臂 | f | P(2x) | P(5x) | P(10x) | P(先−50%) | 到2x中位轮数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm in (Arm.CAPPED, Arm.ADDITIVE, Arm.SINGLE, Arm.CONTROL):
        for risk in result.spec.risk_levels:
            cells = result.frontier[arm.value][risk]
            hit2 = cells[2.0]
            lines.append(
                f"| {arm.value} | {risk:.1%} | {hit2.hit_rate:.1%} | "
                f"{cells[5.0].hit_rate:.1%} | {cells[10.0].hit_rate:.1%} | "
                f"{hit2.ruin_rate:.1%} | {_fmt(hit2.median_steps, 1)} |"
            )

    lines += [
        "",
        "## 读数",
        "",
        (
            f"- 单轮样本：capped {result.stats['capped'].n} / "
            f"additive {result.stats['additive'].n} / single {result.stats['single'].n} / "
            f"control {result.stats['control'].n}。"
        ),
        (
            f"- 单仓位实际开仓（f=1%）：capped "
            f"{result.paths['capped'][0.01].taken} / "
            f"additive {result.paths['additive'][0.01].taken} / "
            f"single {result.paths['single'][0.01].taken} / "
            f"control {result.paths['control'][0.01].taken}；其余信号因持仓被跳过。"
        ),
        "- 所有数字都在 `.data/trade-review/ROLL_PYRAMID.json`；本文件不写结论。",
        "",
    ]
    return "\n".join(lines)


def _to_json(result: Experiment) -> dict[str, object]:
    return {
        "spec": {
            **asdict(result.spec),
            "fingerprint": result.spec.fingerprint(),
        },
        "window": list(result.window),
        "stats": {arm: asdict(stat) for arm, stat in result.stats.items()},
        "paths": {
            arm: {str(risk): asdict(path) for risk, path in items.items()}
            for arm, items in result.paths.items()
        },
        "frontier": {
            arm: {
                str(risk): {str(target): asdict(cell) for target, cell in cells.items()}
                for risk, cells in items.items()
            }
            for arm, items in result.frontier.items()
        },
        "took": result.took,
        "generated_at": datetime.now(UTC).isoformat(),
    }


def write_report(result: Experiment) -> tuple[Path, Path]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    md_path = OUTPUT_DIR / f"{OUTPUT_STEM}.md"
    json_path = OUTPUT_DIR / f"{OUTPUT_STEM}.json"
    md_path.write_text(render_markdown(result), encoding="utf-8")
    json_path.write_text(
        json.dumps(_to_json(result), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return md_path, json_path


def main() -> None:
    result = evaluate()
    md_path, json_path = write_report(result)
    print(render_markdown(result))
    print(f"报告：{md_path} / {json_path}")


if __name__ == "__main__":
    main()
