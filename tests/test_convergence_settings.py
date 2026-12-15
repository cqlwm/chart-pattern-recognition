"""收敛扫描设置：默认值、校验与周期排序。"""

from __future__ import annotations

import pytest

from chart_pattern_recognition.analysis.convergence_settings import (
    DEFAULT_SCAN_INTERVALS,
    ConvergenceSettings,
    normalize_intervals,
)


def test_defaults_use_100_symbols_and_current_intervals() -> None:
    settings = ConvergenceSettings()

    assert settings.universe_size == 100
    assert settings.intervals == DEFAULT_SCAN_INTERVALS


def test_universe_size_must_be_positive() -> None:
    with pytest.raises(ValueError):
        ConvergenceSettings(universe_size=0)


def test_universe_size_has_an_upper_bound() -> None:
    with pytest.raises(ValueError):
        ConvergenceSettings(universe_size=1_001)


def test_intervals_cannot_be_empty() -> None:
    with pytest.raises(ValueError):
        ConvergenceSettings(intervals=())


def test_unknown_interval_is_rejected() -> None:
    with pytest.raises(ValueError):
        ConvergenceSettings(intervals=("1h", "7m"))


def test_intervals_are_deduplicated_and_sorted_descending() -> None:
    settings = ConvergenceSettings(intervals=("15m", "1d", "15m", "4h"))

    assert settings.intervals == ("1d", "4h", "15m")


def test_calendar_month_sorts_before_week() -> None:
    assert normalize_intervals(("1w", "1M", "3d")) == ("1M", "1w", "3d")


def test_settings_are_immutable() -> None:
    settings = ConvergenceSettings()

    with pytest.raises(AttributeError):
        settings.universe_size = 50  # type: ignore[misc]
