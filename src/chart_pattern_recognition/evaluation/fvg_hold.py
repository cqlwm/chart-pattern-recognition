"""趋势回抽遇到 FVG 时的反弹概率（条件概率 + 同趋势对照）。

样本单位 = 一次“趋势方向上的 FVG 首次被触及”：

- 形成：多头 `low[i] > high[i-2]`，空头 `high[i] < low[i-2]`，且当时处于趋势方向；
- 触及：`max_wait` 根内价格首次进入缺口区间；
- 反弹：从触及收盘起，`race_atr` 个 ATR 的对称竞速，先到顺势一方的算反弹；
- 缺口守住：收盘先回到缺口近边上方 / 先跌破远边，两者先到先算。

对照组 = **同趋势、同样回抽深度、但不是 FVG 触及**的 K 线，用完全相同的竞速规则。
只有 FVG 组显著高于对照组，“FVG 有支撑/阻力”才成立。

只读 `.data/*.parquet`，写 `.data/trade-review/FVG_HOLD*.md/.json`；
不写 evidence、不追加台账。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.atr import atr_series, ema_series
from .corpus import spot_files
from .trend_breakout_retest import load_trend_bars

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")


class Outcome(StrEnum):
    """对称竞速的三种结局。"""

    RESUME = "resume"
    FAIL = "fail"
    TIMEOUT = "timeout"


class ZoneResult(StrEnum):
    """缺口本身是否守住。"""

    HOLD = "hold"
    FILL = "fill"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class HoldSpec:
    """FVG 触及统计参数；预注册后不得原地调参。"""

    version: str = "fvg-hold-v1"
    max_wait: int = 60
    depth_lookback: int = 20
    horizon: int = 30
    race_atr: float = 1.0
    control_depth_atr: float = 0.5

    def __post_init__(self) -> None:
        if self.max_wait <= 0 or self.horizon <= 0 or self.depth_lookback < 2:
            raise ValueError("max_wait / horizon 必须为正，depth_lookback 至少 2")
        if self.race_atr <= 0.0 or self.control_depth_atr <= 0.0:
            raise ValueError("race_atr / control_depth_atr 必须为正")


DEFAULT_HOLD_SPEC = HoldSpec()


@dataclass(frozen=True, slots=True)
class ZoneEvent:
    """一次缺口触及或对照回抽。"""

    symbol: str
    direction: int
    formed_index: int
    touch_index: int
    gap_atr: float
    dip_atr: float
    outcome: Outcome
    zone_result: ZoneResult
    bars: int
    year: int
    is_fvg: bool


@dataclass(frozen=True, slots=True)
class RateCell:
    """一个分组的反弹率。"""

    label: str
    fvg_n: int
    fvg_rate: float | None
    fvg_zone_hold: float | None
    control_n: int
    control_rate: float | None
    lift: float | None


@dataclass(frozen=True, slots=True)
class HoldStudy:
    """全部事件与分组。"""

    events: tuple[ZoneEvent, ...]
    cells: tuple[RateCell, ...]
    zones: int
    touched: int

    @property
    def fvg(self) -> tuple[ZoneEvent, ...]:
        return tuple(item for item in self.events if item.is_fvg)

    @property
    def control(self) -> tuple[ZoneEvent, ...]:
        return tuple(item for item in self.events if not item.is_fvg)


def _align_trend(
    bars: pd.DataFrame,
    trend_bars: pd.DataFrame,
    bucket_seconds: int = 14400,
) -> np.ndarray:
    """1d 趋势方向对齐到 4h；只用上一根已收盘日线。"""
    close = trend_bars["close"].to_numpy(dtype=np.float64)
    ema = np.asarray(ema_series(close, period=200), dtype=np.float64)
    previous = np.full(close.shape, np.nan, dtype=np.float64)
    if len(ema) > 6:
        previous[6:] = ema[:-6]
    up = (close > ema) & (ema > previous)
    down = (close < ema) & (ema < previous)
    signed = up.astype(np.float64) - down.astype(np.float64)
    high_bucket = (
        trend_bars["time"].to_numpy(dtype=np.int64) // bucket_seconds
    ) * bucket_seconds
    lookup: dict[int, float] = {}
    for bucket, value in zip(high_bucket, signed):
        lookup[int(bucket)] = float(value)
    low_bucket = (
        bars["time"].to_numpy(dtype=np.int64) // bucket_seconds
    ) * bucket_seconds
    aligned = np.asarray(
        [lookup.get(int(bucket) - bucket_seconds, 0.0) for bucket in low_bucket],
        dtype=np.float64,
    )
    return np.sign(aligned).astype(np.int8)


def find_zones(
    high: np.ndarray,
    low: np.ndarray,
    trend: np.ndarray,
) -> list[tuple[int, int, float, float]]:
    """全部趋势向 FVG：返回 (方向, 形成下标, 下沿, 上沿)。"""
    zones: list[tuple[int, int, float, float]] = []
    for index in range(2, len(high)):
        if trend[index] > 0 and low[index] > high[index - 2]:
            zones.append((1, index, float(high[index - 2]), float(low[index])))
        elif trend[index] < 0 and high[index] < low[index - 2]:
            zones.append((-1, index, float(high[index]), float(low[index - 2])))
    return zones


def find_touch(
    high: np.ndarray,
    low: np.ndarray,
    trend: np.ndarray,
    direction: int,
    formed: int,
    gap_low: float,
    gap_high: float,
    spec: HoldSpec = DEFAULT_HOLD_SPEC,
) -> int | None:
    """形成后 max_wait 根内首次进入缺口，且趋势仍然同向。"""
    end = min(len(high) - 1, formed + spec.max_wait)
    for index in range(formed + 1, end + 1):
        if trend[index] != direction:
            return None
        touched = low[index] <= gap_high if direction > 0 else high[index] >= gap_low
        if touched:
            return index
    return None


def race(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    atr: np.ndarray,
    index: int,
    direction: int,
    spec: HoldSpec = DEFAULT_HOLD_SPEC,
) -> tuple[Outcome, int]:
    """从收盘起 ±race_atr ATR 对称竞速；同根先算失败。"""
    entry = float(close[index])
    atr_i = float(atr[index])
    if not isfinite(atr_i) or atr_i <= 0.0:
        return Outcome.TIMEOUT, 0
    favourable = entry + direction * spec.race_atr * atr_i
    adverse = entry - direction * spec.race_atr * atr_i
    end = min(len(close) - 1, index + spec.horizon)
    for k in range(index + 1, end + 1):
        hit_adverse = low[k] <= adverse if direction > 0 else high[k] >= adverse
        if hit_adverse:
            return Outcome.FAIL, k - index
        hit_favourable = (
            high[k] >= favourable if direction > 0 else low[k] <= favourable
        )
        if hit_favourable:
            return Outcome.RESUME, k - index
    return Outcome.TIMEOUT, end - index


def zone_outcome(
    close: np.ndarray,
    index: int,
    direction: int,
    gap_low: float,
    gap_high: float,
    spec: HoldSpec = DEFAULT_HOLD_SPEC,
) -> tuple[ZoneResult, int]:
    """缺口是否守住：先收回近边上方算守住，先跌破远边算击穿。"""
    end = min(len(close) - 1, index + spec.horizon)
    for k in range(index, end + 1):
        value = float(close[k])
        if direction > 0:
            if value < gap_low:
                return ZoneResult.FILL, k - index
            if value > gap_high:
                return ZoneResult.HOLD, k - index
        else:
            if value > gap_high:
                return ZoneResult.FILL, k - index
            if value < gap_low:
                return ZoneResult.HOLD, k - index
    return ZoneResult.TIMEOUT, end - index


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
    trend_bars: pd.DataFrame,
    spec: HoldSpec = DEFAULT_HOLD_SPEC,
    *,
    bucket_seconds: int = 14400,
) -> tuple[list[ZoneEvent], int]:
    """返回该品种的全部事件与缺口形成数。"""
    high = bars["high"].to_numpy(dtype=np.float64)
    low = bars["low"].to_numpy(dtype=np.float64)
    close = bars["close"].to_numpy(dtype=np.float64)
    times = bars["time"].to_numpy(dtype=np.int64)
    atr = np.asarray(
        atr_series(bars["high"], bars["low"], bars["close"], period=8),
        dtype=np.float64,
    )
    trend = _align_trend(bars, trend_bars, bucket_seconds)
    rolling_high = (
        pd.Series(high).rolling(spec.depth_lookback, min_periods=5).max().to_numpy()
    )
    rolling_low = (
        pd.Series(low).rolling(spec.depth_lookback, min_periods=5).min().to_numpy()
    )
    zones = find_zones(high, low, trend)
    events: list[ZoneEvent] = []
    used: set[int] = set()
    for direction, formed, gap_low, gap_high in zones:
        touch = find_touch(
            high, low, trend, direction, formed, gap_low, gap_high, spec
        )
        if touch is None or touch in used:
            continue
        if not isfinite(float(atr[formed])) or float(atr[formed]) <= 0.0:
            continue
        used.add(touch)
        outcome, bars_held = race(high, low, close, atr, touch, direction, spec)
        zone_result, _ = zone_outcome(
            close, touch, direction, gap_low, gap_high, spec
        )
        events.append(
            ZoneEvent(
                symbol=symbol,
                direction=direction,
                formed_index=formed,
                touch_index=touch,
                gap_atr=(gap_high - gap_low) / float(atr[formed]),
                dip_atr=(
                    (float(rolling_high[touch]) - float(low[touch]))
                    if direction > 0
                    else (float(high[touch]) - float(rolling_low[touch]))
                )
                / float(atr[touch]),
                outcome=outcome,
                zone_result=zone_result,
                bars=bars_held,
                year=int(pd.Timestamp(int(times[touch]), unit="s").year),
                is_fvg=True,
            )
        )
    events.extend(
        _control_events(
            symbol, high, low, close, atr, trend, rolling_high, rolling_low,
            times, used, spec,
        )
    )
    return events, len(zones)


def _control_events(
    symbol: str,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    atr: np.ndarray,
    trend: np.ndarray,
    rolling_high: np.ndarray,
    rolling_low: np.ndarray,
    times: np.ndarray,
    used: set[int],
    spec: HoldSpec,
) -> list[ZoneEvent]:
    """同趋势、同深度、非 FVG 触及的对照回抽。"""
    events: list[ZoneEvent] = []
    for index in range(spec.depth_lookback, len(close)):
        direction = int(trend[index])
        if direction == 0 or index in used:
            continue
        atr_i = float(atr[index])
        if not isfinite(atr_i) or atr_i <= 0.0:
            continue
        depth = (
            (float(rolling_high[index]) - float(low[index]))
            if direction > 0
            else (float(high[index]) - float(rolling_low[index]))
        ) / atr_i
        if depth < spec.control_depth_atr:
            continue
        outcome, bars_held = race(high, low, close, atr, index, direction, spec)
        events.append(
            ZoneEvent(
                symbol=symbol,
                direction=direction,
                formed_index=index,
                touch_index=index,
                gap_atr=0.0,
                dip_atr=depth,
                outcome=outcome,
                zone_result=ZoneResult.TIMEOUT,
                bars=bars_held,
                year=int(pd.Timestamp(int(times[index]), unit="s").year),
                is_fvg=False,
            )
        )
    return events


def build_study(
    data_dir: Path,
    *,
    entry_interval: str = "4h",
    trend_interval: str = "1d",
    spec: HoldSpec = DEFAULT_HOLD_SPEC,
) -> HoldStudy:
    """读缓存、逐品种扫描并汇总。"""
    events: list[ZoneEvent] = []
    zones = 0
    touched = 0
    for path in spot_files(entry_interval, data_dir=data_dir):
        symbol = path.stem.rsplit("_", 1)[0]
        bars = pd.read_parquet(path).reset_index(drop=True)
        trend_bars = load_trend_bars(data_dir, symbol, trend_interval)
        found, count = scan_symbol(
            symbol, bars, trend_bars, spec, bucket_seconds=_seconds(trend_interval)
        )
        events.extend(found)
        zones += count
        touched += sum(1 for item in found if item.is_fvg)
    cells = summarize(tuple(events))
    return HoldStudy(tuple(events), cells, zones, touched)


def summarize(events: Sequence[ZoneEvent]) -> tuple[RateCell, ...]:
    """总体 + 三个切面 + 年份。"""
    fvg = [item for item in events if item.is_fvg]
    control = [item for item in events if not item.is_fvg]
    cells: list[RateCell] = [_cell("全部", fvg, control)]

    for direction, label in ((1, "多头"), (-1, "空头")):
        cells.append(
            _cell(
                label,
                [item for item in fvg if item.direction == direction],
                [item for item in control if item.direction == direction],
            )
        )
    for bucket, label in (
        ((-np.inf, 0.5), "缺口 <0.5 ATR"),
        ((0.5, 1.0), "缺口 0.5–1 ATR"),
        ((1.0, np.inf), "缺口 ≥1 ATR"),
    ):
        low, high = bucket
        cells.append(
            _cell(
                label,
                [item for item in fvg if low <= item.gap_atr < high],
                [item for item in control if low <= item.dip_atr < high],
            )
        )
    for bucket, label in (
        ((0.0, 1.0), "回抽 <1 ATR"),
        ((1.0, 2.0), "回抽 1–2 ATR"),
        ((2.0, np.inf), "回抽 ≥2 ATR"),
    ):
        low, high = bucket
        cells.append(
            _cell(
                label,
                [item for item in fvg if low <= item.dip_atr < high],
                [item for item in control if low <= item.dip_atr < high],
            )
        )
    for year in sorted({item.year for item in events}):
        cells.append(
            _cell(
                str(year),
                [item for item in fvg if item.year == year],
                [item for item in control if item.year == year],
            )
        )
    return tuple(cells)


def _cell(
    label: str,
    fvg: Sequence[ZoneEvent],
    control: Sequence[ZoneEvent],
) -> RateCell:
    fvg_rate = _rate(fvg)
    control_rate = _rate(control)
    return RateCell(
        label=label,
        fvg_n=len(fvg),
        fvg_rate=fvg_rate,
        fvg_zone_hold=_hold_rate(fvg),
        control_n=len(control),
        control_rate=control_rate,
        lift=(
            None
            if fvg_rate is None or control_rate is None
            else fvg_rate - control_rate
        ),
    )


def _rate(events: Sequence[ZoneEvent]) -> float | None:
    decided = [item for item in events if item.outcome is not Outcome.TIMEOUT]
    if not decided:
        return None
    return sum(1 for item in decided if item.outcome is Outcome.RESUME) / len(decided)


def _hold_rate(events: Sequence[ZoneEvent]) -> float | None:
    decided = [item for item in events if item.zone_result is not ZoneResult.TIMEOUT]
    if not decided:
        return None
    return sum(1 for item in decided if item.zone_result is ZoneResult.HOLD) / len(decided)


def render_markdown(
    study: HoldStudy,
    generated_at: str,
    *,
    entry_interval: str = "4h",
    trend_interval: str = "1d",
    spec: HoldSpec = DEFAULT_HOLD_SPEC,
) -> str:
    """渲染条件概率与对照。"""
    lines = [
        f"# 趋势回抽遇 FVG 的反弹概率（{trend_interval} 趋势 + {entry_interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 缺口形成：{study.zones}；首次触及：{study.touched}",
        (
            f"- 反弹定义：从触及收盘起 ±{spec.race_atr:.1f} ATR 对称竞速，"
            f"{spec.horizon} 根内先到顺势方算反弹；同根先算失败"
        ),
        "- 守住定义：收盘先回到缺口近边上方算守住，先跌破远边算击穿",
        (
            f"- 对照：同趋势、回抽 ≥{spec.control_depth_atr:.1f} ATR、"
            "且不是 FVG 触及的 K 线，规则完全相同"
        ),
        "",
        "> 诊断，不写 evidence、不追加台账。",
        "",
        "| 分组 | FVG n | 反弹率 | 缺口守住 | 对照 n | 对照反弹率 | lift |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in study.cells:
        lines.append(
            f"| {cell.label} | {cell.fvg_n} | {_pct(cell.fvg_rate)} | "
            f"{_pct(cell.fvg_zone_hold)} | {cell.control_n} | "
            f"{_pct(cell.control_rate)} | {_signed(cell.lift)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- lift = FVG 反弹率 − 同深度非 FVG 回抽反弹率；只有 lift 显著为正，FVG 才是支撑/阻力。",
            "- 反弹率只统计已决出胜负的样本（超时剔除），同时给 n。",
            "- 缺口守住率单独看：它是“回到缺口上方”，不等于趋势继续。",
        ]
    )
    return "\n".join(lines) + "\n"


def _seconds(interval: str) -> int:
    return {"1h": 3600, "4h": 14400, "1d": 86400}[interval]


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="FVG 触及反弹概率")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--entry-interval", default="4h")
    parser.add_argument("--trend-interval", default="1d")
    args = parser.parse_args(argv)

    study = build_study(
        args.data_dir,
        entry_interval=args.entry_interval,
        trend_interval=args.trend_interval,
    )
    if not study.events:
        print("没有事件")
        return
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        study,
        generated_at,
        entry_interval=args.entry_interval,
        trend_interval=args.trend_interval,
    )
    payload = {
        "generated_at": generated_at,
        "entry_interval": args.entry_interval,
        "trend_interval": args.trend_interval,
        "zones": study.zones,
        "touched": study.touched,
        "cells": [
            {
                "label": cell.label,
                "fvg_n": cell.fvg_n,
                "fvg_rate": cell.fvg_rate,
                "fvg_zone_hold": cell.fvg_zone_hold,
                "control_n": cell.control_n,
                "control_rate": cell.control_rate,
                "lift": cell.lift,
            }
            for cell in study.cells
        ],
        "events": [
            {
                "symbol": item.symbol,
                "direction": item.direction,
                "touch_index": item.touch_index,
                "gap_atr": item.gap_atr,
                "dip_atr": item.dip_atr,
                "outcome": item.outcome.value,
                "zone_result": item.zone_result.value,
                "bars": item.bars,
                "year": item.year,
                "is_fvg": item.is_fvg,
            }
            for item in study.events
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    suffix = (
        ""
        if args.entry_interval == "4h" and args.trend_interval == "1d"
        else f"_{args.entry_interval}_{args.trend_interval}"
    )
    md = args.output_dir / f"FVG_HOLD{suffix}.md"
    js = args.output_dir / f"FVG_HOLD{suffix}.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"FVG 触及统计已写入 {md} 与 {js}")


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.1%}"


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
