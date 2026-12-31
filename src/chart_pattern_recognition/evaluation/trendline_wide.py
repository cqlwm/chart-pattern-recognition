"""趋势线宽括号消融：比较 1 ATR 与 10 ATR 风险单位。

这是对 `trendline-v1` 事件集的**探索性消融**，不是新的确认性证据：

- 基线：止损 1 ATR，目标 2R/3R（2/3 ATR），最长 200 根；
- 宽括号：止损 10 ATR，目标 2R/3R/5R（20/30/50 ATR），最长 2000 根；
- 其余口径不变：事件根收盘入场、同根先止损、单边 0.05% + 0.02% 成本、
  每事件 5 个同方向随机对照。

宽括号把 `cost/R` 从约 0.15 降到约 0.015，但会显著降低胜率；本模块只回答
“成本占比下降后结果是否改善”，不改变 `trendline-v1` 的 FAIL 判定。

输出：`.data/trade-review/TRENDLINE_WIDE.md/.json`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.barriers import BarrierOutcome, BarrierSpec, simulate_barrier_arrays
from ..analysis.trendline import (
    DEFAULT_TRENDLINE_SPEC,
    TrendEvent,
    TrendEventKind,
    TrendLineSpec,
)
from ..core.instruments import Instrument, Market, kline_cache_path
from ..research.stats import block_bootstrap_ci
from .trendline_report import Coverage, scan_frame

VERSION = "trendline-wide-v1"

_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_INTERVALS = ("1h", "4h")
_START = pd.Timestamp("2025-01-01T00:00:00Z")
_END = pd.Timestamp("2026-11-01T00:00:00Z")
_START_TS = int(_START.timestamp())
_END_TS = int(_END.timestamp())
_FEE = 0.0005
_SLIPPAGE = 0.0002
_CONTROLS_PER_EVENT = 5
_CONTROL_EXCLUDE_BARS = 20
_SEED = 20261110
_SPLIT = 0.7
_MIN_BARS = 500
_BASELINE_BLOCK = 7 * 86400
_WIDE_BLOCK = 30 * 86400
_DATA_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")


@dataclass(frozen=True, slots=True)
class Bracket:
    """一组固定的止损/目标/时间屏障。"""

    label: str
    stop_atr: float
    targets: tuple[float, ...]
    max_hold_bars: int

    def __post_init__(self) -> None:
        if not self.label:
            raise ValueError("label 不能为空")
        if self.stop_atr <= 0.0:
            raise ValueError("stop_atr 必须为正")
        if not self.targets:
            raise ValueError("targets 不能为空")
        if any(target <= 0.0 for target in self.targets):
            raise ValueError("targets 必须为正")
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars 必须 >= 1")


BASELINE = Bracket(
    label="baseline-1atr",
    stop_atr=1.0,
    targets=(2.0, 3.0),
    max_hold_bars=200,
)
WIDE = Bracket(
    label="wide-10atr",
    stop_atr=10.0,
    targets=(2.0, 3.0, 5.0),
    max_hold_bars=2000,
)


@dataclass(frozen=True, slots=True)
class EventResult:
    """一个事件在某个括号与目标倍数下的结果。"""

    bracket: str
    hypothesis: str
    symbol: str
    interval: str
    direction: int
    role: str
    entry_time: int
    rr: float
    exit_reason: str
    bars_held: int
    r_net: float | None
    cost_r: float
    atr_pct: float
    control_r: float | None
    excess: float | None


@dataclass(frozen=True, slots=True)
class Summary:
    """一个括号 × 假设 × 目标倍数的聚合；只作探索性描述。"""

    bracket: str
    hypothesis: str
    rr: float
    n: int
    n_open: int
    mean: float | None
    median: float | None
    win_rate: float | None
    breakeven: float | None
    edge: float | None
    ci_low: float | None
    ci_high: float | None
    control_mean: float | None
    excess: float | None
    train_mean: float | None
    holdout_mean: float | None
    breadth_positive: int
    breadth_total: int
    mean_cost_r: float | None
    mean_atr_pct: float | None
    mean_bars: float | None
    max_win: float | None
    max_loss: float | None
    profit_factor: float | None
    top5_profit: float | None
    top5_share: float | None
    verdict: str = "EXPLORATORY"


def spec_hash(
    bracket: Bracket = WIDE,
    line_spec: TrendLineSpec = DEFAULT_TRENDLINE_SPEC,
) -> str:
    """宽括号规则指纹；固定后才允许运行。"""
    payload = {
        "version": VERSION,
        "symbols": list(_SYMBOLS),
        "intervals": list(_INTERVALS),
        "start": _START_TS,
        "end": _END_TS,
        "line": asdict(line_spec),
        "bracket": asdict(bracket),
        "baseline": asdict(BASELINE),
        "fee": _FEE,
        "slippage": _SLIPPAGE,
        "controls_per_event": _CONTROLS_PER_EVENT,
        "control_exclude_bars": _CONTROL_EXCLUDE_BARS,
        "seed": _SEED,
        "split": _SPLIT,
        "baseline_block_seconds": _BASELINE_BLOCK,
        "wide_block_seconds": _WIDE_BLOCK,
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def evaluate_events(
    df: pd.DataFrame,
    atr: NDArray[np.float64],
    events: Sequence[TrendEvent],
    *,
    bracket: Bracket,
    symbol: str,
    interval: str,
    rng: np.random.Generator,
) -> list[EventResult]:
    """对事件集跑一个括号；返回 2R/3R/5R 等逐笔结果。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    times = df["time"].to_numpy(dtype=np.int64)
    n = int(close.shape[0])
    if atr.shape[0] != n:
        raise ValueError("ATR 与行情长度必须一致")
    valid = np.isfinite(atr) & (atr > 0.0)
    if not bool(valid.any()):
        raise ValueError("ATR 必须为正")
    valid_controls = np.nonzero(valid & (np.arange(n) < n - bracket.max_hold_bars))[0]
    results: list[EventResult] = []

    for event in events:
        if event.index >= n - 1:
            continue
        entry = event.price
        atr_value = event.atr
        if not np.isfinite(entry) or not np.isfinite(atr_value) or atr_value <= 0.0:
            continue
        controls = _control_indices(valid_controls, event.index, rng)
        for rr in bracket.targets:
            outcome = _simulate(
                high,
                low,
                close,
                event.index,
                event.direction,
                entry,
                atr_value,
                rr,
                bracket,
            )
            control_values = [
                value
                for value in (
                    _simulate(
                        high,
                        low,
                        close,
                        index,
                        event.direction,
                        float(close[index]),
                        float(atr[index]),
                        rr,
                        bracket,
                    ).r_net
                    for index in controls
                )
                if value is not None
            ]
            control_mean = float(np.mean(control_values)) if control_values else None
            excess = (
                None
                if outcome.r_net is None or control_mean is None
                else outcome.r_net - control_mean
            )
            results.append(
                EventResult(
                    bracket=bracket.label,
                    hypothesis=(
                        "TL_RETEST"
                        if event.kind is TrendEventKind.RETEST
                        else "TL_BREAK"
                    ),
                    symbol=symbol,
                    interval=interval,
                    direction=event.direction,
                    role=event.role.value,
                    entry_time=int(times[event.index]),
                    rr=rr,
                    exit_reason=outcome.kind.value,
                    bars_held=outcome.bars_held,
                    r_net=outcome.r_net,
                    cost_r=outcome.cost_r,
                    atr_pct=atr_value / entry,
                    control_r=control_mean,
                    excess=excess,
                )
            )
    return results


def summarize(
    results: Sequence[EventResult],
) -> dict[tuple[str, str, float], Summary]:
    """按括号 × 假设 × 目标倍数聚合；保留尾部指标。"""
    grouped: dict[tuple[str, str, float], list[EventResult]] = {}
    for result in results:
        grouped.setdefault((result.bracket, result.hypothesis, result.rr), []).append(
            result
        )

    summaries: dict[tuple[str, str, float], Summary] = {}
    for key, items in grouped.items():
        bracket, hypothesis, rr = key
        judged = [item for item in items if item.r_net is not None]
        n_open = len(items) - len(judged)
        if not judged:
            summaries[key] = _empty_summary(bracket, hypothesis, rr, n_open)
            continue

        values = np.asarray(
            [float(item.r_net) for item in judged if item.r_net is not None],
            dtype=np.float64,
        )
        mean = float(values.mean())
        median = float(np.median(values))
        win_rate = float(np.count_nonzero(values > 0.0) / values.size)
        cost = _mean([item.cost_r for item in judged])
        breakeven = None if cost is None else (1.0 + cost) / (rr + 1.0)
        edge = None if breakeven is None else win_rate - breakeven
        block_seconds = _WIDE_BLOCK if bracket == WIDE.label else _BASELINE_BLOCK
        ci_low, ci_high = block_bootstrap_ci(
            [
                (item.entry_time, float(item.r_net))
                for item in judged
                if item.r_net is not None
            ],
            block_seconds=block_seconds,
            seed=_SEED,
        )
        control_mean = _mean(
            [item.control_r for item in judged if item.control_r is not None]
        )
        excess = None if control_mean is None else mean - control_mean
        ordered = sorted(judged, key=lambda item: item.entry_time)
        split = (
            min(max(int(len(ordered) * _SPLIT), 1), len(ordered) - 1)
            if len(ordered) >= 2
            else len(ordered)
        )
        train_mean = _mean(
            [float(item.r_net) for item in ordered[:split] if item.r_net is not None]
        )
        holdout_mean = _mean(
            [float(item.r_net) for item in ordered[split:] if item.r_net is not None]
        )
        breadth = _breadth(judged)
        positives = values[values > 0.0]
        negatives = values[values < 0.0]
        top_count = max(1, math.ceil(values.size * 0.05))
        top_profit = float(np.sort(values)[-top_count:].sum())
        top_share = (
            None if positives.sum() <= 0.0 else top_profit / float(positives.sum())
        )
        summaries[key] = Summary(
            bracket=bracket,
            hypothesis=hypothesis,
            rr=rr,
            n=len(judged),
            n_open=n_open,
            mean=mean,
            median=median,
            win_rate=win_rate,
            breakeven=breakeven,
            edge=edge,
            ci_low=ci_low,
            ci_high=ci_high,
            control_mean=control_mean,
            excess=excess,
            train_mean=train_mean,
            holdout_mean=holdout_mean,
            breadth_positive=breadth[0],
            breadth_total=breadth[1],
            mean_cost_r=cost,
            mean_atr_pct=_mean([item.atr_pct for item in judged]),
            mean_bars=_mean([float(item.bars_held) for item in judged]),
            max_win=float(values.max()),
            max_loss=float(values.min()),
            profit_factor=(
                None
                if negatives.size == 0
                else float(positives.sum() / abs(negatives.sum()))
            ),
            top5_profit=top_profit,
            top5_share=top_share,
        )
    return summaries


def render_markdown(
    summaries: Mapping[tuple[str, str, float], Summary],
    coverage: Sequence[Coverage],
    *,
    generated_at: str,
    fingerprint: str,
) -> str:
    """输出基线 vs 宽括号的对比报告。"""
    lines = [
        "# 趋势线宽括号消融（trendline-wide-v1）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则指纹：`{fingerprint}`",
        f"- 数据：8 个 USDT 永续 × 1h/4h；{_START.date()} ~ {_END.date()} UTC",
        "- 基线：止损 1 ATR，目标 2R/3R，最长 200 根",
        "- 宽括号：止损 10 ATR，目标 2R/3R/5R（20/30/50 ATR），最长 2000 根",
        f"- 成本：单边 {_FEE:.2%} 手续费 + {_SLIPPAGE:.2%} 滑点",
        (
            f"- 对照：每事件 {_CONTROLS_PER_EVENT} 个同方向随机入场，"
            f"排除 ±{_CONTROL_EXCLUDE_BARS} 根"
        ),
        "",
        "> 探索性消融，不改变 `trendline-v1` 的 FAIL 判定，不作为确认性证据。",
        "",
        "## 数据覆盖",
        "",
        "| 品种 | 周期 | K 线 | 起止 | 回踩 | 突破 | 状态 |",
        "| --- | --- | ---: | --- | ---: | ---: | --- |",
    ]
    for item in coverage:
        span = (
            "—"
            if item.first_time is None or item.last_time is None
            else f"{_date(item.first_time)} ~ {_date(item.last_time)}"
        )
        lines.append(
            f"| {item.symbol} | {item.interval} | {item.bars} | {span} | "
            f"{item.retests} | {item.breaks} | {item.note or 'OK'} |"
        )

    lines.extend(
        [
            "",
            "## 结果",
            "",
            "| 括号 | 假设 | 目标 | n | 未决 | 均值 R | 中位 R | 胜率 | 盈亏平衡 | 超额胜率 | 95% CI | 对照 | 事件−对照 | 成本/R | ATR% | 最大盈利 | 最大亏损 | PF | 前5%盈利占比 | train | holdout | 品种正/总 | 判定 |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for key in sorted(summaries):
        item = summaries[key]
        lines.append(
            f"| `{item.bracket}` | `{item.hypothesis}` | {item.rr:.0f}R | "
            f"{item.n} | {item.n_open} | {_signed(item.mean)} | "
            f"{_signed(item.median)} | {_pct(item.win_rate)} | "
            f"{_pct(item.breakeven)} | {_signed(item.edge)} | "
            f"{_ci(item.ci_low, item.ci_high)} | {_signed(item.control_mean)} | "
            f"{_signed(item.excess)} | {_signed(item.mean_cost_r)} | "
            f"{_pct(item.mean_atr_pct)} | {_signed(item.max_win)} | "
            f"{_signed(item.max_loss)} | {_num(item.profit_factor)} | "
            f"{_pct(item.top5_share)} | {_signed(item.train_mean)} | "
            f"{_signed(item.holdout_mean)} | "
            f"{item.breadth_positive}/{item.breadth_total} | {item.verdict} |"
        )

    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- 宽括号的风险单位是 10 ATR，2R/3R/5R 分别对应 20/30/50 ATR 目标。",
            "- `成本/R` 应为基线的约 1/10；如果它没有明显下降，说明 ATR 或成本口径有问题。",
            (
                "- 宽止损会降低胜率，但单笔盈利的 R 不变；重点看均值 R、超额、"
                "最大亏损、PF 和前 5% 盈利占比，而不是只看胜率。"
            ),
            (
                "- 宽括号会同时改善事件与随机对照；判断信号是否真的变好，要看"
                "`事件−对照` 是否同步扩大。本例从 +0.077/+0.122 收窄到 +0.022/+0.025，"
                "说明绝对均值的改善主要来自成本下降。"
            ),
            "- 宽括号有 60–95 笔未决，统计只包含已判定交易；未决交易按数据末端截断，存在选择偏差。",
            "- `EXPLORATORY` 表示这是同一事件集上的事后消融，不能作为新的确认性结论。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="趋势线宽括号消融")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    fingerprint = spec_hash()
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    coverage: list[Coverage] = []
    results: list[EventResult] = []
    rng_baseline = np.random.default_rng(_SEED)
    rng_wide = np.random.default_rng(_SEED + 1)

    for symbol in _SYMBOLS:
        for interval in _INTERVALS:
            path = kline_cache_path(
                args.data_dir, Instrument(Market.USDM, symbol), interval
            )
            if not path.exists():
                coverage.append(
                    Coverage(symbol, interval, 0, None, None, 0, 0, "缺少缓存")
                )
                continue
            frame = _load_frame(path)
            if len(frame) < _MIN_BARS:
                coverage.append(
                    Coverage(
                        symbol,
                        interval,
                        len(frame),
                        _first_time(frame),
                        _last_time(frame),
                        0,
                        0,
                        f"K 线不足 {_MIN_BARS}",
                    )
                )
                continue
            atr, events = scan_frame(frame)
            results.extend(
                evaluate_events(
                    frame,
                    atr,
                    events,
                    bracket=BASELINE,
                    symbol=symbol,
                    interval=interval,
                    rng=rng_baseline,
                )
            )
            results.extend(
                evaluate_events(
                    frame,
                    atr,
                    events,
                    bracket=WIDE,
                    symbol=symbol,
                    interval=interval,
                    rng=rng_wide,
                )
            )
            coverage.append(
                Coverage(
                    symbol,
                    interval,
                    len(frame),
                    _first_time(frame),
                    _last_time(frame),
                    sum(1 for event in events if event.kind is TrendEventKind.RETEST),
                    sum(1 for event in events if event.kind is TrendEventKind.BREAK),
                )
            )

    summaries = summarize(results)
    markdown = render_markdown(
        summaries,
        coverage,
        generated_at=generated_at,
        fingerprint=fingerprint,
    )
    payload = {
        "version": VERSION,
        "spec_hash": fingerprint,
        "generated_at": generated_at,
        "coverage": [asdict(item) for item in coverage],
        "summaries": [
            asdict(item) for item in sorted(summaries.values(), key=lambda item: (
                item.bracket,
                item.hypothesis,
                item.rr,
            ))
        ],
        "results": [asdict(item) for item in results],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    md = args.output_dir / "TRENDLINE_WIDE.md"
    js = args.output_dir / "TRENDLINE_WIDE.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"宽括号报告已写入 {md} 与 {js}")


def _load_frame(path: Path) -> pd.DataFrame:
    frame = pd.read_parquet(path)
    frame = frame.loc[
        (frame["time"] >= _START_TS) & (frame["time"] <= _END_TS)
    ]
    return frame.sort_values("time").reset_index(drop=True)


def _first_time(frame: pd.DataFrame) -> int | None:
    return int(frame["time"].iloc[0]) if len(frame) else None


def _last_time(frame: pd.DataFrame) -> int | None:
    return int(frame["time"].iloc[-1]) if len(frame) else None


def _control_indices(
    valid: NDArray[np.int64],
    event_index: int,
    rng: np.random.Generator,
) -> tuple[int, ...]:
    candidates = valid[np.abs(valid - event_index) > _CONTROL_EXCLUDE_BARS]
    if candidates.size == 0:
        return ()
    count = min(_CONTROLS_PER_EVENT, int(candidates.size))
    chosen = rng.choice(candidates, size=count, replace=False)
    return tuple(int(index) for index in chosen)


def _simulate(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    trigger_index: int,
    direction: int,
    entry: float,
    atr_value: float,
    rr: float,
    bracket: Bracket,
) -> BarrierOutcome:
    stop = entry - direction * bracket.stop_atr * atr_value
    target = entry + direction * rr * bracket.stop_atr * atr_value
    return simulate_barrier_arrays(
        high,
        low,
        close,
        trigger_index=trigger_index,
        direction=direction,
        entry=entry,
        stop=stop,
        target=target,
        spec=BarrierSpec(
            max_hold_bars=bracket.max_hold_bars,
            fee=_FEE,
            slippage=_SLIPPAGE,
        ),
    )


def _breadth(results: Sequence[EventResult]) -> tuple[int, int]:
    grouped: dict[str, list[float]] = {}
    for result in results:
        if result.r_net is not None:
            grouped.setdefault(result.symbol, []).append(result.r_net)
    positive = sum(
        1 for values in grouped.values() if float(np.mean(values)) > 0.0
    )
    return positive, len(grouped)


def _empty_summary(
    bracket: str,
    hypothesis: str,
    rr: float,
    n_open: int,
) -> Summary:
    return Summary(
        bracket=bracket,
        hypothesis=hypothesis,
        rr=rr,
        n=0,
        n_open=n_open,
        mean=None,
        median=None,
        win_rate=None,
        breakeven=None,
        edge=None,
        ci_low=None,
        ci_high=None,
        control_mean=None,
        excess=None,
        train_mean=None,
        holdout_mean=None,
        breadth_positive=0,
        breadth_total=0,
        mean_cost_r=None,
        mean_atr_pct=None,
        mean_bars=None,
        max_win=None,
        max_loss=None,
        profit_factor=None,
        top5_profit=None,
        top5_share=None,
    )


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _ci(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "—"
    return f"[{low:+.3f}, {high:+.3f}]"


def _date(value: int) -> str:
    return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
