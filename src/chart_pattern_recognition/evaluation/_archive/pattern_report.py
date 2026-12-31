"""打印 L4c 形态出场报告：固定 ATR vs 结构分层。

用法：
    uv run python -m chart_pattern_recognition.evaluation.pattern_report

读取 `.data/*.parquet` 缓存，不触网。只评估双顶/双底。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ...core.atr import atr_series
from ...core.patterns import detect_patterns
from ...core.zigzag import zigzag_indicator
from ..corpus import spot_files
from ..pattern_exits import (
    ExitSummary,
    PatternExitSample,
    aggregate,
    evaluate_pattern_exits,
    split_by_time,
)

_DATA_DIR = Path(".data")


def main() -> None:
    files = spot_files()
    if not files:
        print(f"没有找到缓存行情：{_DATA_DIR}/klines/spot/*.parquet")
        return

    samples: list[PatternExitSample] = []
    for path in files:
        symbol, interval = _parse_name(path)
        frame = pd.read_parquet(path)
        result = zigzag_indicator(frame)
        enriched = result.df
        atr = atr_series(
            enriched["high"],
            enriched["low"],
            enriched["close"],
            period=8,
        )
        patterns = detect_patterns(
            result.pivots,
            atr,
            enriched["close"],
            settled_index=len(enriched) - 2,
        )
        samples.extend(
            evaluate_pattern_exits(
                enriched,
                result.pivots,
                patterns,
                atr,
                enriched["alpha_value"],
                enriched["trend"],
                enriched["is_breakout"],
                symbol=symbol,
                interval=interval,
            )
        )

    summaries = aggregate(samples)
    print(f"数据文件 {len(files)} 个，样本 {len(samples)} 条")
    print(
        f"{'kind':<12} {'mode':<16} {'n':>5} {'win':>6} {'meanR':>8} "
        f"{'medR':>8} {'TP1':>6} {'TP2':>6} {'MFEcap':>7}  CI95"
    )
    for summary in summaries:
        _print_row(summary)
    train, holdout = split_by_time(samples)
    print()
    _print_mode_totals("全样本", samples)
    _print_mode_totals("train 70%", train)
    _print_mode_totals("holdout 30%", holdout)


def _print_row(summary: ExitSummary) -> None:
    dist = summary.distribution
    note = "" if summary.sufficient else "  样本不足"
    reasons = " ".join(
        f"{reason}:{count}"
        for reason, count in sorted(summary.reasons.items())
    )
    print(
        f"{summary.kind.value:<12} {summary.mode.value:<16} "
        f"{dist.n:>5} {dist.win_rate:>6.1%} {dist.mean:>+8.3f} "
        f"{dist.median:>+8.3f} {summary.tp1_rate:>6.1%} "
        f"{summary.tp2_rate:>6.1%} {summary.mfe_capture:>7.2f}  "
        f"[{dist.ci_low:+.3f}, {dist.ci_high:+.3f}]{note}  {reasons}"
    )


def _print_mode_totals(
    label: str,
    samples: list[PatternExitSample],
) -> None:
    groups: dict[str, list[float]] = {}
    for sample in samples:
        groups.setdefault(sample.mode.value, []).append(sample.r_net)
    print(f"{label}：")
    if not groups:
        print("  无样本")
        return
    for mode, values in sorted(groups.items()):
        arr = np.asarray(values, dtype=np.float64)
        print(
            f"  {mode:<16} n={arr.size:>5} "
            f"mean={arr.mean():+.3f} median={np.median(arr):+.3f} "
            f"win={np.count_nonzero(arr > 0) / arr.size:.1%}"
        )


def _parse_name(path: Path) -> tuple[str, str]:
    symbol, interval = path.stem.rsplit("_", 1)
    return symbol, interval


if __name__ == "__main__":
    main()
