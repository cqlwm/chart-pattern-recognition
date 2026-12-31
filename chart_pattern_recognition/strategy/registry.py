"""L4.7 策略注册表：id → 策略对象，参数由 `ParamSpec` 声明。

新增策略只需实现 `Strategy` 协议并登记到 `_BUILTINS`，不改引擎、不改 API。
"""

from __future__ import annotations

from collections.abc import Mapping
from math import isfinite

from .builtins.alpha_accel_rebound import AlphaAccelRebound
from .builtins.alpha_breakout_no_overlap import AlphaBreakoutNoOverlap
from .builtins.alpha_double_break import (
    AlphaDoubleBreak,
    AlphaDoubleBreakV2,
    AlphaDoubleBreakV3,
    AlphaDoubleBreakV4,
    AlphaDoubleBreakV5,
    AlphaDoubleBreakV6,
)
from .builtins.alpha_double_break_fvg import AlphaDoubleBreakFvg
from .builtins.alpha_ema200_pyramid import AlphaEma200Pyramid
from .builtins.alpha_fade import AlphaFadeFlip
from .builtins.alpha_fade_pyramid import AlphaFadePyramid
from .builtins.alpha_flip import AlphaBreakoutFlip
from .builtins.alpha_flip_risk_sizing import AlphaFlipRiskSizing
from .builtins.alpha_fvg_break import AlphaFvgBreak
from .builtins.alpha_htf_pyramid import AlphaHtfPyramid
from .builtins.alpha_regime_fade import AlphaRegimeFade
from .builtins.alpha_segment import AlphaSegmentFilter
from .builtins.alpha_trend_pyramid import AlphaTrendPyramid
from .builtins.alpha_zigzag_fvg_pullback import AlphaZigzagFvgPullback
from .builtins.breakout_trend import BreakoutTrendLong
from .builtins.daily_bias_structure import (
    DailyBiasCountertrendRetest,
    DailyBiasTrendPullback,
)
from .builtins.htf_pullback import HtfPullback, HtfPullbackV2, HtfPullbackV3
from .builtins.setups import RangeBreakout, RangeReversal, TrendPullback
from .builtins.smc import LiquiditySweep, OrderBlockRetest
from .builtins.smc_structure_fvg import SmcStructureFvg
from .builtins.smc_zigzag_sweep_choch import SmcZigzagSweepChochStrategy
from .builtins.symmetric_triangle import SymmetricTriangleBreakout
from .builtins.trendline import TrendlineBreakKeylevel
from .builtins.zone import ZoneEntry
from .contracts import ParamSpec, Strategy
from .errors import InvalidParamsError, UnknownStrategyError

_BUILTINS: tuple[Strategy, ...] = (
    AlphaBreakoutFlip(),
    AlphaAccelRebound(),
    AlphaBreakoutNoOverlap(),
    AlphaTrendPyramid(),
    AlphaFadePyramid(),
    AlphaEma200Pyramid(),
    AlphaHtfPyramid(),
    AlphaSegmentFilter(),
    AlphaRegimeFade(),
    AlphaFadeFlip(),
    AlphaZigzagFvgPullback(),
    HtfPullback(),
    HtfPullbackV2(),
    HtfPullbackV3(),
    AlphaDoubleBreak(),
    AlphaDoubleBreakV2(),
    AlphaDoubleBreakV3(),
    AlphaDoubleBreakV4(),
    AlphaDoubleBreakV5(),
    AlphaDoubleBreakV6(),
    AlphaDoubleBreakFvg(),
    TrendPullback(),
    RangeReversal(),
    RangeBreakout(),
    ZoneEntry(),
    LiquiditySweep(),
    OrderBlockRetest(),
    SmcStructureFvg(),
    TrendlineBreakKeylevel(),
    BreakoutTrendLong(),
    SymmetricTriangleBreakout(),
    DailyBiasTrendPullback(),
    DailyBiasCountertrendRetest(),
    AlphaFvgBreak(),
    AlphaFlipRiskSizing(),
    SmcZigzagSweepChochStrategy(),
)

STRATEGIES: dict[str, Strategy] = {item.id: item for item in _BUILTINS}


def list_strategies() -> tuple[Strategy, ...]:
    return _BUILTINS


def get_strategy(strategy_id: str) -> Strategy:
    strategy = STRATEGIES.get(strategy_id)
    if strategy is None:
        known = "、".join(sorted(STRATEGIES))
        raise UnknownStrategyError(f"未知策略 {strategy_id}；可用：{known}")
    return strategy


def resolve_params(strategy: Strategy, raw: Mapping[str, float]) -> dict[str, float]:
    """补齐默认值、拒绝未知/非有限/越界参数，统一返回 float（bool 为 0/1）。

    Raises
    ------
    InvalidParamsError
        参数未知、非有限、类型不符或越界。
    """
    specs = {spec.name: spec for spec in strategy.params}
    unknown = sorted(set(raw) - set(specs))
    if unknown:
        raise InvalidParamsError(f"未知参数：{'、'.join(unknown)}")

    resolved: dict[str, float] = {}
    for name, spec in specs.items():
        value = float(raw.get(name, spec.default))
        if not isfinite(value):
            raise InvalidParamsError(f"参数 {spec.label} 必须是有限数值")
        if spec.kind in ("int", "bool"):
            rounded = round(value)
            if abs(value - rounded) > 1e-9:
                raise InvalidParamsError(f"参数 {spec.label} 必须是整数")
            value = float(rounded)
        if not (spec.min <= value <= spec.max):
            raise InvalidParamsError(
                f"参数 {spec.label} 必须在 [{spec.min:g}, {spec.max:g}] 内，实际 {value:g}"
            )
        resolved[name] = value
    return resolved


def param_defaults(strategy: Strategy) -> dict[str, float]:
    return {spec.name: float(spec.default) for spec in strategy.params}


def param_specs(strategy: Strategy) -> tuple[ParamSpec, ...]:
    return strategy.params
