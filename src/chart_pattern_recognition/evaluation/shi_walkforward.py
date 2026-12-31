"""SHI v2 walk-forward：按时间滚动建表，检验 skill 与单调性是否稳定。

口径见 `.memory/33-indicator-structure-health.md` 第七节 G4：

- 事件按 `confirm_index` 排序后切成 `folds` 段；第 i 折用前 i 段训练、第 i+1 段测试（expanding）。
- 每折复用 `calibrate` 的 G2 判定；单折 `passed` 只表示 skill > 0、斜率 0.8–1.2、评估 ≥ 100。
- 单调性：同方向同幅度层内，相邻 ratio 桶的破位率应递减（survival 递增）；
  只检查分母 ≥ `min_trials` 的相邻对，相等不算违例。
- G4 放行 = 通过折数 ≥ ⌈总折数/2⌉ 且 违例率 ≤ 1/3 且 各折平均 skill > 0。
- 这是稳定性检查，不是策略回测；不产生仓位。

输出：`.data/trade-review/SHI_{symbol}_{interval}_wf.json/.md`。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path

from numpy.typing import ArrayLike

from ..analysis.fib_retrace_stats import FibRetraceEvent
from ..analysis.structure_transition import (
    DEFAULT_TRANSITION_SPEC,
    TransitionSpec,
    TransitionTable,
    build_transition_table,
)
from ..core.instruments import Market
from .fib_retrace_report import load_bars, scan_symbol
from .shi_transition_report import calibrate

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_MIN_EVENTS_PER_FOLD = 20
_MAX_VIOLATION_RATIO = 1.0 / 3.0


@dataclass(frozen=True, slots=True)
class WalkFold:
    """一折的校准与单调性结果。"""

    index: int
    train_events: int
    test_events: int
    evaluated: int
    skill: float | None
    reliability_slope: float | None
    monotonic_violations: int
    monotonic_pairs: int
    passed: bool


@dataclass(frozen=True, slots=True)
class WalkForwardReport:
    """全部折与 G4 放行判断。"""

    folds: tuple[WalkFold, ...]
    total_folds: int
    passed_folds: int
    mean_skill: float | None
    monotonic_violations: int
    monotonic_pairs: int
    violation_ratio: float
    g4_passed: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _cell_of(
    table: TransitionTable,
    direction: int,
    amplitude_bin: str,
    ratio_bin: str,
):
    for cell in table.cells:
        if (
            cell.direction == direction
            and cell.amplitude_bin == amplitude_bin
            and cell.ratio_bin == ratio_bin
            and cell.horizon == 1
        ):
            return cell
    return None


def monotonic_violations(
    table: TransitionTable,
    *,
    min_trials: int = 0,
) -> tuple[int, int]:
    """同层相邻 ratio 桶的破位率应递减；返回 `(违例对数, 可检查对数)`。"""
    violations = 0
    pairs = 0
    for direction in (-1, 1):
        for amplitude_bin in table.amplitude_labels:
            rates: list[float] = []
            for ratio_bin in table.ratio_labels:
                cell = _cell_of(table, direction, amplitude_bin, ratio_bin)
                if cell is None or cell.trials < max(min_trials, 1):
                    continue
                rate = cell.rate
                if rate is None:
                    continue
                rates.append(rate)
            for lower, upper in pairwise(rates):
                pairs += 1
                if upper > lower + 1e-12:
                    violations += 1
    return violations, pairs


def _boundaries(total: int, folds: int) -> list[int]:
    edges = [0]
    for index in range(1, folds + 1):
        candidate = max(edges[-1] + 1, round(index * total / folds))
        edges.append(min(candidate, total))
    return edges


def walk_forward(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    spec: TransitionSpec = DEFAULT_TRANSITION_SPEC,
    folds: int = 5,
    horizon: int = 1,
    min_events_per_fold: int = _MIN_EVENTS_PER_FOLD,
) -> WalkForwardReport:
    """expanding window walk-forward；单折判定与 G2 完全一致。"""
    if folds < 2:
        raise ValueError("folds 至少为 2")
    ordered = sorted(events, key=lambda event: event.confirm_index)
    if len(ordered) < folds * min_events_per_fold:
        raise ValueError(
            f"事件数 {len(ordered)} 不足以切成 {folds} 折"
            f"（每折至少 {min_events_per_fold}）"
        )
    edges = _boundaries(len(ordered), folds)
    results: list[WalkFold] = []
    for index in range(1, folds):
        train = ordered[: edges[index]]
        test = ordered[edges[index] : edges[index + 1]]
        if not train or not test:
            continue
        calibration = calibrate(train, test, atr, spec=spec, horizon=horizon)
        table = build_transition_table(train, atr, spec=spec)
        violations, pairs = monotonic_violations(
            table, min_trials=spec.min_trials
        )
        results.append(
            WalkFold(
                index=index,
                train_events=len(train),
                test_events=len(test),
                evaluated=calibration.evaluated,
                skill=calibration.skill,
                reliability_slope=calibration.reliability_slope,
                monotonic_violations=violations,
                monotonic_pairs=pairs,
                passed=calibration.g2_passed,
            )
        )
    if not results:
        raise ValueError("没有可评估的折")

    skills = [fold.skill for fold in results if fold.skill is not None]
    mean_skill = sum(skills) / len(skills) if skills else None
    total_violations = sum(fold.monotonic_violations for fold in results)
    total_pairs = sum(fold.monotonic_pairs for fold in results)
    violation_ratio = (
        total_violations / total_pairs if total_pairs else 0.0
    )
    passed_folds = sum(1 for fold in results if fold.passed)
    required = math.ceil(len(results) * 3 / 4)
    g4_passed = (
        passed_folds >= required
        and violation_ratio <= _MAX_VIOLATION_RATIO
        and mean_skill is not None
        and mean_skill > 0
    )
    return WalkForwardReport(
        folds=tuple(results),
        total_folds=len(results),
        passed_folds=passed_folds,
        mean_skill=mean_skill,
        monotonic_violations=total_violations,
        monotonic_pairs=total_pairs,
        violation_ratio=violation_ratio,
        g4_passed=g4_passed,
    )


def _num(value: float | None, digits: int = 3) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def render_markdown(
    symbol: str,
    interval: str,
    report: WalkForwardReport,
) -> str:
    lines: list[str] = [
        f"# SHI walk-forward · {symbol} {interval}",
        "",
        (
            "- 切分：事件按 `confirm_index` 排序，expanding window，"
            "逐折用历史建表、下一段评估。"
        ),
        f"- 放行：通过折数 ≥ ⌈{report.total_folds} × 3/4⌉，违例率 ≤ 33.3%，平均 skill > 0。",
        "",
        "| 折 | 训练 | 测试 | 评估 | Brier skill | 斜率 | 违例/可检查 | 通过 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for fold in report.folds:
        lines.append(
            f"| {fold.index} | {fold.train_events} | {fold.test_events} "
            f"| {fold.evaluated} | {_num(fold.skill)} | {_num(fold.reliability_slope)} "
            f"| {fold.monotonic_violations}/{fold.monotonic_pairs} "
            f"| {'是' if fold.passed else '否'} |"
        )
    lines.extend(
        [
            "",
            f"- 通过折数：{report.passed_folds}/{report.total_folds}",
            f"- 平均 skill：{_num(report.mean_skill)}",
            (
                f"- 单调性违例：{report.monotonic_violations}/{report.monotonic_pairs} "
                f"（{report.violation_ratio * 100:.1f}%）"
            ),
            f"- G4 放行：{'通过' if report.g4_passed else '未通过'}",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SHI walk-forward 稳定性检验")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="15m")
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument("--symbols", default="ETHUSDT", help="逗号分隔的品种")
    parser.add_argument("--folds", type=int, default=5)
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
        scan = scan_symbol(symbol, bars)
        report = walk_forward(scan.events, scan.atr, folds=int(args.folds))
        stem = f"SHI_{symbol}_{args.interval}_wf"
        json_path = output_dir / f"{stem}.json"
        md_path = output_dir / f"{stem}.md"
        json_path.write_text(
            json.dumps(
                {
                    "symbol": symbol,
                    "interval": args.interval,
                    "market": market.value,
                    "folds": int(args.folds),
                    "report": report.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        md_path.write_text(render_markdown(symbol, args.interval, report), encoding="utf-8")
        print(
            f"{symbol} {args.interval}: folds={report.total_folds}, "
            f"passed={report.passed_folds}, mean_skill={_num(report.mean_skill)}, "
            f"viol={report.violation_ratio * 100:.1f}%, "
            f"g4={'pass' if report.g4_passed else 'fail'}"
        )
        print(f"写出 {json_path} 与 {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
