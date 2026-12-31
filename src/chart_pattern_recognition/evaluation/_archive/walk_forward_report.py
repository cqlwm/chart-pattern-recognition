"""打印 L4c regime 分层 walk-forward 报告。

用法：
    uv run python -m chart_pattern_recognition.evaluation.walk_forward_report

读取 `.data/*.parquet` 缓存，不触网；训练窗内按 regime 选入场×出场，测试窗只评估。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from ...research.stats import Distribution, summarize
from ..corpus import spot_files
from ..entry_exit_matrix import EntryExitSample
from ..entry_exit_report import load_matrix
from ..walk_forward import (
    DEFAULT_WALK_FORWARD_CONFIG,
    WalkForwardResult,
    strategy_counts,
    walk_forward,
)

_DATA_DIR = Path(".data")


def main() -> None:
    files = spot_files()
    if not files:
        print(f"没有找到缓存行情：{_DATA_DIR}/klines/spot/*.parquet")
        return

    full = load_matrix(files)
    if full is None:
        return

    config = DEFAULT_WALK_FORWARD_CONFIG
    result = walk_forward(full.samples, config)
    print(
        f"数据文件 {len(files)} 个，样本 {len(full.samples)} 条；"
        f"train={config.train_days}d test={config.test_days}d "
        f"step={config.step_days}d expanding={config.expanding} "
        f"min_train_n={config.min_train_samples}"
    )
    print(f"选择 {len(result.selections)} 次，测试样本 {len(result.selected_samples)} 条")

    if not result.selections:
        print("没有满足训练门槛的 regime/组合。")
        return

    _print_selections(result)
    _print_by_regime(result)
    _print_overall(result)
    _print_strategies(result)


def _print_selections(result: WalkForwardResult) -> None:
    print(
        f"\n{'win':>3} {'test_start':<17} {'regime':<20} {'entry × exit':<38} "
        f"{'train n/mean':>17} {'test n/mean':>17}"
    )
    for selection in result.selections:
        print(
            f"{selection.window:>3} {_fmt(selection.test_start):<17} "
            f"{selection.regime:<20} "
            f"{selection.entry_mode.value + ' × ' + selection.exit_mode.value:<38} "
            f"{selection.train_n:>7}/{selection.train_mean:+.3f} "
            f"{selection.test_n:>7}/{selection.test_mean:+.3f}"
        )


def _print_by_regime(result: WalkForwardResult) -> None:
    selected = _by_regime(result.selected_samples)
    baseline = _by_regime(result.baseline_samples)
    print(
        f"\n{'regime':<20} {'selected n':>10} {'mean':>8} {'med':>8} "
        f"{'win':>6} {'baseline n':>10} {'mean':>8} {'med':>8} {'win':>6}"
    )
    for regime in sorted(set(selected) | set(baseline)):
        sel = selected.get(regime, [])
        base = baseline.get(regime, [])
        sel_stat = summarize([sample.r_net for sample in sel]) if sel else None
        base_stat = summarize([sample.r_net for sample in base]) if base else None
        sel_note = "" if sel_stat is None or sel_stat.n >= 30 else "*"
        base_note = "" if base_stat is None or base_stat.n >= 30 else "*"
        print(
            f"{regime:<20} "
            f"{_n(sel_stat):>10} {_mean(sel_stat):>8} {_median(sel_stat):>8} "
            f"{_win(sel_stat):>6} "
            f"{_n(base_stat):>10} {_mean(base_stat):>8} {_median(base_stat):>8} "
            f"{_win(base_stat):>6}{sel_note}{base_note}"
        )
    print("* n < 30，样本不足")


def _print_overall(result: WalkForwardResult) -> None:
    selected = summarize([sample.r_net for sample in result.selected_samples])
    baseline = summarize([sample.r_net for sample in result.baseline_samples])
    print(
        f"\n全测试窗：selected n={selected.n} mean={selected.mean:+.3f} "
        f"median={selected.median:+.3f} win={selected.win_rate:.1%} "
        f"CI=[{selected.ci_low:+.3f}, {selected.ci_high:+.3f}]"
    )
    print(
        f"           baseline n={baseline.n} mean={baseline.mean:+.3f} "
        f"median={baseline.median:+.3f} win={baseline.win_rate:.1%} "
        f"CI=[{baseline.ci_low:+.3f}, {baseline.ci_high:+.3f}]"
    )


def _print_strategies(result: WalkForwardResult) -> None:
    counts = strategy_counts(result.selected_samples)
    print("\n被选中的 entry × exit：")
    for (entry_mode, exit_mode), count in counts.most_common():
        print(
            f"  {entry_mode.value:<20} × {exit_mode.value:<16} "
            f"{count:>4} 条"
        )


def _by_regime(
    samples: list[EntryExitSample],
) -> dict[str, list[EntryExitSample]]:
    groups: dict[str, list[EntryExitSample]] = {}
    for sample in samples:
        groups.setdefault(sample.regime, []).append(sample)
    return groups


def _fmt(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime(
        "%Y-%m-%d %H:%M"
    )


def _n(stat: Distribution | None) -> str:
    return f"{stat.n}" if stat is not None else "—"


def _mean(stat: Distribution | None) -> str:
    return f"{stat.mean:+.3f}" if stat is not None else "—"


def _median(stat: Distribution | None) -> str:
    return f"{stat.median:+.3f}" if stat is not None else "—"


def _win(stat: Distribution | None) -> str:
    return f"{stat.win_rate:.1%}" if stat is not None else "—"


if __name__ == "__main__":
    main()
