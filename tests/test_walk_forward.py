"""L4c regime 分层 walk-forward 测试：选择、基线、时间窗与切分。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.core.entries import EntryMode
from chart_pattern_recognition.core.exits import FillReason
from chart_pattern_recognition.core.patterns import PatternKind
from chart_pattern_recognition.evaluation.entry_exit_matrix import EntryExitSample
from chart_pattern_recognition.evaluation.pattern_exits import ExitVariant
from chart_pattern_recognition.evaluation.walk_forward import (
    WalkForwardConfig,
    strategy_counts,
    walk_forward,
)

DAY = 86_400


def _sample(
    pattern_id: str,
    pattern_time: int,
    regime: str,
    r_net: float,
    *,
    entry_mode: EntryMode = EntryMode.BREAKOUT,
    exit_mode: ExitVariant = ExitVariant.STRUCTURE,
    entry_time: int | None = None,
) -> EntryExitSample:
    return EntryExitSample(
        symbol="BTCUSDT",
        interval="1h",
        pattern_id=pattern_id,
        kind=PatternKind.DOUBLE_TOP,
        direction=-1,
        entry_mode=entry_mode,
        exit_mode=exit_mode,
        entry_time=pattern_time if entry_time is None else entry_time,
        entry_price=100.0,
        r_gross=r_net,
        r_net=r_net,
        mfe_atr=1.0,
        mae_atr=0.5,
        mfe_capture=0.5,
        tp1_hit=True,
        tp2_hit=False,
        final_reason=FillReason.TP1,
        regime=regime,
        pattern_time=pattern_time,
    )


def _config(
    *,
    expanding: bool = False,
    step_days: int = 10,
    test_days: int = 10,
    min_train_samples: int = 2,
    min_train_mean: float = 0.0,
) -> WalkForwardConfig:
    return WalkForwardConfig(
        train_days=10,
        test_days=test_days,
        step_days=step_days,
        expanding=expanding,
        min_train_samples=min_train_samples,
        min_train_mean=min_train_mean,
    )


def test_selects_best_positive_strategy_and_tests_next_window() -> None:
    samples = [
        _sample("p0", 1 * DAY, "vol_mid/above", 1.0),
        _sample("p1", 5 * DAY, "vol_mid/above", 1.0),
        _sample("p2", 15 * DAY, "vol_mid/above", 2.0),
        _sample("p3", 25 * DAY, "vol_mid/above", 3.0),
    ]

    result = walk_forward(samples, _config())

    assert len(result.selections) == 1
    selection = result.selections[0]
    assert selection.entry_mode is EntryMode.BREAKOUT
    assert selection.exit_mode is ExitVariant.STRUCTURE
    assert selection.train_n == 2
    assert selection.test_n == 1
    assert [sample.pattern_id for sample in result.selected_samples] == ["p2"]
    assert [sample.pattern_id for sample in result.baseline_samples] == ["p2"]


def test_no_positive_train_strategy_skips_window() -> None:
    samples = [
        _sample("p0", 1 * DAY, "vol_mid/above", -1.0),
        _sample("p1", 5 * DAY, "vol_mid/above", -1.0),
        _sample("p2", 15 * DAY, "vol_mid/above", 2.0),
        # 把数据末端推到测试窗结束，确保测试窗完整
        _sample("p_end", 21 * DAY, "vol_mid/above", 2.0),
    ]

    result = walk_forward(samples, _config())

    assert result.selections == []
    assert result.selected_samples == []
    assert result.baseline_samples == []


def test_regime_without_train_is_not_traded() -> None:
    samples = [
        _sample("p0", 1 * DAY, "vol_mid/above", 1.0),
        _sample("p1", 5 * DAY, "vol_mid/above", 1.0),
        _sample("p2", 15 * DAY, "vol_mid/above", 2.0),
        _sample("p3", 15 * DAY, "vol_low/below", 2.0),
        _sample("p_end", 21 * DAY, "vol_mid/above", 2.0),
    ]

    result = walk_forward(samples, _config())

    assert len(result.selections) == 1
    assert [sample.pattern_id for sample in result.selected_samples] == ["p2"]
    assert [sample.pattern_id for sample in result.baseline_samples] == ["p2"]


def test_pattern_time_controls_window() -> None:
    samples = [
        # entry_time 落在测试窗，但形态本身属于训练窗
        _sample(
            "p0",
            1 * DAY,
            "vol_mid/above",
            1.0,
            entry_time=15 * DAY,
        ),
        _sample("p1", 5 * DAY, "vol_mid/above", 1.0),
        _sample("p2", 15 * DAY, "vol_mid/above", 2.0),
        _sample("p_end", 21 * DAY, "vol_mid/above", 2.0),
    ]

    result = walk_forward(samples, _config())

    assert [sample.pattern_id for sample in result.selected_samples] == ["p2"]


def test_expanding_train_accumulates_earlier_samples() -> None:
    samples = [
        _sample("p0", 1 * DAY, "vol_mid/above", 1.0),
        _sample("p1", 5 * DAY, "vol_mid/above", 1.0),
        _sample("p2", 15 * DAY, "vol_mid/above", 1.0),
        _sample("p3", 25 * DAY, "vol_mid/above", 1.0),
        # 仅用于把数据末端推到足以容纳第二个完整测试窗
        _sample("p4", 31 * DAY, "vol_mid/above", 1.0),
    ]

    expanding = walk_forward(samples, _config(expanding=True))
    rolling = walk_forward(samples, _config(expanding=False))

    assert len(expanding.selections) == 2
    assert len(rolling.selections) == 1


def test_step_shorter_than_test_raises() -> None:
    with pytest.raises(ValueError, match="step_days"):
        _config(step_days=5, test_days=10)


def test_empty_samples_return_empty() -> None:
    result = walk_forward([], _config())

    assert result.selections == []
    assert result.selected_samples == []
    assert result.baseline_samples == []


def test_strategy_counts() -> None:
    samples = [
        _sample("p0", 1 * DAY, "vol_mid/above", 1.0),
        _sample(
            "p1",
            1 * DAY,
            "vol_mid/above",
            1.0,
            entry_mode=EntryMode.RETEST_NECKLINE,
        ),
    ]

    counts = strategy_counts(samples)

    assert counts[(EntryMode.BREAKOUT, ExitVariant.STRUCTURE)] == 1
    assert counts[(EntryMode.RETEST_NECKLINE, ExitVariant.STRUCTURE)] == 1
