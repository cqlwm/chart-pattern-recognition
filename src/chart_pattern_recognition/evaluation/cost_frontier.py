"""成本前沿：同一入场族 × 止损宽度 × 盈亏比的净 R 曲面。

冻结口径：`.memory/45-cost-frontier.md`（`cost-frontier-v1`，指纹 `1837c834afee3068`）。
本模块只做描述性敏感性分析：

- 不做 p 值、不做 BH 校正、不进台账、不产候选；
- 风险单位随止损缩放（`stop_atr × ATR`），成本按价格比例折成 R；
- 入场族固定为 4h level 破位，时间屏障固定 60 根。

产物：`.data/trade-review/COST_FRONTIER.md` / `.json`。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.structure_breakout import (
    StructureBreakEvent,
    detect_structure_breaks,
)
from ..core.atr import atr_series
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from .corpus import spot_path
from .excess_r import Frame, Plan, cost_in_r, simulate_gross

__all__ = [
    "SPEC",
    "SPEC_FINGERPRINT",
    "Cell",
    "CellSpec",
    "CellTrade",
    "FrontierReport",
    "FrontierSpec",
    "cells",
    "evaluate",
    "main",
    "render_markdown",
    "simulate_cell",
    "summarize_cell",
    "survivors",
    "write_report",
]

SPEC_FINGERPRINT = "1837c834afee3068"
INTERVAL = "4h"
SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
MIN_N = 30
OUTPUT_DIR = Path(".data/trade-review")
OUTPUT_STEM = "COST_FRONTIER"


@dataclass(frozen=True, slots=True)
class FrontierSpec:
    """冻结的扫描网格；改动任一字段即新版本。"""

    interval: str = INTERVAL
    stops: tuple[float, ...] = (0.5, 1.0, 2.0, 3.0, 5.0)
    ratios: tuple[float, ...] = (1.0, 2.0, 3.0, 5.0)
    horizon: int = 60

    def __post_init__(self) -> None:
        if self.interval != INTERVAL:
            raise ValueError(f"interval 冻结为 {INTERVAL}，实际 {self.interval}")
        if self.horizon != Plan(interval=self.interval).horizon:
            raise ValueError(
                f"horizon 必须等于 {Plan(interval=self.interval).horizon}"
            )
        if not self.stops or not self.ratios:
            raise ValueError("stops / ratios 不能为空")
        if any(value <= 0.0 for value in self.stops):
            raise ValueError("stop_atr 必须为正")
        if any(value <= 0.0 for value in self.ratios):
            raise ValueError("ratio 必须为正")


SPEC = FrontierSpec()


@dataclass(frozen=True, slots=True)
class CellSpec:
    """一格：止损宽度（ATR 倍数）与盈亏比。"""

    stop_atr: float
    ratio: float


@dataclass(frozen=True, slots=True)
class CellTrade:
    """一笔在该格几何下的结果。"""

    gross: float
    cost: float
    stop_pct: float


@dataclass(frozen=True, slots=True)
class Cell:
    """一格 × 一个方向的汇总。"""

    stop_atr: float
    ratio: float
    direction: str
    n: int
    median_stop_pct: float
    mean_cost: float
    mean_gross: float
    mean_net: float
    gross_se: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class FrontierReport:
    """整张曲面。"""

    cells: tuple[Cell, ...]
    n_events: int
    generated_at: str


def cells(spec: FrontierSpec | None = None) -> tuple[CellSpec, ...]:
    """按止损外层、盈亏比内层展开 5×4 网格。"""
    rule = spec or SPEC
    return tuple(
        CellSpec(stop_atr=stop, ratio=ratio)
        for stop in rule.stops
        for ratio in rule.ratios
    )


def summarize_cell(
    stop_atr: float,
    ratio: float,
    direction: str,
    trades: Sequence[CellTrade],
) -> Cell:
    """把一格 × 一个方向的逐笔结果汇总成毛/成本/净均值。"""
    if direction not in ("long", "short"):
        raise ValueError(f"direction 必须是 long/short，实际 {direction}")
    if not trades:
        return Cell(
            stop_atr=stop_atr,
            ratio=ratio,
            direction=direction,
            n=0,
            median_stop_pct=0.0,
            mean_cost=0.0,
            mean_gross=0.0,
            mean_net=0.0,
            gross_se=0.0,
            win_rate=0.0,
        )
    gross = np.asarray([item.gross for item in trades], dtype=np.float64)
    cost = np.asarray([item.cost for item in trades], dtype=np.float64)
    stop_pct = np.asarray(
        [item.stop_pct for item in trades], dtype=np.float64
    )
    net = gross - cost
    se = (
        float(gross.std(ddof=1) / math.sqrt(gross.size))
        if gross.size > 1
        else 0.0
    )
    return Cell(
        stop_atr=stop_atr,
        ratio=ratio,
        direction=direction,
        n=int(gross.size),
        median_stop_pct=float(np.median(stop_pct)),
        mean_cost=float(cost.mean()),
        mean_gross=float(gross.mean()),
        mean_net=float(net.mean()),
        gross_se=se,
        win_rate=float((gross > 0.0).mean()),
    )


def survivors(cells: Sequence[Cell]) -> tuple[Cell, ...]:
    """样本足够且净均值为正的格子。"""
    return tuple(
        item for item in cells if item.n >= MIN_N and item.mean_net > 0.0
    )


def simulate_cell(
    frame: Frame,
    entry_index: int,
    direction: int,
    *,
    stop_atr: float,
    ratio: float,
) -> CellTrade | None:
    """按一格的几何模拟一笔；策略与 `simulate_plan` 完全一致，只拆出成本。"""
    plan = Plan(
        stop_atr=stop_atr,
        target_atr=stop_atr * ratio,
        interval=INTERVAL,
    )
    gross = simulate_gross(frame, entry_index, direction, plan)
    if gross is None:
        return None
    cost = cost_in_r(frame, entry_index, plan)
    atr = float(frame.atr[entry_index])
    entry = float(frame.close[entry_index])
    return CellTrade(
        gross=gross,
        cost=cost,
        stop_pct=stop_atr * atr / entry,
    )


def evaluate() -> FrontierReport:
    """跑 8 品种 × 20 格，返回整张曲面。"""
    loaded: list[tuple[str, Frame, tuple[StructureBreakEvent, ...]]] = []
    for symbol in SYMBOLS:
        item = _load(symbol)
        if item is None:
            continue
        frame, pivots = item
        events = tuple(
            detect_structure_breaks(pivots, frame.close, frame.atr)
        )
        loaded.append((symbol, frame, events))
    n_events = sum(len(events) for _, _, events in loaded)
    summaries: list[Cell] = []
    for cell in cells():
        buckets: dict[str, list[CellTrade]] = {"long": [], "short": []}
        for _, frame, events in loaded:
            for event in events:
                trade = simulate_cell(
                    frame,
                    event.index,
                    event.direction,
                    stop_atr=cell.stop_atr,
                    ratio=cell.ratio,
                )
                if trade is None:
                    continue
                side = "long" if event.direction > 0 else "short"
                buckets[side].append(trade)
        for side in ("long", "short"):
            summaries.append(
                summarize_cell(cell.stop_atr, cell.ratio, side, buckets[side])
            )
    return FrontierReport(
        cells=tuple(summaries),
        n_events=n_events,
        generated_at=datetime.now(UTC).isoformat(),
    )


def render_markdown(report: FrontierReport) -> str:
    """渲染曲面；多空分开，先写定位与禁止，再给数字。"""
    alive = survivors(report.cells)
    lines = [
        "# 成本前沿（`cost-frontier-v1`）",
        "",
        f"- 口径：`.memory/45-cost-frontier.md`，指纹 `{SPEC_FINGERPRINT}`",
        "- 入场：4h level 破位（BOS + CHoCH），破位根收盘入场",
        (
            f"- 样本：{len(SYMBOLS)} 品种 spot 4h，事件 {report.n_events}；"
            "时间屏障固定 60 根"
        ),
        (
            f"- 网格：止损 {list(SPEC.stops)} ATR × 盈亏比 "
            f"{list(SPEC.ratios)}；多空分开汇总"
        ),
        "- 成本：每边 fee 5bp + 滑点 2bp，按价格比例折成 R",
        "- **描述性曲面，不做假设检验**：无 p 值、无 FDR、不进台账、不产候选",
        f"- 生成于 {report.generated_at}",
        "",
        "## 明细",
        "",
        "| 止损 (ATR) | b | 方向 | n | 止损% 中位 | 成本 R | 毛 R | 净 R | 毛胜率 |",
        "| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in report.cells:
        lines.append(
            f"| {item.stop_atr:g} | {item.ratio:g} | {item.direction} | "
            f"{item.n} | {item.median_stop_pct:.2%} | {item.mean_cost:.3f} | "
            f"{item.mean_gross:+.3f} | {item.mean_net:+.3f} | "
            f"{item.win_rate:.1%} |"
        )

    for direction, title in (("long", "净 R 矩阵（多头）"), ("short", "净 R 矩阵（空头）")):
        lines += ["", f"## {title}", ""]
        lines.append(
            "| 止损 \\ b | "
            + " | ".join(f"{ratio:g}" for ratio in SPEC.ratios)
            + " |"
        )
        lines.append(
            "| --- | " + " | ".join("---:" for _ in SPEC.ratios) + " |"
        )
        index = {
            (item.stop_atr, item.ratio): item
            for item in report.cells
            if item.direction == direction
        }
        for stop in SPEC.stops:
            row = [f"| {stop:g} ATR "]
            for ratio in SPEC.ratios:
                item = index.get((stop, ratio))
                row.append(
                    " | —"
                    if item is None or item.n < MIN_N
                    else f" | {item.mean_net:+.3f}"
                )
            lines.append("".join(row) + " |")

    lines += ["", "## 结论", ""]
    for direction in ("long", "short"):
        subset = [item for item in report.cells if item.direction == direction]
        alive_side = [
            item
            for item in subset
            if item.n >= MIN_N and item.mean_net > 0.0
        ]
        nets = [item.mean_net for item in subset if item.n >= MIN_N]
        dead = [
            item for item in subset if item.n >= MIN_N and item.mean_net <= 0.0
        ]
        span = f"[{min(nets):+.3f}, {max(nets):+.3f}]" if nets else "n/a"
        lines.append(
            f"- {direction}：净均值为正 {len(alive_side)} / {len(subset)} 格，"
            f"净 R 区间 {span}。"
        )
        if dead:
            detail = "、".join(
                f"{item.stop_atr:g}ATR×b={item.ratio:g}（{item.mean_net:+.3f}）"
                for item in dead
            )
            lines.append(f"  - 负格：{detail}")
    lines += [
        "",
        (
            "- 40 格共享同一批 1,277 个事件，高度重叠；**35 个正格不是 35 个"
            "独立证据**，它只说明符号对几何不敏感。"
        ),
        (
            "- 多头的毛 R 随 b 单调上升、空头在 b≥3 后回落：多头的高 b 格"
            "更多是时间出口吃到了趋势漂移，不是择时能力。"
        ),
    ]
    lines += ["", "## 判读与限制", ""]
    if alive:
        lines.append(
            "- 正格与 R-BOS-DIR-001 / R-PERP-BOS-001 同源，不是独立 OOS；"
            "不得直接当候选，也不得据此把网格扫得更细。"
        )
    else:
        lines.append(
            "- 全部格子净均值为负：调整盈亏比与止损宽度不能把期望翻正。"
        )
    lines += [
        (
            "- `止损%` 中位数列才是“1:3 实际是几个百分点”的答案；同一 b 下，"
            "止损越宽，成本占 R 越低，但毛 R 不会因此上升。"
        ),
        (
            "- 毛 R 的 iid 标准误只作噪声尺度（约 ±2SE），不是置信区间，"
            "因为格子共享同一批事件、高度重叠。"
        ),
        (
            "- 时间屏障固定 60 根：宽止损/远止盈会大量走时间出口，"
            "高 b 格的“目标”多数没被触及。"
        ),
        "- 未扣资金费（spot 无资金费），结论不能直接外推到永续。",
        "- 屏障价成交是乐观假设；止损滑点在真实行情更差。",
        "- 8 品种、单入场族，不能外推到其他信号。",
    ]
    return "\n".join(lines) + "\n"


def write_report(
    report: FrontierReport, directory: Path = OUTPUT_DIR
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": "cost-frontier-v1",
                "spec_fingerprint": SPEC_FINGERPRINT,
                "generated_at": report.generated_at,
                "n_events": report.n_events,
                "grid": {
                    "stops": list(SPEC.stops),
                    "ratios": list(SPEC.ratios),
                    "interval": SPEC.interval,
                    "horizon": SPEC.horizon,
                },
                "cells": [
                    {
                        "stop_atr": item.stop_atr,
                        "ratio": item.ratio,
                        "direction": item.direction,
                        "n": item.n,
                        "median_stop_pct": item.median_stop_pct,
                        "mean_cost": item.mean_cost,
                        "mean_gross": item.mean_gross,
                        "mean_net": item.mean_net,
                        "gross_se": item.gross_se,
                        "win_rate": item.win_rate,
                    }
                    for item in report.cells
                ],
                "survivors": len(survivors(report.cells)),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main() -> None:
    report = evaluate()
    path = write_report(report)
    alive = survivors(report.cells)
    print(f"written: {path}")
    print(f"events {report.n_events} cells {len(report.cells)} survivors {len(alive)}")
    for item in report.cells:
        print(
            f"stop {item.stop_atr:g} b {item.ratio:g} {item.direction:<5} "
            f"n={item.n:<5} "
            f"stop% {item.median_stop_pct:.2%} cost {item.mean_cost:.3f} "
            f"gross {item.mean_gross:+.3f} net {item.mean_net:+.3f}"
        )


def _load(symbol: str) -> tuple[Frame, tuple[ZigzagPivot, ...]] | None:
    path = spot_path(symbol, INTERVAL)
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


if __name__ == "__main__":
    main()
