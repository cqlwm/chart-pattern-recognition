"""Zigzag 结构突破事件表：BOS/CHoCH 的前向结果与对照（探索性）。

这不是策略回测：事件根收盘入场，统一用 1 ATR 止损 / 2 ATR 目标 / 时间屏障，
只回答"这次结构突破之后，价格是否比同方向随机入场更好"。结构止损（最近反向
折点）另算一列，R 以真实结构风险归一，不能与 ATR 列的 R 直接比大小。

口径：
- 事件：`analysis.structure_breakout.detect_structure_breaks`，折点参数固定为
  AlphaTrend `period=8, atr_multiple=1.0`；`buffer_atr=0`、`reclaim_bars=3`。
- 结果：1 ATR 止损、2 ATR 目标、1h 200 根 / 4h 60 根、14bp 往返。
- 对照 1：同品种同周期同方向的随机入场，数量为事件数的 5 倍。
- 对照 2：折点确认根 flip 入场（LOW 做多 / HIGH 做空），同一套 ATR 屏障。
- 分层：kind、破位距离、确认滞后、被破 level 标签、是否 3 根内收回。
- 样本不足 30 的格子只报描述，不参与结论。

产物：`.data/trade-review/STRUCTURE_BREAK_ZIGZAG.md` / `.json`。
"""

from __future__ import annotations

import json
import math
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.barriers import BarrierKind, BarrierSpec, simulate_barrier_arrays
from ..analysis.structure_breakout import (
    StructureBreakEvent,
    detect_structure_breaks,
)
from ..analysis.structure_events import StructureEventKind
from ..core.atr import atr_series
from ..core.zigzag import PivotKind, ZigzagPivot, zigzag_indicator
from ..research.stats import block_bootstrap_ci
from .corpus import spot_path
from .excess_r import (
    Frame,
    Plan,
    bar_seconds,
    controls,
    horizon_bars,
    simulate_plan,
)

_SYMBOLS = ("ETHUSDT", "BTCUSDT")
_INTERVALS = ("1h", "4h")
_RATIO = 5
_SEED = 20261206
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "STRUCTURE_BREAK_ZIGZAG"
_MIN_N = 30


@dataclass(frozen=True, slots=True)
class Outcome:
    """一个事件的 ATR 屏障与结构止损结果。"""

    symbol: str
    interval: str
    kind: StructureEventKind
    event: StructureBreakEvent
    time: int
    r: float
    structure_r: float | None
    structure_target: bool | None


@dataclass(frozen=True, slots=True)
class Stats:
    """均值、标准误与样本量。"""

    mean: float
    se: float
    n: int


@dataclass(frozen=True, slots=True)
class Comparison:
    """事件组 vs 对照。"""

    interval: str
    kind: StructureEventKind
    n: int
    actual: float
    actual_se: float
    actual_block_low: float
    actual_block_high: float
    random: float
    random_se: float
    random_n: int
    flip: float
    flip_se: float
    flip_n: int
    excess_random: float
    excess_random_low: float
    excess_random_high: float
    excess_flip: float
    excess_flip_low: float
    excess_flip_high: float
    structure_n: int
    structure_mean: float
    structure_target_rate: float


def _load(symbol: str, interval: str) -> tuple[Frame, tuple[ZigzagPivot, ...]] | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    if len(raw) < 500:
        return None
    high = raw["high"].to_numpy(dtype=np.float64)
    low = raw["low"].to_numpy(dtype=np.float64)
    close = raw["close"].to_numpy(dtype=np.float64)
    frame = Frame(
        times=raw["time"].to_numpy(dtype=np.int64),
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
    )
    zigzag = zigzag_indicator(raw, atr_multiple=1.0, period=8)
    return frame, tuple(zigzag.pivots)


def summarize(values: list[float] | NDArray[np.float64]) -> Stats:
    arr = np.asarray(values, dtype=np.float64)
    if arr.size == 0:
        return Stats(mean=0.0, se=0.0, n=0)
    mean = float(arr.mean())
    se = float(arr.std(ddof=1) / math.sqrt(arr.size)) if arr.size > 1 else 0.0
    return Stats(mean=mean, se=se, n=int(arr.size))


def excess(actual: Stats, control: Stats) -> tuple[float, float, float]:
    if actual.n == 0 or control.n == 0:
        return 0.0, 0.0, 0.0
    excess = actual.mean - control.mean
    se = math.sqrt(actual.se**2 + control.se**2)
    return excess, excess - 1.96 * se, excess + 1.96 * se


def _outcomes(
    symbol: str,
    interval: str,
    frame: Frame,
    events: tuple[StructureBreakEvent, ...],
) -> list[Outcome]:
    plan = Plan(interval=interval)
    rows: list[Outcome] = []
    for event in events:
        value = simulate_plan(frame, event.index, event.direction, plan)
        if value is None:
            continue
        structure = _structure_r(frame, event, plan)
        rows.append(
            Outcome(
                symbol=symbol,
                interval=interval,
                kind=event.kind,
                event=event,
                time=int(frame.times[event.index]),
                r=value,
                structure_r=None if structure is None else structure[0],
                structure_target=None if structure is None else structure[1],
            )
        )
    return rows


def _structure_r(
    frame: Frame, event: StructureBreakEvent, plan: Plan
) -> tuple[float, bool] | None:
    stop = event.structure_stop
    if stop is None:
        return None
    risk = event.direction * (event.close - stop)
    if risk <= 0.0:
        return None
    target = event.close + event.direction * 2.0 * risk
    result = simulate_barrier_arrays(
        frame.high,
        frame.low,
        frame.close,
        trigger_index=event.index,
        direction=event.direction,
        entry=event.close,
        stop=stop,
        target=target,
        spec=BarrierSpec(max_hold_bars=horizon_bars(plan.interval)),
    )
    if result.r_net is None:
        return None
    return result.r_net, result.kind is BarrierKind.TARGET


def flip_entries(
    symbol: str,
    frame: Frame,
    pivots: tuple[ZigzagPivot, ...],
) -> list[tuple[str, int, int, int]]:
    rows: list[tuple[str, int, int, int]] = []
    for pivot in pivots:
        confirm = pivot.confirm_index
        if confirm is None or not (0 <= confirm < len(frame.close) - 1):
            continue
        direction = 1 if pivot.kind is PivotKind.LOW else -1
        rows.append((symbol, confirm, direction, int(frame.times[confirm])))
    return rows


def _flip_values(
    frame: Frame,
    entries: list[tuple[str, int, int, int]],
    plan: Plan,
) -> list[float]:
    values: list[float] = []
    for _, index, direction, _ in entries:
        value = simulate_plan(frame, index, direction, plan)
        if value is not None:
            values.append(value)
    return values


def _event_entries(
    symbol: str,
    frame: Frame,
    rows: list[Outcome],
) -> list[tuple[str, int, int, int]]:
    return [
        (
            symbol,
            row.event.index,
            row.event.direction,
            int(frame.times[row.event.index]),
        )
        for row in rows
    ]


def bucket_break_distance(value: float) -> str:
    if value < 0.25:
        return "<0.25"
    if value < 0.75:
        return "0.25-0.75"
    return ">=0.75"


def bucket_since_confirm(value: int) -> str:
    if value <= 2:
        return "<=2"
    if value <= 10:
        return "3-10"
    return ">10"


def _comparison(
    interval: str,
    kind: StructureEventKind,
    rows: list[Outcome],
    flips: list[float],
    random_values: list[float],
) -> Comparison:
    actual = summarize([row.r for row in rows])
    random_stats = summarize(random_values)
    flip_stats = summarize(flips)
    excess_random, low_random, high_random = excess(actual, random_stats)
    excess_flip, low_flip, high_flip = excess(actual, flip_stats)
    structure = [row.structure_r for row in rows if row.structure_r is not None]
    structure_stats = summarize(structure)
    block_low, block_high = block_bootstrap_ci(
        [(row.time, row.r) for row in rows],
        block_seconds=horizon_bars(interval) * bar_seconds(interval),
        seed=7,
    )
    return Comparison(
        interval=interval,
        kind=kind,
        n=actual.n,
        actual=actual.mean,
        actual_se=actual.se,
        actual_block_low=block_low,
        actual_block_high=block_high,
        random=random_stats.mean,
        random_se=random_stats.se,
        random_n=random_stats.n,
        flip=flip_stats.mean,
        flip_se=flip_stats.se,
        flip_n=flip_stats.n,
        excess_random=excess_random,
        excess_random_low=low_random,
        excess_random_high=high_random,
        excess_flip=excess_flip,
        excess_flip_low=low_flip,
        excess_flip_high=high_flip,
        structure_n=structure_stats.n,
        structure_mean=structure_stats.mean,
        structure_target_rate=_target_rate(rows),
    )


def _target_rate(rows: list[Outcome]) -> float:
    """结构止损列里目标命中比例；只用于展示。"""
    targets = [
        row.structure_target for row in rows if row.structure_target is not None
    ]
    if not targets:
        return 0.0
    return sum(1 for hit in targets if hit) / len(targets)


def evaluate() -> tuple[list[Comparison], list[dict[str, object]]]:
    """跑全部品种 × 周期，返回主表与分层行。"""
    comparisons: list[Comparison] = []
    strata: list[dict[str, object]] = []

    for interval in _INTERVALS:
        plan = Plan(interval=interval)
        pooled: dict[StructureEventKind, list[Outcome]] = {
            StructureEventKind.BOS: [],
            StructureEventKind.CHOCH: [],
        }
        pooled_random: dict[StructureEventKind, list[float]] = {
            StructureEventKind.BOS: [],
            StructureEventKind.CHOCH: [],
        }
        pooled_flip: list[float] = []
        per_symbol: dict[str, dict[StructureEventKind, list[Outcome]]] = {}

        for symbol in _SYMBOLS:
            loaded = _load(symbol, interval)
            if loaded is None:
                continue
            frame, pivots = loaded
            events = detect_structure_breaks(pivots, frame.close, frame.atr)
            rows = _outcomes(symbol, interval, frame, events)
            flips = _flip_values(frame, flip_entries(symbol, frame, pivots), plan)
            pooled_flip.extend(flips)
            per_symbol[symbol] = {
                StructureEventKind.BOS: [],
                StructureEventKind.CHOCH: [],
            }

            for kind in (StructureEventKind.BOS, StructureEventKind.CHOCH):
                subset = [row for row in rows if row.kind is kind]
                per_symbol[symbol][kind] = subset
                pooled[kind].extend(subset)
                if not subset:
                    continue
                entries = _event_entries(symbol, frame, subset)
                rng = np.random.default_rng(
                    _SEED + zlib.crc32(f"{interval}:{kind.value}:{symbol}".encode())
                )
                random_values = controls(
                    frame, entries, plan, ratio=_RATIO, rng=rng
                )
                pooled_random[kind].extend(float(value) for value in random_values)

        for kind in (StructureEventKind.BOS, StructureEventKind.CHOCH):
            rows = pooled[kind]
            if not rows:
                continue
            comparisons.append(
                _comparison(
                    interval,
                    kind,
                    rows,
                    pooled_flip,
                    pooled_random[kind],
                )
            )
            strata.extend(_strata(interval, kind, rows))

        for symbol, by_kind in per_symbol.items():
            for kind, rows in by_kind.items():
                if not rows:
                    continue
                values = [row.r for row in rows]
                summary = summarize(values)
                strata.append(
                    {
                        "table": "symbol",
                        "interval": interval,
                        "symbol": symbol,
                        "kind": kind.value,
                        "bucket": "",
                        "n": summary.n,
                        "mean": summary.mean,
                        "insufficient": summary.n < _MIN_N,
                    }
                )

    return comparisons, strata


def _strata(
    interval: str,
    kind: StructureEventKind,
    rows: list[Outcome],
) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    dimensions: tuple[tuple[str, Callable[[Outcome], str]], ...] = (
        ("year", lambda row: str(datetime.fromtimestamp(row.time, UTC).year)),
        ("break_distance_atr", lambda row: bucket_break_distance(row.event.break_distance_atr)),
        ("bars_since_confirm", lambda row: bucket_since_confirm(row.event.bars_since_confirm)),
        ("level_label", lambda row: row.event.level_label.value),
        (
            "reclaim_within_bars",
            lambda row: "unknown"
            if row.event.reclaim_within_bars is None
            else str(row.event.reclaim_within_bars).lower(),
        ),
    )
    for name, key in dimensions:
        groups: dict[str, list[float]] = {}
        for row in rows:
            groups.setdefault(str(key(row)), []).append(row.r)
        for bucket, values in sorted(groups.items()):
            summary = summarize(values)
            out.append(
                {
                    "table": "stratum",
                    "interval": interval,
                    "symbol": "",
                    "kind": kind.value,
                    "dimension": name,
                    "bucket": bucket,
                    "n": summary.n,
                    "mean": summary.mean,
                    "insufficient": summary.n < _MIN_N,
                }
            )
    return out


def _write(comparisons: list[Comparison], strata: list[dict[str, object]]) -> Path:
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT_DIR / f"{_OUTPUT_STEM}.md"
    lines = [
        "# Zigzag 结构突破事件表（探索性）",
        "",
        "- 事件：AlphaTrend Zigzag（period=8, atr_multiple=1.0）折点；BOS/CHoCH 状态机",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 / 14bp",
        "- 随机对照：同品种同周期同方向，5 倍事件数",
        "- flip 对照：折点确认根入场（LOW 多 / HIGH 空），同一 ATR 屏障",
        "- 结构止损：最近反向折点，2R 目标；R 以真实结构风险归一，不能与 ATR 列直接比大小",
        f"- 生成于 {datetime.now(UTC).isoformat()}",
        "",
        "## 主表（品种合并）",
        "",
        "| 周期 | 事件 | n | 事件 R [block CI] | 随机 R | 超额(随机) | flip R | 超额(flip) | 结构 n | 结构 R | 结构目标率 |",
        "| --- | --- | ---: | --- | ---: | --- | ---: | --- | ---: | ---: | ---: |",
    ]
    for row in comparisons:
        lines.append(
            f"| {row.interval} | {row.kind.value} | {row.n} | "
            f"{row.actual:+.3f} [{row.actual_block_low:+.3f},{row.actual_block_high:+.3f}] | "
            f"{row.random:+.3f} | "
            f"{_fmt_excess(row.excess_random, row.excess_random_low, row.excess_random_high)} | "
            f"{row.flip:+.3f} | "
            f"{_fmt_excess(row.excess_flip, row.excess_flip_low, row.excess_flip_high)} | "
            f"{row.structure_n} | {row.structure_mean:+.3f} | {row.structure_target_rate:.1%} |"
        )

    lines.extend(
        [
            "",
            "## 分年",
            "",
            "| 周期 | 事件 | 年 | n | 均值 R | 样本 |",
            "| --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in strata:
        if row["table"] != "stratum" or row["dimension"] != "year":
            continue
        lines.append(
            f"| {row['interval']} | {row['kind']} | {row['bucket']} | {row['n']} | "
            f"{_num(row['mean']):+.3f} | "
            f"{'INSUFFICIENT' if row['insufficient'] else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 分层（事件 R）",
            "",
            "| 周期 | 事件 | 维度 | 桶 | n | 均值 R | 样本 |",
            "| --- | --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in strata:
        if row["table"] != "stratum" or row["dimension"] == "year":
            continue
        lines.append(
            f"| {row['interval']} | {row['kind']} | {row['dimension']} | {row['bucket']} | "
            f"{row['n']} | {_num(row['mean']):+.3f} | "
            f"{'INSUFFICIENT' if row['insufficient'] else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 分品种",
            "",
            "| 周期 | 品种 | 事件 | n | 均值 R | 样本 |",
            "| --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for row in strata:
        if row["table"] != "symbol":
            continue
        lines.append(
            f"| {row['interval']} | {row['symbol']} | {row['kind']} | {row['n']} | "
            f"{_num(row['mean']):+.3f} | "
            f"{'INSUFFICIENT' if row['insufficient'] else 'ok'} |"
        )

    lines.extend(
        [
            "",
            "## 判读",
            "",
            "- n < 30 的格子标 INSUFFICIENT，只看方向，不下结论。",
            "- 事件 R 的 block CI 按时间块重采样，是主 CI；超额 CI 用两样本独立近似，",
            "  忽略事件重叠，偏窄，只作辅助。",
            "- 超额为正只说明该组事件在样本内优于对照，不等于可交易 edge；",
            "  必须再看分年、分品种、成本与 holdout，且不得回调 buffer/折点参数救活。",
            "- 结构止损列的风险距离由折点决定，R 与 ATR 列不同尺度；只能同列比较。",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "comparisons": [
                    {
                        "interval": row.interval,
                        "kind": row.kind.value,
                        "n": row.n,
                        "actual": row.actual,
                        "actual_se": row.actual_se,
                        "actual_block_ci": [
                            row.actual_block_low,
                            row.actual_block_high,
                        ],
                        "random": row.random,
                        "random_se": row.random_se,
                        "random_n": row.random_n,
                        "flip": row.flip,
                        "flip_se": row.flip_se,
                        "flip_n": row.flip_n,
                        "excess_random": row.excess_random,
                        "excess_random_ci": [
                            row.excess_random_low,
                            row.excess_random_high,
                        ],
                        "excess_flip": row.excess_flip,
                        "excess_flip_ci": [
                            row.excess_flip_low,
                            row.excess_flip_high,
                        ],
                        "structure_n": row.structure_n,
                        "structure_mean": row.structure_mean,
                        "structure_target_rate": row.structure_target_rate,
                    }
                    for row in comparisons
                ],
                "strata": strata,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _fmt_excess(value: float, low: float, high: float) -> str:
    return f"**{value:+.3f}** [{low:+.3f}, {high:+.3f}]"


def _num(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def main() -> None:
    comparisons, strata = evaluate()
    path = _write(comparisons, strata)
    print(f"written: {path}")
    for row in comparisons:
        print(
            f"{row.interval:>2} {row.kind.value:<5} n={row.n:<4} "
            f"事件{row.actual:+.3f} 随机{row.random:+.3f} "
            f"超额{row.excess_random:+.3f} flip{row.flip:+.3f} "
            f"结构{row.structure_mean:+.3f}"
        )


if __name__ == "__main__":
    main()
