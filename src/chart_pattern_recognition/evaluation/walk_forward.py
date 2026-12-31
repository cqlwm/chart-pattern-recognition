"""L4c regime 分层 walk-forward。

在每个滚动/扩展训练窗内，按 regime 选择训练均值最高的入场×出场组合，
再在紧随其后的测试窗评估；测试窗不参与选择。

口径见 `.memory/04-evaluation.md`。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

import numpy as np

from ..core.entries import EntryMode
from .entry_exit_matrix import EntryExitSample
from .pattern_exits import ExitVariant

_DAY_SECONDS = 86_400
_BASELINE = (EntryMode.BREAKOUT, ExitVariant.STRUCTURE)


@dataclass(frozen=True, slots=True)
class WalkForwardConfig:
    """walk-forward 窗口与选择门槛。"""

    train_days: int = 365
    test_days: int = 180
    step_days: int = 180
    expanding: bool = True
    min_train_samples: int = 10
    min_train_mean: float = 0.0

    def __post_init__(self) -> None:
        if self.train_days <= 0 or self.test_days <= 0 or self.step_days <= 0:
            raise ValueError("train/test/step_days 必须为正")
        if self.step_days < self.test_days:
            raise ValueError("step_days 不能小于 test_days，避免测试窗重叠")
        if self.min_train_samples <= 0:
            raise ValueError("min_train_samples 必须为正")
        if not isfinite(self.min_train_mean):
            raise ValueError("min_train_mean 必须为有限值")


DEFAULT_WALK_FORWARD_CONFIG = WalkForwardConfig()


@dataclass(frozen=True, slots=True)
class WalkForwardSelection:
    """一个测试窗、一个 regime 的选择记录。"""

    window: int
    train_start: int
    train_end: int
    test_start: int
    test_end: int
    regime: str
    entry_mode: EntryMode
    exit_mode: ExitVariant
    train_n: int
    train_mean: float
    test_n: int
    test_mean: float


@dataclass(frozen=True, slots=True)
class WalkForwardResult:
    """walk-forward 选择与测试样本。"""

    selections: list[WalkForwardSelection]
    selected_samples: list[EntryExitSample]
    baseline_samples: list[EntryExitSample]


def walk_forward(
    samples: Sequence[EntryExitSample],
    config: WalkForwardConfig = DEFAULT_WALK_FORWARD_CONFIG,
) -> WalkForwardResult:
    """按 regime 在训练窗内选策略，再在测试窗评估。"""
    if not samples:
        return WalkForwardResult([], [], [])

    ordered = sorted(samples, key=_pattern_time)
    start = _pattern_time(ordered[0])
    end = _pattern_time(ordered[-1])
    test_start = start + config.train_days * _DAY_SECONDS

    selections: list[WalkForwardSelection] = []
    selected_samples: list[EntryExitSample] = []
    baseline_samples: list[EntryExitSample] = []
    window = 0

    while test_start + config.test_days * _DAY_SECONDS <= end + 1:
        window += 1
        test_end = test_start + config.test_days * _DAY_SECONDS
        train_start = (
            start
            if config.expanding
            else test_start - config.train_days * _DAY_SECONDS
        )
        train = [
            sample
            for sample in ordered
            if train_start <= _pattern_time(sample) < test_start
        ]
        test = [
            sample
            for sample in ordered
            if test_start <= _pattern_time(sample) < test_end
        ]
        regimes = sorted(
            {
                sample.regime
                for sample in test
                if "na" not in sample.regime
            }
        )

        for regime in regimes:
            train_regime = [
                sample for sample in train if sample.regime == regime
            ]
            chosen = _choose(train_regime, config)
            if chosen is None:
                continue
            entry_mode, exit_mode, train_n, train_mean = chosen
            test_selected = [
                sample
                for sample in test
                if sample.regime == regime
                and sample.entry_mode is entry_mode
                and sample.exit_mode is exit_mode
            ]
            if not test_selected:
                continue
            test_mean = _mean([sample.r_net for sample in test_selected])
            selections.append(
                WalkForwardSelection(
                    window=window,
                    train_start=train_start,
                    train_end=test_start,
                    test_start=test_start,
                    test_end=test_end,
                    regime=regime,
                    entry_mode=entry_mode,
                    exit_mode=exit_mode,
                    train_n=train_n,
                    train_mean=train_mean,
                    test_n=len(test_selected),
                    test_mean=test_mean,
                )
            )
            selected_samples.extend(test_selected)
            baseline_samples.extend(
                sample
                for sample in test
                if sample.regime == regime
                and sample.entry_mode is _BASELINE[0]
                and sample.exit_mode is _BASELINE[1]
            )

        test_start += config.step_days * _DAY_SECONDS

    return WalkForwardResult(
        selections=selections,
        selected_samples=selected_samples,
        baseline_samples=baseline_samples,
    )


def strategy_counts(
    samples: Sequence[EntryExitSample],
) -> Counter[tuple[EntryMode, ExitVariant]]:
    """已选样本的 entry × exit 分布。"""
    return Counter((sample.entry_mode, sample.exit_mode) for sample in samples)


def _choose(
    samples: Sequence[EntryExitSample],
    config: WalkForwardConfig,
) -> tuple[EntryMode, ExitVariant, int, float] | None:
    groups: dict[tuple[EntryMode, ExitVariant], list[float]] = {}
    for sample in samples:
        groups.setdefault((sample.entry_mode, sample.exit_mode), []).append(
            sample.r_net
        )
    candidates = [
        (mode, mean, len(values))
        for (mode, values) in groups.items()
        if len(values) >= config.min_train_samples
        and (mean := float(np.mean(values))) >= config.min_train_mean
    ]
    if not candidates:
        return None
    entry_mode, exit_mode = max(
        candidates,
        key=lambda item: (item[1], item[2]),
    )[0]
    values = groups[(entry_mode, exit_mode)]
    return entry_mode, exit_mode, len(values), float(np.mean(values))


def _pattern_time(sample: EntryExitSample) -> int:
    return sample.pattern_time if sample.pattern_time > 0 else sample.entry_time


def _mean(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0
