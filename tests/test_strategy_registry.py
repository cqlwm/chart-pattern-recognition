from __future__ import annotations

import math

import pytest

from chart_pattern_recognition.strategy.errors import (
    InvalidParamsError,
    UnknownStrategyError,
)
from chart_pattern_recognition.strategy.registry import (
    get_strategy,
    list_strategies,
    param_defaults,
    resolve_params,
)


def test_registry_exposes_at_least_the_flip_strategy() -> None:
    ids = [item.id for item in list_strategies()]

    assert "alpha_breakout_flip" in ids
    assert get_strategy("alpha_breakout_flip").family == "strategy-alpha-breakout-flip"


def test_unknown_strategy_lists_available_ids() -> None:
    with pytest.raises(UnknownStrategyError, match="alpha_breakout_flip"):
        get_strategy("nope")


def test_resolve_params_fills_defaults() -> None:
    strategy = get_strategy("alpha_breakout_flip")

    assert resolve_params(strategy, {}) == param_defaults(strategy)


def test_resolve_params_rejects_unknown_keys() -> None:
    with pytest.raises(InvalidParamsError, match="未知参数"):
        resolve_params(get_strategy("alpha_breakout_flip"), {"fastest": 3.0})


def test_resolve_params_rejects_non_finite() -> None:
    with pytest.raises(InvalidParamsError, match="有限"):
        resolve_params(get_strategy("alpha_breakout_flip"), {"atr_multiple": math.nan})


def test_resolve_params_rejects_out_of_range() -> None:
    with pytest.raises(InvalidParamsError, match=r"\["):
        resolve_params(get_strategy("alpha_breakout_flip"), {"atr_period": 500.0})


def test_resolve_params_requires_integer_for_int_params() -> None:
    with pytest.raises(InvalidParamsError, match="整数"):
        resolve_params(get_strategy("alpha_breakout_flip"), {"atr_period": 8.5})


def test_resolve_params_keeps_bool_as_zero_or_one() -> None:
    resolved = resolve_params(get_strategy("alpha_breakout_flip"), {"invert": 1.0})

    assert resolved["invert"] == 1.0
    assert isinstance(resolved["invert"], float)
