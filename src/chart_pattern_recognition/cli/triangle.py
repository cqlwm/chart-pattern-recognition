"""对称三角形跌破统计：首次/二次跌破、假突破过滤、结构/2R 目标。

纯函数：行情、折点、形态与 ATR 全部由调用方传入；不读缓存、不写证据、不调参。
CLI 只负责把多个品种的 `Summary` 拼成报告。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.patterns import PatternDirection, PatternKind, PatternMatch
from ..core.zigzag import PivotKind

_EPS = 1e-12


class TriangleRule(StrEnum):
    """入场规则。"""

    FIRST_BREAK = "first_break"
    SECOND_BREAK = "second_break"
    SECOND_BREAK_UTAD = "second_break_utad"


class TargetMode(StrEnum):
    """目标口径：形态前极值 / 固定 2R。"""

    STRUCTURAL = "structural"
    TWO_R = "2r"


class FillMode(StrEnum):
    """成交口径：在跌破位挂单 / 等收盘确认。"""

    LEVEL = "level"
    CLOSE = "close"


class ExitReason(StrEnum):
    """屏障结果。"""

    STOP = "stop"
    TARGET = "target"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class TriangleSpec:
    """统计口径；所有参数显式冻结，不在样本上二次搜索。"""

    rule: TriangleRule = TriangleRule.SECOND_BREAK_UTAD
    target: TargetMode = TargetMode.STRUCTURAL
    fill: FillMode = FillMode.LEVEL
    min_rr: float = 1.0
    min_risk_atr: float = 1.0
    max_hold_bars: int = 288
    first_break_window: int = 60
    second_break_window: int = 96
    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if self.min_rr < 0.0:
            raise ValueError("min_rr 不能为负")
        if self.min_risk_atr <= 0.0:
            raise ValueError("min_risk_atr 必须为正")
        if self.max_hold_bars <= 0:
            raise ValueError("max_hold_bars 必须为正")
        if self.first_break_window <= 0 or self.second_break_window <= 0:
            raise ValueError("突破窗口必须为正")

    @property
    def round_trip_cost(self) -> float:
        return 2.0 * (self.fee + self.slippage)


DEFAULT_TRIANGLE_SPEC = TriangleSpec()


@dataclass(frozen=True, slots=True)
class TriangleSignal:
    """一个可成交的三角形信号。"""

    symbol: str
    pattern_id: str
    direction: int
    rule: TriangleRule
    entry_index: int
    entry_time: int
    entry_price: float
    stop: float
    target: float
    risk: float
    atr: float
    first_break_index: int
    second_break_index: int | None
    utad: bool

    @property
    def plan_rr(self) -> float:
        return abs(self.target - self.entry_price) / self.risk

    @property
    def risk_pct(self) -> float:
        return self.risk / self.entry_price


@dataclass(frozen=True, slots=True)
class TriangleTrade:
    """信号 + 屏障结果。"""

    signal: TriangleSignal
    exit_index: int
    exit_price: float
    reason: ExitReason
    target_hit: bool
    bars_held: int

    def r_gross(self) -> float:
        return self.signal.direction * (
            self.exit_price - self.signal.entry_price
        ) / self.signal.risk

    def cost_r(self, spec: TriangleSpec) -> float:
        return self.signal.entry_price * spec.round_trip_cost / self.signal.risk

    def r_net(self, spec: TriangleSpec) -> float:
        return self.r_gross() - self.cost_r(spec)

    @property
    def month(self) -> str:
        return datetime.fromtimestamp(self.signal.entry_time, tz=UTC).strftime("%Y-%m")


@dataclass(frozen=True, slots=True)
class TriangleSummary:
    """一组交易的聚合指标。"""

    n: int
    win_rate: float
    target_rate: float
    mean_r: float
    median_r: float
    avg_win: float
    avg_loss: float
    payoff: float
    profit_factor: float
    plan_rr: float
    risk_pct: float
    cost_r: float
    ci_low: float
    ci_high: float
    months: int
    stop_rate: float
    timeout_rate: float


def build_signals(
    symbol: str,
    frame: DataFrame,
    patterns: list[PatternMatch],
    atr: NDArray[np.float64],
    spec: TriangleSpec = DEFAULT_TRIANGLE_SPEC,
) -> list[TriangleSignal]:
    """从已检测的对称三角形中提取可成交信号。"""
    close = frame["close"].to_numpy(dtype=np.float64)
    open_ = frame["open"].to_numpy(dtype=np.float64)
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    signals: list[TriangleSignal] = []
    for pattern in patterns:
        if not pattern.points:
            continue
        if pattern.direction is PatternDirection.NEUTRAL:
            continue
        structure = _structure(pattern)
        if structure is None:
            continue
        level, pre_target, opposite = structure
        direction = -1 if pattern.direction is PatternDirection.BEARISH else 1
        if pattern.confirmed_at_index is None:
            continue
        first = _level_break(
            close,
            level,
            direction,
            pattern.confirmed_at_index,
            spec.first_break_window,
        )
        if first is None:
            continue
        if spec.rule is TriangleRule.FIRST_BREAK:
            signal = _make_signal(
                symbol,
                pattern,
                frame,
                open_,
                close,
                atr,
                direction,
                first,
                None,
                level=level,
                pre_target=pre_target,
                opposite=opposite,
                entry_index=first,
                excursion=None,
                spec=spec,
            )
            if signal is not None:
                signals.append(signal)
            continue

        candidates = _break_candidates(
            close, level, direction, first, spec.second_break_window
        )
        if not candidates:
            continue
        chosen: tuple[int, float] | None = None
        for _, second_break in candidates:
            excursion = _excursion(high, low, first, second_break, direction)
            if spec.rule is TriangleRule.SECOND_BREAK_UTAD:
                if not _is_utad(excursion, opposite, direction):
                    continue
                chosen = (second_break, excursion)
                break
            chosen = (second_break, excursion)
            break
        if chosen is None:
            continue
        second_break, excursion = chosen
        signal = _make_signal(
            symbol,
            pattern,
            frame,
            open_,
            close,
            atr,
            direction,
            first,
            second_break,
            level=level,
            pre_target=pre_target,
            opposite=opposite,
            entry_index=second_break,
            excursion=excursion,
            spec=spec,
        )
        if signal is not None:
            signals.append(signal)
    return signals


def _make_signal(
    symbol: str,
    pattern: PatternMatch,
    frame: DataFrame,
    open_: NDArray[np.float64],
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    direction: int,
    first_break: int,
    second_break: int | None,
    *,
    level: float,
    pre_target: float,
    opposite: float,
    entry_index: int,
    excursion: float | None,
    spec: TriangleSpec,
) -> TriangleSignal | None:
    entry = _fill_price(open_, close, level, direction, spec.fill, entry_index)
    a = float(atr[entry_index])
    if not np.isfinite(a) or a <= 0.0:
        return None
    stop = (
        max(opposite, entry + spec.min_risk_atr * a)
        if direction < 0
        else min(opposite, entry - spec.min_risk_atr * a)
    )
    if excursion is not None:
        stop = max(stop, excursion) if direction < 0 else min(stop, excursion)
    risk = (stop - entry) if direction < 0 else (entry - stop)
    if risk <= 0.0:
        return None
    if spec.target is TargetMode.STRUCTURAL:
        target = pre_target
    else:
        target = entry - 2.0 * risk if direction < 0 else entry + 2.0 * risk
    if direction * (target - entry) <= 0.0:
        return None
    if abs(target - entry) < 0.5 * a:
        return None
    if abs(target - entry) / risk < spec.min_rr - _EPS:
        return None
    return TriangleSignal(
        symbol=symbol,
        pattern_id=pattern.id,
        direction=direction,
        rule=spec.rule,
        entry_index=entry_index,
        entry_time=int(frame["time"].iloc[entry_index]),
        entry_price=entry,
        stop=stop,
        target=target,
        risk=risk,
        atr=a,
        first_break_index=first_break,
        second_break_index=second_break,
        utad=excursion is not None and _is_utad(excursion, opposite, direction),
    )


def simulate(
    signal: TriangleSignal,
    frame: DataFrame,
    spec: TriangleSpec = DEFAULT_TRIANGLE_SPEC,
) -> TriangleTrade:
    """逐根模拟：同根双触按止损；超时按最后收盘。"""
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    end = min(signal.entry_index + spec.max_hold_bars, len(frame) - 1)
    for index in range(signal.entry_index + 1, end + 1):
        if signal.direction < 0:
            stop_hit = high[index] >= signal.stop
            target_hit = low[index] <= signal.target
        else:
            stop_hit = low[index] <= signal.stop
            target_hit = high[index] >= signal.target
        if stop_hit:
            return TriangleTrade(
                signal=signal,
                exit_index=index,
                exit_price=signal.stop,
                reason=ExitReason.STOP,
                target_hit=False,
                bars_held=index - signal.entry_index,
            )
        if target_hit:
            return TriangleTrade(
                signal=signal,
                exit_index=index,
                exit_price=signal.target,
                reason=ExitReason.TARGET,
                target_hit=True,
                bars_held=index - signal.entry_index,
            )
    return TriangleTrade(
        signal=signal,
        exit_index=end,
        exit_price=float(close[end]),
        reason=ExitReason.TIMEOUT,
        target_hit=False,
        bars_held=end - signal.entry_index,
    )


def dedupe_by_position(trades: list[TriangleTrade]) -> list[TriangleTrade]:
    """同品种同时只保留一仓，按入场顺序。"""
    by_symbol: dict[str, list[TriangleTrade]] = defaultdict(list)
    for trade in trades:
        by_symbol[trade.signal.symbol].append(trade)
    kept: list[TriangleTrade] = []
    for items in by_symbol.values():
        items.sort(key=lambda trade: trade.signal.entry_index)
        last_exit = -1
        for trade in items:
            if trade.signal.entry_index <= last_exit:
                continue
            kept.append(trade)
            last_exit = trade.exit_index
    kept.sort(key=lambda trade: (trade.signal.symbol, trade.signal.entry_index))
    return kept


def summarize(
    trades: list[TriangleTrade],
    spec: TriangleSpec = DEFAULT_TRIANGLE_SPEC,
    *,
    n_boot: int = 5000,
    seed: int = 0,
) -> TriangleSummary:
    """胜率、止盈率、盈亏比、PF、均值/中位与月块 bootstrap CI。"""
    if not trades:
        raise ValueError("交易为空，无法汇总")
    values = np.asarray([trade.r_net(spec) for trade in trades], dtype=np.float64)
    wins = values[values > 0.0]
    losses = values[values <= 0.0]
    ci_low, ci_high = monthly_bootstrap(trades, spec, n_boot=n_boot, seed=seed)
    reasons: dict[ExitReason, int] = defaultdict(int)
    for trade in trades:
        reasons[trade.reason] += 1
    return TriangleSummary(
        n=int(values.size),
        win_rate=float(np.count_nonzero(values > 0.0) / values.size),
        target_rate=float(np.count_nonzero([t.target_hit for t in trades]) / values.size),
        mean_r=float(values.mean()),
        median_r=float(np.median(values)),
        avg_win=float(wins.mean()) if wins.size else 0.0,
        avg_loss=float(losses.mean()) if losses.size else 0.0,
        payoff=(
            float(wins.mean() / abs(losses.mean()))
            if wins.size and losses.size
            else float("nan")
        ),
        profit_factor=(
            float(wins.sum() / abs(losses.sum()))
            if losses.sum() != 0.0
            else float("inf")
        ),
        plan_rr=float(np.mean([trade.signal.plan_rr for trade in trades])),
        risk_pct=float(np.mean([trade.signal.risk_pct for trade in trades])),
        cost_r=float(np.mean([trade.cost_r(spec) for trade in trades])),
        ci_low=ci_low,
        ci_high=ci_high,
        months=len({trade.month for trade in trades}),
        stop_rate=float(reasons[ExitReason.STOP] / values.size),
        timeout_rate=float(reasons[ExitReason.TIMEOUT] / values.size),
    )


def monthly_bootstrap(
    trades: list[TriangleTrade],
    spec: TriangleSpec = DEFAULT_TRIANGLE_SPEC,
    *,
    n_boot: int = 5000,
    seed: int = 0,
) -> tuple[float, float]:
    """按月重采样，保留同月内相关性。"""
    groups: dict[str, list[float]] = defaultdict(list)
    for trade in trades:
        groups[trade.month].append(trade.r_net(spec))
    months = sorted(groups)
    if len(months) < 2:
        return float("nan"), float("nan")
    arrays = [np.asarray(groups[month], dtype=np.float64) for month in months]
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot, dtype=np.float64)
    for index in range(n_boot):
        picks = rng.integers(0, len(months), size=len(months))
        means[index] = np.concatenate([arrays[int(pick)] for pick in picks]).mean()
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def summary_to_dict(summary: TriangleSummary) -> dict[str, float | int | None]:
    """JSON 序列化；NaN/inf 转为 null。"""
    return {
        "n": summary.n,
        "win_rate": _json(summary.win_rate),
        "target_rate": _json(summary.target_rate),
        "mean_r": _json(summary.mean_r),
        "median_r": _json(summary.median_r),
        "avg_win": _json(summary.avg_win),
        "avg_loss": _json(summary.avg_loss),
        "payoff": _json(summary.payoff),
        "profit_factor": _json(summary.profit_factor),
        "plan_rr": _json(summary.plan_rr),
        "risk_pct": _json(summary.risk_pct),
        "cost_r": _json(summary.cost_r),
        "ci_low": _json(summary.ci_low),
        "ci_high": _json(summary.ci_high),
        "months": summary.months,
        "stop_rate": _json(summary.stop_rate),
        "timeout_rate": _json(summary.timeout_rate),
    }


def _json(value: float) -> float | None:
    return None if not np.isfinite(value) else float(value)


def _structure(pattern: PatternMatch) -> tuple[float, float, float] | None:
    """返回 (触发位, 形态前极值, 最后反向折点)。"""
    lows = [point for point in pattern.points if point.kind is PivotKind.LOW]
    highs = [point for point in pattern.points if point.kind is PivotKind.HIGH]
    if not lows or not highs:
        return None
    if pattern.direction is PatternDirection.BEARISH:
        last_low = max(lows, key=lambda point: point.index)
        last_high = max(highs, key=lambda point: point.index)
        return (
            float(last_low.price),
            float(min(point.price for point in lows)),
            float(last_high.price),
        )
    last_high = max(highs, key=lambda point: point.index)
    last_low = max(lows, key=lambda point: point.index)
    return (
        float(last_high.price),
        float(max(point.price for point in highs)),
        float(last_low.price),
    )


def _fill_price(
    open_: NDArray[np.float64],
    close: NDArray[np.float64],
    level: float,
    direction: int,
    fill: FillMode,
    index: int,
) -> float:
    if fill is FillMode.CLOSE:
        return float(close[index])
    return (
        float(min(level, open_[index]))
        if direction < 0
        else float(max(level, open_[index]))
    )


def _level_break(
    close: NDArray[np.float64],
    level: float,
    direction: int,
    start: int,
    window: int,
) -> int | None:
    end = min(start + window, close.shape[0] - 1)
    for index in range(start, end + 1):
        if direction < 0 and close[index] < level:
            return index
        if direction > 0 and close[index] > level:
            return index
    return None


def _break_candidates(
    close: NDArray[np.float64],
    level: float,
    direction: int,
    first: int,
    window: int,
) -> list[tuple[int, int]]:
    """首次跌破后的所有 (再次回到位内侧, 二次跌破) 组合。"""
    pairs: list[tuple[int, int]] = []
    cursor = first + 1
    limit = min(first + window, close.shape[0] - 1)
    while cursor <= limit:
        re_entry = _re_entry(close, level, direction, cursor, limit - cursor + 1)
        if re_entry is None:
            break
        second = _level_break(close, level, direction, re_entry + 1, limit - re_entry)
        if second is None or second > limit:
            break
        pairs.append((re_entry, second))
        cursor = second + 1
    return pairs


def _re_entry(
    close: NDArray[np.float64],
    level: float,
    direction: int,
    start: int,
    window: int,
) -> int | None:
    end = min(start + window, close.shape[0] - 1)
    for index in range(start, end + 1):
        if direction < 0 and close[index] > level:
            return index
        if direction > 0 and close[index] < level:
            return index
    return None


def _excursion(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    first: int,
    second: int,
    direction: int,
) -> float:
    if direction < 0:
        return float(np.max(high[first : second + 1]))
    return float(np.min(low[first : second + 1]))


def _is_utad(excursion: float, opposite: float, direction: int) -> bool:
    return excursion > opposite if direction < 0 else excursion < opposite


def select_triangles(patterns: list[PatternMatch]) -> list[PatternMatch]:
    """只保留对称三角形；调用方负责形态检测。"""
    return [
        pattern for pattern in patterns if pattern.kind is PatternKind.SYMMETRIC_TRIANGLE
    ]
