"""趋势线回踩 / 突破诊断报告。

预注册规则见 `.memory/07-preregistration-trendline.md`。本模块只读
`.data/klines/usdm/{symbol}_{interval}.parquet`，写
`.data/trade-review/TRENDLINE.md/.json`；不写 evidence、不追加台账、不改变 Tier。

两个假设分开统计：

- `TL_RETEST`：上升支撑回踩守住做多、下降压力回踩守住做空；
- `TL_BREAK`：上升支撑收盘跌破做空、下降压力收盘突破做多。

两者共用：事件根收盘入场、1 ATR 止损、2R/3R 目标、200 根时间屏障、
单边 0.05% 手续费 + 0.02% 滑点，以及同品种/周期/方向的随机入场对照。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.barriers import (
    BarrierOutcome,
    BarrierSpec,
    simulate_barrier_arrays,
)
from ..analysis.trendline import (
    DEFAULT_TRENDLINE_SPEC,
    TrendEvent,
    TrendEventKind,
    TrendLineSpec,
    detect_trend_events,
)
from ..core.atr import atr_series
from ..core.instruments import Instrument, Market, kline_cache_path
from ..core.zigzag import zigzag_indicator
from ..research.stats import block_bootstrap_ci

VERSION = "trendline-v1"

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
_STOP_ATR = 1.0
_TARGETS = (2.0, 3.0)
_MAX_HOLD_BARS = 200
_CONTROLS_PER_EVENT = 5
_CONTROL_EXCLUDE_BARS = 20
_SEED = 20261110
_SPLIT = 0.7
_BLOCK_SECONDS = 7 * 86400
_MIN_BARS = 500
_MIN_JUDGED = 200
_MIN_BREADTH = 5
_OUTPUT_DIR = Path(".data/trade-review")
_DATA_DIR = Path(".data/klines")

_HYPOTHESIS_NAMES = {
    TrendEventKind.RETEST: "TL_RETEST",
    TrendEventKind.BREAK: "TL_BREAK",
}


@dataclass(frozen=True, slots=True)
class Coverage:
    """一个 symbol × interval 的数据覆盖与事件计数。"""

    symbol: str
    interval: str
    bars: int
    first_time: int | None
    last_time: int | None
    retests: int
    breaks: int
    note: str | None = None


@dataclass(frozen=True, slots=True)
class EventResult:
    """一个事件在某个 R 倍数下的结果。"""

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
    """一个假设 × R 倍数的聚合。"""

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
    verdict: str


def spec_hash(spec: TrendLineSpec = DEFAULT_TRENDLINE_SPEC) -> str:
    """规则指纹；任何参数或样本范围改动都会改变指纹。"""
    payload = {
        "version": VERSION,
        "symbols": list(_SYMBOLS),
        "intervals": list(_INTERVALS),
        "start": _START_TS,
        "end": _END_TS,
        "line": asdict(spec),
        "stop_atr": _STOP_ATR,
        "targets": list(_TARGETS),
        "max_hold_bars": _MAX_HOLD_BARS,
        "fee": _FEE,
        "slippage": _SLIPPAGE,
        "controls_per_event": _CONTROLS_PER_EVENT,
        "control_exclude_bars": _CONTROL_EXCLUDE_BARS,
        "seed": _SEED,
        "split": _SPLIT,
        "min_bars": _MIN_BARS,
        "min_judged": _MIN_JUDGED,
        "min_breadth": _MIN_BREADTH,
        "block_seconds": _BLOCK_SECONDS,
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def scan_frame(
    df: pd.DataFrame,
    *,
    spec: TrendLineSpec = DEFAULT_TRENDLINE_SPEC,
) -> tuple[NDArray[np.float64], tuple[TrendEvent, ...]]:
    """在一个 OHLCV 帧上计算 ATR、zigzag 与趋势线事件。"""
    enriched = zigzag_indicator(df)
    atr = atr_series(df["high"], df["low"], df["close"], period=8)
    events = detect_trend_events(
        enriched.pivots,
        df["high"],
        df["low"],
        df["close"],
        atr,
        spec=spec,
    )
    return atr, events


def evaluate_events(
    df: pd.DataFrame,
    atr: NDArray[np.float64],
    events: Sequence[TrendEvent],
    *,
    symbol: str,
    interval: str,
    rng: np.random.Generator,
) -> list[EventResult]:
    """对每个事件跑 2R/3R 屏障，并生成同方向的随机入场对照。"""
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    times = df["time"].to_numpy(dtype=np.int64)
    n = int(close.shape[0])
    valid_controls = np.nonzero(
        np.isfinite(atr) & (atr > 0.0) & (np.arange(n) < n - _MAX_HOLD_BARS)
    )[0]
    results: list[EventResult] = []

    for event in events:
        if event.index >= n - 1:
            continue
        entry = event.price
        atr_value = event.atr
        if not np.isfinite(entry) or not np.isfinite(atr_value) or atr_value <= 0.0:
            continue
        controls = _control_indices(valid_controls, event.index, rng)
        for rr in _TARGETS:
            outcome = _simulate(
                high,
                low,
                close,
                event.index,
                event.direction,
                entry,
                atr_value,
                rr,
            )
            control_values = [
                candidate
                for candidate in (
                    _simulate(
                        high,
                        low,
                        close,
                        index,
                        event.direction,
                        float(close[index]),
                        float(atr[index]),
                        rr,
                    ).r_net
                    for index in controls
                )
                if candidate is not None
            ]
            control_mean = (
                float(np.mean(control_values)) if control_values else None
            )
            excess = (
                None
                if outcome.r_net is None or control_mean is None
                else outcome.r_net - control_mean
            )
            results.append(
                EventResult(
                    hypothesis=_HYPOTHESIS_NAMES[event.kind],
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


def summarize(results: Sequence[EventResult]) -> dict[tuple[str, float], Summary]:
    """按假设 × R 倍数聚合；判定门槛事先写死。"""
    grouped: dict[tuple[str, float], list[EventResult]] = {}
    for result in results:
        grouped.setdefault((result.hypothesis, result.rr), []).append(result)

    summaries: dict[tuple[str, float], Summary] = {}
    for key, items in grouped.items():
        hypothesis, rr = key
        judged = [item for item in items if item.r_net is not None]
        n_open = len(items) - len(judged)
        if not judged:
            summaries[key] = Summary(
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
                verdict="INSUFFICIENT",
            )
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
        ci_low, ci_high = block_bootstrap_ci(
            [
                (item.entry_time, float(item.r_net))
                for item in judged
                if item.r_net is not None
            ],
            block_seconds=_BLOCK_SECONDS,
            seed=_SEED,
        )
        control_values = [
            item.control_r for item in judged if item.control_r is not None
        ]
        control_mean = _mean(control_values)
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
        verdict = _verdict(
            n=len(judged),
            mean=mean,
            ci_low=ci_low,
            excess=excess,
            train_mean=train_mean,
            holdout_mean=holdout_mean,
            breadth_positive=breadth[0],
            breadth_total=breadth[1],
        )
        summaries[key] = Summary(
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
            verdict=verdict,
        )
    return summaries


def render_markdown(
    summaries: Mapping[tuple[str, float], Summary],
    coverage: Sequence[Coverage],
    *,
    generated_at: str,
    fingerprint: str,
) -> str:
    """输出可审计的 Markdown 报告。"""
    lines = [
        "# 趋势线回踩 / 突破诊断（trendline-v1）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规格指纹：`{fingerprint}`",
        f"- 数据：8 个 USDT 永续 × 1h/4h；{_START.date()} ~ {_END.date()} UTC",
        (
            f"- 趋势线：最近两个已确认同类折点；支撑升、压力降；"
            f"第二锚点确认后有效，最长 {DEFAULT_TRENDLINE_SPEC.max_line_age_bars} 根"
        ),
        (
            f"- 入场：事件根收盘；止损 {_STOP_ATR:.0f} ATR；目标 2R/3R；"
            f"最长 {_MAX_HOLD_BARS} 根；同根先止损"
        ),
        f"- 成本：单边 {_FEE:.2%} 手续费 + {_SLIPPAGE:.2%} 滑点",
        (
            f"- 对照：同品种/周期/方向，{_CONTROLS_PER_EVENT} 个随机入场，"
            f"排除事件 ±{_CONTROL_EXCLUDE_BARS} 根"
        ),
        "",
        (
            "> 诊断，不写 evidence、不追加台账、不改变 Tier。"
            "任何参数或样本范围改动都必须重新预注册。"
        ),
        "",
        "## 数据覆盖",
        "",
        "| 品种 | 周期 | K 线 | 起止 | 回踩事件 | 突破事件 | 状态 |",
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
            "| 假设 | 目标 | n | 未决 | 均值 R | 中位 R | 胜率 | 盈亏平衡 | 超额胜率 | 95% CI | 对照均值 | 事件−对照 | 成本/R | ATR% | train | holdout | 品种正/总 | 判定 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for key in sorted(summaries, key=lambda item: (item[0], item[1])):
        item = summaries[key]
        lines.append(
            f"| `{item.hypothesis}` | {item.rr:.0f}R | {item.n} | {item.n_open} | "
            f"{_signed(item.mean)} | {_signed(item.median)} | {_pct(item.win_rate)} | "
            f"{_pct(item.breakeven)} | {_signed(item.edge)} | "
            f"{_ci(item.ci_low, item.ci_high)} | {_signed(item.control_mean)} | "
            f"{_signed(item.excess)} | {_signed(item.mean_cost_r)} | "
            f"{_pct(item.mean_atr_pct)} | {_signed(item.train_mean)} | "
            f"{_signed(item.holdout_mean)} | "
            f"{item.breadth_positive}/{item.breadth_total} | {item.verdict} |"
        )

    lines.extend(
        [
            "",
            "## 读法",
            "",
            (
                "- `TL_RETEST`：顺势回踩，支撑守住做多、压力守住做空；"
                "`TL_BREAK`：收盘突破，支撑跌破做空、压力突破做多。"
            ),
            "- `超额胜率 = 胜率 − 盈亏平衡胜率`；盈亏平衡已计入平均成本。",
            "- `事件−对照` 是同一品种/周期/方向的随机入场均值差；≤0 表示趋势线条件没有增量。",
            (
                "- `n < 200` 只报 `INSUFFICIENT`；`PASS` 需要均值、CI 下界、超额、"
                "train/holdout 同时为正，且至少 5/8 品种为正。"
            ),
            "- 判定失败就停止，不得在这段数据上改参数重试；需要新版本号并重新预注册。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="趋势线回踩/突破诊断")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    fingerprint = spec_hash()
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    coverage: list[Coverage] = []
    results: list[EventResult] = []
    rng = np.random.default_rng(_SEED)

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
                    symbol=symbol,
                    interval=interval,
                    rng=rng,
                )
            )
            coverage.append(
                Coverage(
                    symbol,
                    interval,
                    len(frame),
                    _first_time(frame),
                    _last_time(frame),
                    sum(
                        1 for event in events if event.kind is TrendEventKind.RETEST
                    ),
                    sum(
                        1 for event in events if event.kind is TrendEventKind.BREAK
                    ),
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
            asdict(item)
            for item in sorted(
                summaries.values(), key=lambda item: (item.hypothesis, item.rr)
            )
        ],
        "results": [asdict(item) for item in results],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    md = args.output_dir / "TRENDLINE.md"
    js = args.output_dir / "TRENDLINE.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"趋势线报告已写入 {md} 与 {js}")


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
) -> BarrierOutcome:
    stop = entry - direction * _STOP_ATR * atr_value
    target = entry + direction * rr * atr_value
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
            max_hold_bars=_MAX_HOLD_BARS,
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


def _verdict(
    *,
    n: int,
    mean: float,
    ci_low: float,
    excess: float | None,
    train_mean: float | None,
    holdout_mean: float | None,
    breadth_positive: int,
    breadth_total: int,
) -> str:
    if n < _MIN_JUDGED:
        return "INSUFFICIENT"
    passed = (
        mean > 0.0
        and ci_low > 0.0
        and excess is not None
        and excess > 0.0
        and train_mean is not None
        and train_mean > 0.0
        and holdout_mean is not None
        and holdout_mean > 0.0
        and breadth_total >= len(_SYMBOLS)
        and breadth_positive >= _MIN_BREADTH
    )
    return "PASS" if passed else "FAIL"


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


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
