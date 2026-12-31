"""打印 L4c 入场 × 出场矩阵。

用法：
    uv run python -m chart_pattern_recognition.evaluation.entry_exit_report

读取 `.data/*.parquet` 缓存，不触网；当前评估双顶/双底。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from ..core.atr import atr_series, ema_series
from ..core.entries import EntryMode
from ..core.patterns import detect_patterns
from ..core.zigzag import zigzag_indicator
from .corpus import spot_files
from .entry_exit_matrix import (
    MatrixResult,
    MatrixSummary,
    aggregate_matrix,
    evaluate_entry_exit_matrix,
    fill_rates,
    split_matrix_by_time,
)
from .pattern_exits import ExitVariant

_DATA_DIR = Path(".data")
_EVIDENCE_INTERVALS = frozenset({"1h", "4h"})


def evidence_files(directory: Path) -> list[Path]:
    """只取 1h / 4h 缓存；15m 的 1R 太小，往返成本会扭曲矩阵。"""
    files: list[Path] = []
    for path in spot_files(data_dir=directory):
        interval = path.stem.rsplit("_", 1)[-1]
        if interval in _EVIDENCE_INTERVALS:
            files.append(path)
    return files


def main() -> None:
    files = evidence_files(_DATA_DIR)
    if not files:
        print(f"没有找到缓存行情：{_DATA_DIR}/*.parquet")
        return

    full = load_matrix(files)
    if full is None:
        return

    print(f"数据文件 {len(files)} 个，机会 {len(full.opportunities)} 条，样本 {len(full.samples)} 条")
    _print_fill_rates("全样本", full)
    _print_matrix("全样本", aggregate_matrix(full))
    _print_details(aggregate_matrix(full))

    train, holdout = split_matrix_by_time(full)
    print()
    _print_fill_rates("train 70%", train)
    _print_matrix("train 70%", aggregate_matrix(train))
    print()
    _print_fill_rates("holdout 30%", holdout)
    _print_matrix("holdout 30%", aggregate_matrix(holdout))


def load_matrix(files: Sequence[Path]) -> MatrixResult | None:
    """读取缓存行情并拼成一个矩阵结果；没有样本时返回 None。"""
    full: MatrixResult | None = None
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
        ema = ema_series(enriched["close"], period=200)
        patterns = detect_patterns(
            result.pivots,
            atr,
            enriched["close"],
            settled_index=len(enriched) - 2,
        )
        matrix = evaluate_entry_exit_matrix(
            enriched,
            result.pivots,
            patterns,
            atr,
            enriched["alpha_value"],
            enriched["trend"],
            enriched["is_breakout"],
            symbol=symbol,
            interval=interval,
            ema=ema,
        )
        if full is None:
            full = matrix
        else:
            full = MatrixResult(
                samples=[*full.samples, *matrix.samples],
                opportunities=[*full.opportunities, *matrix.opportunities],
            )
    return full


def _print_fill_rates(label: str, result: MatrixResult) -> None:
    print(f"\n{label} fill rate：")
    for mode, (triggered, total) in fill_rates(result).items():
        print(
            f"  {mode.value:<20} {triggered:>4}/{total:<4} "
            f"{triggered / total:.1%}"
        )


def _print_matrix(label: str, summaries: list[MatrixSummary]) -> None:
    lookup = {
        (summary.entry_mode, summary.exit_mode): summary
        for summary in summaries
    }
    print(f"\n{label} mean R (n)：")
    print(f"{'entry \\ exit':<22}", end="")
    for exit_mode in ExitVariant:
        print(f"{exit_mode.value:>20}", end="")
    print()
    for entry_mode in EntryMode:
        print(f"{entry_mode.value:<22}", end="")
        for exit_mode in ExitVariant:
            summary = lookup.get((entry_mode, exit_mode))
            cell = "—" if summary is None else f"{summary.distribution.mean:+.2f} ({summary.n})"
            print(f"{cell:>20}", end="")
        print()


def _print_details(summaries: list[MatrixSummary]) -> None:
    print(
        f"\n{'entry':<20} {'exit':<16} {'n':>4} {'fill':>6} {'meanR':>8} "
        f"{'medR':>8} {'win':>6} {'TP1':>6} {'TP2':>6} {'MFEcap':>7}"
    )
    for summary in summaries:
        dist = summary.distribution
        note = "" if summary.sufficient else "*"
        print(
            f"{summary.entry_mode.value:<20} {summary.exit_mode.value:<16} "
            f"{summary.n:>4} {summary.fill_rate:>6.1%} "
            f"{dist.mean:>+8.3f} {dist.median:>+8.3f} "
            f"{dist.win_rate:>6.1%} {summary.tp1_rate:>6.1%} "
            f"{summary.tp2_rate:>6.1%} {summary.mfe_capture:>7.2f}{note}"
        )
    print("* n < 30，样本不足")


def _parse_name(path: Path) -> tuple[str, str]:
    symbol, interval = path.stem.rsplit("_", 1)
    return symbol, interval


if __name__ == "__main__":
    main()
