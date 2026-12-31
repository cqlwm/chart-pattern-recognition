"""SHI v2 报告：转移表 + holdout 校准（G2）落盘。

口径见 `.memory/33-indicator-structure-health.md` 第六、七节：

- 建表用全样本；校准时前 `train_fraction` 建表、后段评估，避免 in-sample 乐观。
- Brier skill 相对训练集基准率；可靠性斜率按预测概率五档加权最小二乘。
- G2 放行 = skill > 0 且斜率落在 0.8–1.2；未过不得在图表上显示 survival。
- 只做单标的单周期，不跨品种共用表。

输出：`.data/trade-review/SHI_{symbol}_{interval}.json/.md`。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from ..analysis.fib_retrace_stats import FibRetraceEvent
from ..analysis.structure_transition import (
    DEFAULT_TRANSITION_SPEC,
    TransitionSpec,
    TransitionTable,
    build_transition_table,
    table_to_dict,
)
from ..core.instruments import Market
from .fib_retrace_report import Coverage, load_bars, scan_symbol

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_RELIABILITY_EDGES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
#: G2 放行的最小评估样本；低于它 skill 的抽样误差大于信号本身。
_MIN_EVALUATED = 100


@dataclass(frozen=True, slots=True)
class ReliabilityBin:
    """一档预测概率与实际破位率的对照。"""

    lower: float
    upper: float
    predictions: int
    mean_predicted: float
    observed_rate: float


@dataclass(frozen=True, slots=True)
class CalibrationReport:
    """holdout 校准结果；`skill` / `slope` 为 None 表示样本不足。"""

    train_events: int
    test_events: int
    evaluated: int
    skipped: int
    train_base_rate: float | None
    brier: float | None
    base_brier: float | None
    skill: float | None
    reliability_slope: float | None
    bins: tuple[ReliabilityBin, ...]
    g2_passed: bool


@dataclass(frozen=True, slots=True)
class ShiReport:
    """一个标的 × 周期的 v2 产物。"""

    symbol: str
    interval: str
    market: str
    coverage: Coverage
    table: TransitionTable
    calibration: CalibrationReport

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "interval": self.interval,
            "market": self.market,
            "coverage": asdict(self.coverage),
            "table": table_to_dict(self.table),
            "calibration": asdict(self.calibration),
        }


def _amplitude_of(event: FibRetraceEvent, atr: np.ndarray) -> float | None:
    position = event.confirm_index
    if not 0 <= position < atr.shape[0]:
        return None
    scale = float(atr[position])
    if not np.isfinite(scale) or scale <= 0:
        return None
    return abs(event.base_start_price - event.base_end_price) / scale


def _stroke_at(event: FibRetraceEvent, horizon: int) -> tuple[bool, bool] | None:
    for stroke in event.strokes:
        if stroke.horizon == horizon:
            if not stroke.observed:
                return None
            return (True, bool(stroke.pierced))
    return None


def _train_base_rate(
    events: Sequence[FibRetraceEvent],
    horizon: int,
) -> float | None:
    successes = 0
    total = 0
    for event in events:
        for stroke in event.strokes:
            if stroke.horizon == horizon and stroke.observed:
                total += 1
                if stroke.pierced:
                    successes += 1
    return None if total == 0 else successes / total


def _predict(
    table: TransitionTable,
    event: FibRetraceEvent,
    amplitude: float,
    horizon: int,
) -> float | None:
    cell = table.cell(
        direction=event.direction,
        amplitude_atr=amplitude,
        ratio=event.ratio,
        horizon=horizon,
    )
    if cell is None or cell.trials < table.spec.min_trials:
        return None
    return cell.rate


def _reliability_bins(
    predictions: Sequence[float],
    outcomes: Sequence[float],
) -> tuple[ReliabilityBin, ...]:
    bins: list[ReliabilityBin] = []
    for lower, upper in pairwise(_RELIABILITY_EDGES):
        last = upper == _RELIABILITY_EDGES[-1]
        members = [
            (p, y)
            for p, y in zip(predictions, outcomes)
            if (lower <= p < upper) or (last and p == upper)
        ]
        if not members:
            continue
        mean_p = sum(p for p, _ in members) / len(members)
        rate = sum(y for _, y in members) / len(members)
        bins.append(
            ReliabilityBin(
                lower=lower,
                upper=upper,
                predictions=len(members),
                mean_predicted=mean_p,
                observed_rate=rate,
            )
        )
    return tuple(bins)


def _weighted_slope(bins: Sequence[ReliabilityBin]) -> float | None:
    if len(bins) < 2:
        return None
    total = sum(bin.predictions for bin in bins)
    if total <= 0:
        return None
    mean_x = sum(bin.mean_predicted * bin.predictions for bin in bins) / total
    mean_y = sum(bin.observed_rate * bin.predictions for bin in bins) / total
    cov = sum(
        bin.predictions
        * (bin.mean_predicted - mean_x)
        * (bin.observed_rate - mean_y)
        for bin in bins
    )
    var = sum(
        bin.predictions * (bin.mean_predicted - mean_x) ** 2 for bin in bins
    )
    return cov / var if var > 0 else None


def calibrate(
    train: Sequence[FibRetraceEvent],
    test: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    spec: TransitionSpec = DEFAULT_TRANSITION_SPEC,
    horizon: int = 1,
) -> CalibrationReport:
    """给定训练/测试切片做校准；holdout 与 walk-forward 共用。"""
    if not train:
        raise ValueError("训练集为空")
    atr_arr = np.asarray(atr, dtype=np.float64).reshape(-1)
    table = build_transition_table(train, atr_arr, spec=spec)
    base_rate = _train_base_rate(train, horizon)

    predictions: list[float] = []
    outcomes: list[float] = []
    skipped = 0
    for event in test:
        outcome = _stroke_at(event, horizon)
        amplitude = _amplitude_of(event, atr_arr)
        if outcome is None or amplitude is None:
            skipped += 1
            continue
        prediction = _predict(table, event, amplitude, horizon)
        if prediction is None:
            skipped += 1
            continue
        predictions.append(prediction)
        outcomes.append(1.0 if outcome[1] else 0.0)

    bins = _reliability_bins(predictions, outcomes)
    slope = _weighted_slope(bins)
    brier: float | None = None
    base_brier: float | None = None
    skill: float | None = None
    if predictions and base_rate is not None:
        brier = sum((p - y) ** 2 for p, y in zip(predictions, outcomes)) / len(
            predictions
        )
        base_brier = sum((base_rate - y) ** 2 for y in outcomes) / len(outcomes)
        skill = 1.0 - brier / base_brier if base_brier > 0 else None
    g2_passed = (
        skill is not None
        and skill > 0
        and slope is not None
        and 0.8 <= slope <= 1.2
        and len(predictions) >= _MIN_EVALUATED
    )
    return CalibrationReport(
        train_events=len(train),
        test_events=len(test),
        evaluated=len(predictions),
        skipped=skipped,
        train_base_rate=base_rate,
        brier=brier,
        base_brier=base_brier,
        skill=skill,
        reliability_slope=slope,
        bins=bins,
        g2_passed=g2_passed,
    )


def evaluate_calibration(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    spec: TransitionSpec = DEFAULT_TRANSITION_SPEC,
    train_fraction: float = 0.7,
    horizon: int = 1,
) -> CalibrationReport:
    """前段建表、后段评估；`g2_passed` 是放行判断，不是统计显著性。"""
    ordered = sorted(events, key=lambda event: event.confirm_index)
    if len(ordered) < 20:
        raise ValueError("事件数不足 20，无法做 holdout 校准")
    split = max(1, min(len(ordered) - 1, int(len(ordered) * train_fraction)))
    return calibrate(ordered[:split], ordered[split:], atr, spec=spec, horizon=horizon)


def build_report(
    symbol: str,
    interval: str,
    market: Market,
    bars: pd.DataFrame,
    *,
    spec: TransitionSpec = DEFAULT_TRANSITION_SPEC,
) -> ShiReport:
    """建表 + 校准，返回强类型报告。"""
    scan = scan_symbol(symbol, bars)
    table = build_transition_table(scan.events, scan.atr, spec=spec)
    calibration = evaluate_calibration(scan.events, scan.atr, spec=spec)
    return ShiReport(
        symbol=symbol,
        interval=interval,
        market=market.value,
        coverage=scan.coverage,
        table=table,
        calibration=calibration,
    )


def _edge_labels(edges: tuple[float, ...], suffix: str) -> list[str]:
    labels = [f"<{edges[0]:g}{suffix}"]
    for lower, upper in pairwise(edges):
        labels.append(f"{lower:g}~{upper:g}{suffix}")
    labels.append(f">={edges[-1]:g}{suffix}")
    return labels


def _format_rate(rate: float | None, trials: int, min_trials: int) -> str:
    if rate is None or trials == 0:
        return "—"
    text = f"{rate * 100:.1f}% ({trials})"
    return text if trials >= min_trials else f"~{text}"


def render_markdown(report: ShiReport) -> str:
    """可读摘要：方向分开，只列第 1 根；G2 数字单列一节。"""
    spec = report.table.spec
    coverage = report.coverage
    calibration = report.calibration
    amplitude_bins = _edge_labels(spec.amplitude_edges, " ATR")
    ratio_bins = _edge_labels(spec.ratio_edges, "")
    lines: list[str] = [
        f"# SHI 转移表 · {report.symbol} {report.interval}",
        "",
        (
            f"- 覆盖：{coverage.bars} 根，{coverage.events} 个事件，"
            f"{coverage.confirmed_pivots} 个已确认折点"
        ),
        (
            f"- 冻结参数：`{spec.version}`，层边界 {list(spec.amplitude_edges)}，"
            f"比例边界 {list(spec.ratio_edges)}，最小分母 {spec.min_trials}"
        ),
        (
            "- 口径：分子 = 该格中第 k 根同向笔逐根刺破 `base_end`；"
            "分母 = 该格中第 k 根已观测。"
        ),
        "- `~` 前缀 = 分母低于门槛，只作展示，不参与 survival 查询。",
        "",
    ]
    for direction, title in ((-1, "下跌笔后的反弹"), (1, "上涨笔后的回调")):
        lines.append(f"## {title} · 第 1 根同向笔破位率")
        lines.append("")
        lines.append("| 笔幅度层 | " + " | ".join(ratio_bins) + " |")
        lines.append("| --- | " + " | ".join("---" for _ in ratio_bins) + " |")
        for amplitude_bin in amplitude_bins:
            row: list[str] = [f"| {amplitude_bin} "]
            for ratio_bin in ratio_bins:
                cell = next(
                    (
                        item
                        for item in report.table.cells
                        if item.direction == direction
                        and item.amplitude_bin == amplitude_bin
                        and item.ratio_bin == ratio_bin
                        and item.horizon == 1
                    ),
                    None,
                )
                row.append(
                    "| — "
                    if cell is None
                    else f"| {_format_rate(cell.rate, cell.trials, spec.min_trials)} "
                )
            lines.append("".join(row) + "|")
        lines.append("")

    lines.extend(
        [
            "## G2 校准（前 70% 建表、后 30% 评估）",
            "",
            (
                f"- 训练事件 {calibration.train_events}、测试 {calibration.test_events}、"
                f"出预测 {calibration.evaluated}、跳过 {calibration.skipped}"
            ),
            f"- 训练集基准破位率：{_pct(calibration.train_base_rate)}",
            f"- Brier：{_num(calibration.brier)}（基准 {_num(calibration.base_brier)}）",
            f"- Brier skill：{_num(calibration.skill)}",
            f"- 可靠性斜率：{_num(calibration.reliability_slope)}",
            (
                f"- G2 放行：{'通过' if calibration.g2_passed else '未通过'}"
                f"（要求 skill > 0、斜率 0.8–1.2、评估样本 ≥ {_MIN_EVALUATED}）"
            ),
            "",
            "### 可靠性分箱",
            "",
            "| 预测区间 | 样本 | 平均预测 | 实际破位率 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for item in calibration.bins:
        lines.append(
            f"| {item.lower:.1f}–{item.upper:.1f} | {item.predictions} "
            f"| {item.mean_predicted * 100:.1f}% | {item.observed_rate * 100:.1f}% |"
        )
    lines.append("")
    return "\n".join(lines)


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SHI v2 转移表与 G2 校准")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="15m")
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--symbols", default="ETHUSDT", help="逗号分隔的品种")
    args = parser.parse_args(argv)

    market = Market(args.market)
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    symbols = [item.strip() for item in str(args.symbols).split(",") if item.strip()]
    for symbol in symbols:
        bars = load_bars(args.data_dir, symbol, args.interval, market)
        if bars is None:
            print(f"缺少行情缓存：{symbol} {args.interval} {market.value}")
            continue
        report = build_report(symbol, args.interval, market, bars)
        stem = f"SHI_{symbol}_{args.interval}"
        json_path = output_dir / f"{stem}.json"
        md_path = output_dir / f"{stem}.md"
        json_path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        md_path.write_text(render_markdown(report), encoding="utf-8")
        calibration = report.calibration
        print(
            f"{symbol} {args.interval}: bars={report.coverage.bars}, "
            f"events={report.coverage.events}, skill={_num(calibration.skill)}, "
            f"slope={_num(calibration.reliability_slope)}, "
            f"g2={'pass' if calibration.g2_passed else 'fail'}"
        )
        print(f"写出 {json_path} 与 {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
