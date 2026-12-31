"""策略：SMC ZigZag 扫流动性 × CHoCH × 回踩破位点/FVG（`smc_zigzag_sweep_choch`）。

把「等高点/等低点流动性池 → 刺破扫盘 → 跌破/升破冲刺前最后折点（CHoCH）并出现位移 →
回踩被跌破/升破的折点位（支撑阻力转换）或回踩 FVG 与 OB 重合区 → 反转顺势入场」
写成可回测的纯函数信号。

核心边界
--------
- 外层价格 ZigZag（`zigzag_k`）定池折点与对侧目标池，内层价格 ZigZag（`inner_k`）定冲刺前
  最后一个 Higher Low / Lower High（缺失回退外层中间折点）。只消费 `confirm_index <= t`（CHoCH
  参考位严格 `confirm_index < t`）且形成于扫盘极值之前的折点，不用扫盘后低点冒充 Higher Low。
- CHoCH 确认后同时等待两类回踩区，任一区被首次回踩触及即在当根收盘评估入场，并消耗整个 setup：
  1) 破位点区：CHoCH 参考位本身（被跌破的低点 = 支撑转阻力 / 被升破的高点 = 阻力转支撑），
     `sr_retest=1`（默认）开启，`t > choch_index` 起可触碰，`max_retest_bars` 超时或收盘收回该位即失效；
  2) FVG 区：只用 CHoCH 确认根至之后 `fvg_bars` 根内形成的同向有效 FVG，回踩判定严格发生在
     区域形成根之后（`t > zone_ready_index`），不在 FVG 第 3 根自身 K 线上自引用触发；超时或收盘
     击穿远端即失效。两区各自独立失效，收盘击穿扫盘极值则整体作废。
- 策略只跟踪形态状态（`SetupStage`），不复制持仓或撮合状态；每个区域只在首次有效回踩触碰时
  评估一次（无论是否发出信号都消耗该 setup）。入场为当根收盘市价信号，撮合交给统一引擎。
- `STATIC` + `SINGLE` + `DROP`：止损在扫盘极值外侧 `stop_buffer_atr`×ATR，目标支持对侧池 / 2R / 3R。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ...analysis.fvg import Fvg, FvgSide, detect_fvgs
from ...analysis.price_zigzag import PriceZigzagSpec, Swing, detect_price_zigzag
from ...analysis.swings import PivotKind
from ...core.atr import atr_series
from ...core.intervals import SUPPORTED_INTERVALS
from ...core.oscillators import rsi_series
from ..contracts import (
    Barriers,
    ExitMode,
    FrameEnd,
    Lifecycle,
    ParamSpec,
    PositionPolicy,
    SignalFrame,
)
from ..errors import InvalidParamsError

DEFAULT_ZIGZAG_K = 1.5
DEFAULT_INNER_K = 0.8
DEFAULT_EQ_TOLERANCE_ATR = 0.25
DEFAULT_MIN_SEPARATION_BARS = 5
DEFAULT_MIN_PULLBACK_ATR = 1.0
DEFAULT_MAX_CHOCH_BARS = 40
DEFAULT_MIN_DROP_ATR = 1.5
DEFAULT_FVG_BARS = 3
DEFAULT_MIN_GAP_ATR = 0.1
DEFAULT_REQUIRE_OB_OVERLAP = False
DEFAULT_SR_RETEST = True
DEFAULT_MAX_RETEST_BARS = 40
DEFAULT_RSI_DIVERGENCE = False
DEFAULT_RSI_MID_FILTER = False
DEFAULT_RSI_PERIOD = 14
DEFAULT_STOP_BUFFER_ATR = 0.25
DEFAULT_TARGET_RULE = 1
DEFAULT_MIN_RR = 1.0
DEFAULT_MAX_HOLD = 200
DEFAULT_COOLDOWN_BARS = 0
DEFAULT_ATR_PERIOD = 14

_PARAMS: tuple[ParamSpec, ...] = (
    ParamSpec(name="direction_mode", label="方向(0双向/1只多/2只空)", kind="int", default=0, min=0, max=2, step=1),
    ParamSpec(name="atr_period", label="ATR 周期", kind="int", default=DEFAULT_ATR_PERIOD, min=2, max=100, step=1),
    ParamSpec(name="zigzag_k", label="外层 ZigZag 回撤(ATR)", kind="float", default=DEFAULT_ZIGZAG_K, min=0.3, max=15.0, step=0.1),
    ParamSpec(name="inner_k", label="内层 ZigZag 回撤(ATR)", kind="float", default=DEFAULT_INNER_K, min=0.2, max=10.0, step=0.1),
    ParamSpec(name="eq_tolerance_atr", label="等高/低点容差(ATR)", kind="float", default=DEFAULT_EQ_TOLERANCE_ATR, min=0.0, max=2.0, step=0.05),
    ParamSpec(name="min_separation_bars", label="双顶/底最小间隔(根)", kind="int", default=DEFAULT_MIN_SEPARATION_BARS, min=2, max=200, step=1),
    ParamSpec(name="min_pullback_atr", label="中间回调最小幅度(ATR)", kind="float", default=DEFAULT_MIN_PULLBACK_ATR, min=0.1, max=20.0, step=0.1),
    ParamSpec(name="max_choch_bars", label="扫盘后CHoCH最长等待(根)", kind="int", default=DEFAULT_MAX_CHOCH_BARS, min=2, max=500, step=1),
    ParamSpec(name="min_drop_atr", label="CHoCH最小位移(ATR)", kind="float", default=DEFAULT_MIN_DROP_ATR, min=0.0, max=20.0, step=0.1),
    ParamSpec(name="fvg_bars", label="CHoCH后FVG窗口(根)", kind="int", default=DEFAULT_FVG_BARS, min=0, max=20, step=1),
    ParamSpec(name="min_gap_atr", label="FVG最小缺口(ATR)", kind="float", default=DEFAULT_MIN_GAP_ATR, min=0.0, max=2.0, step=0.05),
    ParamSpec(name="require_ob_overlap", label="要求FVG/OB重合", kind="bool", default=int(DEFAULT_REQUIRE_OB_OVERLAP), min=0, max=1, step=1),
    ParamSpec(name="sr_retest", label="允许回踩破位点(支撑阻力)", kind="bool", default=int(DEFAULT_SR_RETEST), min=0, max=1, step=1),
    ParamSpec(name="max_retest_bars", label="回踩最长等待(根)", kind="int", default=DEFAULT_MAX_RETEST_BARS, min=1, max=500, step=1),
    ParamSpec(name="rsi_divergence", label="RSI背离过滤", kind="bool", default=int(DEFAULT_RSI_DIVERGENCE), min=0, max=1, step=1),
    ParamSpec(name="rsi_mid_filter", label="RSI 50中轴过滤", kind="bool", default=int(DEFAULT_RSI_MID_FILTER), min=0, max=1, step=1),
    ParamSpec(name="rsi_period", label="RSI 周期", kind="int", default=DEFAULT_RSI_PERIOD, min=2, max=100, step=1),
    ParamSpec(name="stop_buffer_atr", label="止损缓冲(ATR)", kind="float", default=DEFAULT_STOP_BUFFER_ATR, min=0.0, max=5.0, step=0.05),
    ParamSpec(name="target_rule", label="目标(0对侧池/1 2R/2 3R)", kind="int", default=DEFAULT_TARGET_RULE, min=0, max=2, step=1),
    ParamSpec(name="min_rr", label="最低盈亏比", kind="float", default=DEFAULT_MIN_RR, min=0.1, max=20.0, step=0.1),
    ParamSpec(name="max_hold", label="最长持仓根数", kind="int", default=DEFAULT_MAX_HOLD, min=10, max=2000, step=10),
    ParamSpec(name="cooldown_bars", label="平仓后冷却(根)", kind="int", default=DEFAULT_COOLDOWN_BARS, min=0, max=500, step=1),
)
_PARAM_MAP: dict[str, ParamSpec] = {item.name: item for item in _PARAMS}


class SetupStage(StrEnum):
    """单个方向跟踪器的形态阶段；持仓状态不在策略内跟踪。"""

    IDLE = "idle"
    SWEPT = "swept"
    RETEST = "retest"


def _check_param(name: str, value: float) -> None:
    spec = _PARAM_MAP[name]
    if not math.isfinite(value):
        raise InvalidParamsError(f"参数 {spec.label} 必须是有限值，实际 {value}")
    if not (spec.min <= value <= spec.max):
        raise InvalidParamsError(f"参数 {spec.label} 必须在 [{spec.min}, {spec.max}] 内，实际 {value}")
    if spec.kind in ("int", "bool") and value != round(value):
        raise InvalidParamsError(f"参数 {spec.label} 必须是整数，实际 {value}")


@dataclass(frozen=True, slots=True)
class SweepChochSpec:
    """不可变策略参数快照；与前端 `ParamSpec` 一一对应。"""

    direction_mode: int = 0
    atr_period: int = DEFAULT_ATR_PERIOD
    zigzag_k: float = DEFAULT_ZIGZAG_K
    inner_k: float = DEFAULT_INNER_K
    eq_tolerance_atr: float = DEFAULT_EQ_TOLERANCE_ATR
    min_separation_bars: int = DEFAULT_MIN_SEPARATION_BARS
    min_pullback_atr: float = DEFAULT_MIN_PULLBACK_ATR
    max_choch_bars: int = DEFAULT_MAX_CHOCH_BARS
    min_drop_atr: float = DEFAULT_MIN_DROP_ATR
    fvg_bars: int = DEFAULT_FVG_BARS
    min_gap_atr: float = DEFAULT_MIN_GAP_ATR
    require_ob_overlap: bool = DEFAULT_REQUIRE_OB_OVERLAP
    sr_retest: bool = DEFAULT_SR_RETEST
    max_retest_bars: int = DEFAULT_MAX_RETEST_BARS
    rsi_divergence: bool = DEFAULT_RSI_DIVERGENCE
    rsi_mid_filter: bool = DEFAULT_RSI_MID_FILTER
    rsi_period: int = DEFAULT_RSI_PERIOD
    stop_buffer_atr: float = DEFAULT_STOP_BUFFER_ATR
    target_rule: int = DEFAULT_TARGET_RULE
    min_rr: float = DEFAULT_MIN_RR
    max_hold: int = DEFAULT_MAX_HOLD
    cooldown_bars: int = DEFAULT_COOLDOWN_BARS

    def __post_init__(self) -> None:
        for spec in _PARAMS:
            raw: float = float(getattr(self, spec.name))
            _check_param(spec.name, raw)
        if self.min_drop_atr < 0.0 or self.stop_buffer_atr < 0.0:
            raise ValueError("min_drop_atr 与 stop_buffer_atr 不能为负")

    @classmethod
    def from_params(cls, values: Mapping[str, float]) -> SweepChochSpec:
        unknown = sorted(set(values) - set(_PARAM_MAP))
        if unknown:
            raise InvalidParamsError(f"未知参数：{'、'.join(unknown)}")
        merged: dict[str, float] = {spec.name: float(spec.default) for spec in _PARAMS}
        merged.update({key: float(value) for key, value in values.items()})
        for name, value in merged.items():
            _check_param(name, value)
        return cls(
            direction_mode=int(merged["direction_mode"]),
            atr_period=int(merged["atr_period"]),
            zigzag_k=merged["zigzag_k"],
            inner_k=merged["inner_k"],
            eq_tolerance_atr=merged["eq_tolerance_atr"],
            min_separation_bars=int(merged["min_separation_bars"]),
            min_pullback_atr=merged["min_pullback_atr"],
            max_choch_bars=int(merged["max_choch_bars"]),
            min_drop_atr=merged["min_drop_atr"],
            fvg_bars=int(merged["fvg_bars"]),
            min_gap_atr=merged["min_gap_atr"],
            require_ob_overlap=bool(int(merged["require_ob_overlap"])),
            sr_retest=bool(int(merged["sr_retest"])),
            max_retest_bars=int(merged["max_retest_bars"]),
            rsi_divergence=bool(int(merged["rsi_divergence"])),
            rsi_mid_filter=bool(int(merged["rsi_mid_filter"])),
            rsi_period=int(merged["rsi_period"]),
            stop_buffer_atr=merged["stop_buffer_atr"],
            target_rule=int(merged["target_rule"]),
            min_rr=merged["min_rr"],
            max_hold=int(merged["max_hold"]),
            cooldown_bars=int(merged["cooldown_bars"]),
        )


@dataclass(frozen=True, slots=True)
class Zone:
    """CHoCH 后形成的回踩候选区域（原价格坐标，`zone_low <= zone_high`）。"""

    fvg_formed_index: int
    zone_low: float
    zone_high: float
    far_edge: float
    ob_low: float
    ob_high: float


@dataclass(frozen=True, slots=True)
class _Pair:
    pa: Swing
    mid: Swing
    pb: Swing


@dataclass(frozen=True, slots=True)
class _Entry:
    index: int
    direction: int
    stop: float
    target: float
    deadline: int


@dataclass(frozen=True, slots=True)
class _MarketData:
    open: NDArray[np.float64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    atr: NDArray[np.float64]
    rsi: NDArray[np.float64]
    outer_swings: tuple[Swing, ...]
    inner_swings: tuple[Swing, ...]
    fvgs: tuple[Fvg, ...]


def _beyond_favorable(price: float, level: float, direction: int) -> bool:
    """价格沿交易方向越过 level（多单 price > level，空单 price < level）。"""
    return price > level if direction > 0 else price < level


def _beyond_adverse(price: float, level: float, direction: int) -> bool:
    """价格逆交易方向越过 level（多单 price < level，空单 price > level）。"""
    return price < level if direction > 0 else price > level


def choose_reference_level(
    t: int,
    inner_swings: Sequence[Swing],
    *,
    hb_index: int,
    s_extreme_index: int,
    fallback_level: float,
    fallback_confirm_index: int,
    direction: int,
) -> tuple[float, int]:
    """选择 bar `t` 已知的 CHoCH 参考位，返回 `(level_price, confirm_index)`。

    前置条件：`inner_swings` 按 `index` 升序排列（与 `detect_price_zigzag` 输出一致）。
    候选内层折点必须：
    - 与 CHoCH 参考位同类型（空头取 LOW、多头取 HIGH），且 `confirm_index < t`、`index < t`；
    - 形成于第二个池折点之后、扫盘极值根之前（`hb_index < index < s_extreme_index`），
      排除扫盘后下跌/反弹途中刚形成的折点；
    - 构成连续阶梯（Higher Low / Lower High）：从 `fallback_level` 出发依次比较窗口内同类内层折点，
      只有相对前一个同类内层折点抬高（空）/降低（多）才更新最佳参考位；没有则回退外层中间折点。
    """
    if direction not in (-1, 1):
        raise ValueError(f"direction 必须是 ±1，实际 {direction}")
    ref_kind = PivotKind.LOW if direction < 0 else PivotKind.HIGH
    lo = bisect_right(inner_swings, hb_index, key=lambda p: p.index)
    prev_price = fallback_level
    best_price = fallback_level
    best_confirm = fallback_confirm_index
    for i in range(lo, len(inner_swings)):
        pivot = inner_swings[i]
        if pivot.index >= t or pivot.index >= s_extreme_index:
            break
        if pivot.kind is not ref_kind or pivot.confirm_index >= t:
            continue
        is_step = pivot.price > prev_price if direction < 0 else pivot.price < prev_price
        prev_price = pivot.price
        if is_step:
            best_price = pivot.price
            best_confirm = pivot.confirm_index
    return best_price, best_confirm


def _order_block_range(
    open_: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    *,
    start: int,
    end_exclusive: int,
    direction: int,
) -> tuple[float, float]:
    """OB 区间：从 `end_exclusive-1` 向前到 `start` 的最后一根异色 K 线 `[low, high]`。

    空头取阳线（`close > open`），多头取阴线（`close < open`）；无则取 `start` 根区间。
    """
    fallback = (float(low[start]), float(high[start]))
    for j in range(end_exclusive - 1, start - 1, -1):
        if direction < 0 and float(close[j]) > float(open_[j]):
            return float(low[j]), float(high[j])
        if direction > 0 and float(close[j]) < float(open_[j]):
            return float(low[j]), float(high[j])
    return fallback


def select_zone(
    fvgs: Sequence[Fvg],
    u: int,
    *,
    choch_index: int,
    s_extreme_index: int,
    require_ob_overlap: bool,
    open: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    direction: int,
) -> Zone | None:
    """在 bar `u` 收盘时点选择最新可用回踩区（只含 `u` 及之前已确认、未失效的信息）。

    前置条件：`fvgs` 按 `formed_index` 升序排列（`detect_price_zigzag` 同源的 `detect_fvgs` 输出保证）。
    FVG 必须在 `[max(choch_index, s_extreme_index + 1), u]` 内形成且 `u < expires_index`
    （当根收盘未击穿 FVG 远端）。`require_ob_overlap=True` 时取与 OB 有正宽度交集的最新 FVG，
    交集区间为 `[max(gap_low, ob_low), min(gap_high, ob_high)]`；为 False 时直接用 FVG 区间。
    """
    if direction not in (-1, 1):
        raise ValueError(f"direction 必须是 ±1，实际 {direction}")
    side = FvgSide.BEARISH if direction < 0 else FvgSide.BULLISH
    min_formed = max(choch_index, s_extreme_index + 1)
    for fvg in reversed(fvgs):
        if fvg.formed_index < min_formed:
            break
        if fvg.formed_index > u or fvg.side is not side or u >= fvg.expires_index:
            continue
        ob_low, ob_high = _order_block_range(
            open, high, low, close,
            start=s_extreme_index,
            end_exclusive=fvg.formed_index,
            direction=direction,
        )
        far_edge = fvg.gap_high if direction < 0 else fvg.gap_low
        if not require_ob_overlap:
            return Zone(fvg.formed_index, fvg.gap_low, fvg.gap_high, far_edge, ob_low, ob_high)
        zone_low = max(fvg.gap_low, ob_low)
        zone_high = min(fvg.gap_high, ob_high)
        if zone_low < zone_high:
            return Zone(fvg.formed_index, zone_low, zone_high, far_edge, ob_low, ob_high)
    return None


def pool_target(
    direction: int,
    entry: float,
    trigger_index: int,
    swings: Sequence[Swing],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
) -> float | None:
    """入场价外侧最近、已确认且截至 `trigger_index` 未被刺破的外层对侧折点目标价。

    空头取入场价下方的摆动低点池（未被 `low < price` 刺破），多头取上方摆动高点池。
    """
    target_kind = PivotKind.LOW if direction < 0 else PivotKind.HIGH
    best: float | None = None
    for swing in swings:
        if swing.kind is not target_kind or swing.confirm_index >= trigger_index:
            continue
        if direction < 0 and swing.price >= entry:
            continue
        if direction > 0 and swing.price <= entry:
            continue
        start = swing.confirm_index + 1
        end = trigger_index + 1
        if start < end:
            pierced = (
                bool(np.any(low[start:end] < swing.price))
                if direction < 0
                else bool(np.any(high[start:end] > swing.price))
            )
            if pierced:
                continue
        if best is None or direction < 0 and swing.price > best or direction > 0 and swing.price < best:
            best = swing.price
    return best


@dataclass(slots=True)
class _Tracker:
    """单向形态跟踪器：只持有当前 setup 的可见事实，不持有撮合/持仓状态。"""

    direction: int
    spec: SweepChochSpec
    stage: SetupStage = SetupStage.IDLE
    latest_pair: _Pair | None = None
    pair: _Pair | None = None
    consumed_pair: tuple[int, int] = (-1, -1)
    sweep_start: int = -1
    s_extreme: float = float("nan")
    s_extreme_index: int = -1
    choch_index: int = -1
    zone_ready_index: int = -1
    zone_low: float = float("nan")
    zone_high: float = float("nan")
    fvg_far_edge: float = float("nan")
    sr_level: float = float("nan")

    def reset(self) -> None:
        """回到 IDLE 并清空本轮 setup 状态；保留已消耗池对避免重复武装同一池。"""
        self.stage = SetupStage.IDLE
        self.pair = None
        self.sweep_start = -1
        self.s_extreme = float("nan")
        self.s_extreme_index = -1
        self.choch_index = -1
        self.zone_ready_index = -1
        self.zone_low = float("nan")
        self.zone_high = float("nan")
        self.fvg_far_edge = float("nan")
        self.sr_level = float("nan")

    def observe_pair(self, pair: _Pair) -> None:
        self.latest_pair = pair

    def step(self, t: int, data: _MarketData) -> _Entry | None:
        if self.stage is SetupStage.IDLE:
            return self._step_idle(t, data)
        if self.stage is SetupStage.SWEPT:
            return self._step_swept(t, data)
        return self._step_retest(t, data)

    def _pair_quality_ok(self, pair: _Pair, atr_t: float) -> bool:
        spec = self.spec
        if pair.pb.index - pair.pa.index < spec.min_separation_bars:
            return False
        if abs(pair.pb.price - pair.pa.price) > spec.eq_tolerance_atr * atr_t:
            return False
        pullback = abs(pair.pa.price - pair.mid.price)
        return pullback >= spec.min_pullback_atr * atr_t

    def _step_idle(self, t: int, data: _MarketData) -> _Entry | None:
        pair = self.latest_pair
        if pair is None or (pair.pa.index, pair.pb.index) == self.consumed_pair:
            return None
        atr_t = float(data.atr[t])
        if not math.isfinite(atr_t) or atr_t <= 0.0:
            return None
        close_t = float(data.close[t])
        # 尚未扫盘就先收盘击穿中间回调折点（上涨结构提前破坏）→ 本池作废不再武装
        if _beyond_favorable(close_t, pair.mid.price, self.direction):
            self.consumed_pair = (pair.pa.index, pair.pb.index)
            return None
        pool_line = (
            min(pair.pa.price, pair.pb.price)
            if self.direction > 0
            else max(pair.pa.price, pair.pb.price)
        )
        extreme = float(data.low[t]) if self.direction > 0 else float(data.high[t])
        if not _beyond_adverse(extreme, pool_line, self.direction):
            return None
        if not self._pair_quality_ok(pair, atr_t):
            return None

        self.pair = pair
        self.consumed_pair = (pair.pa.index, pair.pb.index)
        self.stage = SetupStage.SWEPT
        self.sweep_start = t
        self.s_extreme = extreme
        self.s_extreme_index = t
        return None

    def _step_swept(self, t: int, data: _MarketData) -> _Entry | None:
        extreme = float(data.low[t]) if self.direction > 0 else float(data.high[t])
        if (self.direction > 0 and extreme < self.s_extreme) or (
            self.direction < 0 and extreme > self.s_extreme
        ):
            self.s_extreme = extreme
            self.s_extreme_index = t

        if t - self.sweep_start > self.spec.max_choch_bars:
            self.reset()
            return None
        if t <= self.sweep_start:
            return None
        pair = self.pair
        if pair is None:
            self.reset()
            return None
        atr_t = float(data.atr[t])
        if not math.isfinite(atr_t) or atr_t <= 0.0:
            return None

        level, level_confirm = choose_reference_level(
            t,
            data.inner_swings,
            hb_index=pair.pb.index,
            s_extreme_index=self.s_extreme_index,
            fallback_level=pair.mid.price,
            fallback_confirm_index=pair.mid.confirm_index,
            direction=self.direction,
        )
        if level_confirm >= t:
            return None
        close_t = float(data.close[t])
        displacement = (close_t - self.s_extreme) if self.direction > 0 else (self.s_extreme - close_t)
        if not _beyond_favorable(close_t, level, self.direction):
            return None
        if displacement < self.spec.min_drop_atr * atr_t:
            return None

        self.choch_index = t
        # 破位点区：被跌破的参考低点（空）或升破的参考高点（多）自身作为平行回踩区
        self.sr_level = level if self.spec.sr_retest else float("nan")
        self.stage = SetupStage.RETEST
        zone = self._pick_zone(t, data)
        if zone is not None:
            self._apply_zone(zone, t)
        elif not math.isfinite(self.sr_level) and t >= self.choch_index + self.spec.fvg_bars:
            # 无破位点区且 FVG 窗口为 0：与旧行为一致，确认根即作废
            self.reset()
        return None

    def _pick_zone(self, u: int, data: _MarketData) -> Zone | None:
        return select_zone(
            data.fvgs,
            u,
            choch_index=self.choch_index,
            s_extreme_index=self.s_extreme_index,
            require_ob_overlap=self.spec.require_ob_overlap,
            open=data.open,
            high=data.high,
            low=data.low,
            close=data.close,
            direction=self.direction,
        )

    def _apply_zone(self, zone: Zone, t: int) -> None:
        self.zone_ready_index = t
        self.zone_low = zone.zone_low
        self.zone_high = zone.zone_high
        self.fvg_far_edge = zone.far_edge

    def _clear_fvg_zone(self) -> None:
        self.zone_ready_index = -1
        self.zone_low = float("nan")
        self.zone_high = float("nan")
        self.fvg_far_edge = float("nan")

    def _step_retest(self, t: int, data: _MarketData) -> _Entry | None:
        """CHoCH 后并行等待破位点区与 FVG 区；任一区首次被触碰即当根收盘评估入场。"""
        close_t = float(data.close[t])
        if _beyond_adverse(close_t, self.s_extreme, self.direction):
            self.reset()
            return None

        # FVG 区仍在 CHoCH 后的窗口内且尚未找到 → 每根继续扫描
        if not math.isfinite(self.zone_low) and t <= self.choch_index + self.spec.fvg_bars:
            zone = self._pick_zone(t, data)
            if zone is not None:
                self._apply_zone(zone, t)

        # 破位点区：超时或收盘收回该位（支撑阻力转换失败）即独立失效
        if math.isfinite(self.sr_level) and (
            t - self.choch_index > self.spec.max_retest_bars
            or _beyond_adverse(close_t, self.sr_level, self.direction)
        ):
            self.sr_level = float("nan")

        # FVG 区：超时或收盘击穿远端即独立失效
        if math.isfinite(self.zone_low) and (
            t - self.zone_ready_index > self.spec.max_retest_bars
            or _beyond_adverse(close_t, self.fvg_far_edge, self.direction)
        ):
            self._clear_fvg_zone()

        sr_active = math.isfinite(self.sr_level)
        fvg_active = math.isfinite(self.zone_low)
        if not sr_active and not fvg_active:
            self.reset()
            return None

        # 破位点区自 CHoCH 下一根起即可触碰；FVG 区严格晚于区域形成根（杜绝第 3 根自引用）
        sr_touched = sr_active and (
            float(data.high[t]) >= self.sr_level if self.direction < 0 else float(data.low[t]) <= self.sr_level
        )
        fvg_touched = fvg_active and t > self.zone_ready_index and (
            float(data.high[t]) >= self.zone_low if self.direction < 0 else float(data.low[t]) <= self.zone_high
        )
        if not (sr_touched or fvg_touched):
            return None

        # 首次有效回踩触碰只评估一次；无论发出信号还是因过滤/RR 跳过，都消耗本 setup
        entry = self._build_entry(t, close_t, data)
        self.reset()
        return entry

    def _rsi_ok(self, t: int, data: _MarketData) -> bool:
        spec = self.spec
        rsi_t = float(data.rsi[t])
        if spec.rsi_mid_filter:
            if not math.isfinite(rsi_t):
                return False
            if (self.direction < 0 and rsi_t >= 50.0) or (self.direction > 0 and rsi_t <= 50.0):
                return False
        if spec.rsi_divergence:
            if self.pair is None:
                return False
            pb_index = self.pair.pb.index
            rsi_s = float(data.rsi[self.s_extreme_index])
            rsi_b = float(data.rsi[pb_index])
            if not (math.isfinite(rsi_s) and math.isfinite(rsi_b)):
                return False
            price_extreme_broken = (
                float(data.high[self.s_extreme_index]) > float(data.high[pb_index])
                if self.direction < 0
                else float(data.low[self.s_extreme_index]) < float(data.low[pb_index])
            )
            if not price_extreme_broken:
                return False
            if self.direction < 0 and rsi_s >= rsi_b:
                return False
            if self.direction > 0 and rsi_s <= rsi_b:
                return False
        return True

    def _build_entry(self, t: int, close_t: float, data: _MarketData) -> _Entry | None:
        atr_t = float(data.atr[t])
        if not math.isfinite(atr_t) or atr_t <= 0.0 or not self._rsi_ok(t, data):
            return None
        spec = self.spec
        stop = (
            self.s_extreme - spec.stop_buffer_atr * atr_t
            if self.direction > 0
            else self.s_extreme + spec.stop_buffer_atr * atr_t
        )
        if (self.direction > 0 and stop >= close_t) or (self.direction < 0 and stop <= close_t):
            return None
        risk = (close_t - stop) if self.direction > 0 else (stop - close_t)

        target: float | None
        if spec.target_rule == 0:
            target = pool_target(
                self.direction, close_t, t, data.outer_swings, data.high, data.low
            )
        else:
            multiple = 2.0 if spec.target_rule == 1 else 3.0
            target = close_t + self.direction * multiple * risk
        if target is None or not _beyond_favorable(target, close_t, self.direction):
            return None
        reward = (target - close_t) if self.direction > 0 else (close_t - target)
        if reward / risk < spec.min_rr:
            return None
        return _Entry(t, self.direction, stop, target, t + spec.max_hold)


def _build_pairs(outer_swings: tuple[Swing, ...], direction: int) -> dict[int, list[_Pair]]:
    """预聚合可见池三元组 `(P_a, P_mid, P_b)`，按第二个池折点 `pb` 的确认根分桶。"""
    pool_kind = PivotKind.LOW if direction > 0 else PivotKind.HIGH
    mid_kind = PivotKind.HIGH if direction > 0 else PivotKind.LOW
    by_confirm: dict[int, list[_Pair]] = {}
    for i in range(len(outer_swings) - 2):
        pa, mid, pb = outer_swings[i], outer_swings[i + 1], outer_swings[i + 2]
        if pa.kind is pool_kind and mid.kind is mid_kind and pb.kind is pool_kind:
            by_confirm.setdefault(pb.confirm_index, []).append(_Pair(pa, mid, pb))
    return by_confirm


def plan_signals(frame: DataFrame, params: Mapping[str, float]) -> SignalFrame:
    """纯函数生成入场信号与 `STATIC` 屏障；多空跟踪器独立推进，同根冲突整根放弃。"""
    spec = SweepChochSpec.from_params(params)
    open_arr = np.asarray(frame["open"], dtype=np.float64)
    high_arr = np.asarray(frame["high"], dtype=np.float64)
    low_arr = np.asarray(frame["low"], dtype=np.float64)
    close_arr = np.asarray(frame["close"], dtype=np.float64)
    n = int(close_arr.shape[0])
    if n == 0:
        return SignalFrame.empty(0)
    if not (open_arr.shape == high_arr.shape == low_arr.shape == (n,)):
        raise ValueError("open/high/low/close 长度必须一致")

    atr = atr_series(high_arr, low_arr, close_arr, spec.atr_period)
    rsi = rsi_series(close_arr, spec.rsi_period)
    outer = detect_price_zigzag(
        high_arr, low_arr, close_arr, atr, spec=PriceZigzagSpec(k=spec.zigzag_k)
    )
    inner = detect_price_zigzag(
        high_arr, low_arr, close_arr, atr, spec=PriceZigzagSpec(k=spec.inner_k)
    )
    # select_zone 只查询距形成根不超过 fvg_bars 根的 FVG；max_age_bars 取严格大于 fvg_bars 的值即可
    # 保证在该查询窗内 expires_index 完全等同于按收盘失效计算的原始有效期，同时避免无用扫描
    fvgs = detect_fvgs(
        high_arr, low_arr, close_arr, atr,
        min_gap_atr=spec.min_gap_atr,
        max_age_bars=max(1, spec.fvg_bars) + 1,
    )
    data = _MarketData(open_arr, high_arr, low_arr, close_arr, atr, rsi, outer, inner, fvgs)

    want_long = spec.direction_mode in (0, 1)
    want_short = spec.direction_mode in (0, 2)
    long_tracker = _Tracker(1, spec)
    short_tracker = _Tracker(-1, spec)
    pairs_long = _build_pairs(outer, 1) if want_long else {}
    pairs_short = _build_pairs(outer, -1) if want_short else {}

    entry_long = np.zeros(n, dtype=np.bool_)
    entry_short = np.zeros(n, dtype=np.bool_)
    stop = np.full(n, np.nan, dtype=np.float64)
    target = np.full(n, np.nan, dtype=np.float64)
    deadline = np.full(n, -1, dtype=np.int64)

    for t in range(n):
        long_entry: _Entry | None = None
        short_entry: _Entry | None = None
        if want_long:
            for pair in pairs_long.get(t, ()):
                long_tracker.observe_pair(pair)
            long_entry = long_tracker.step(t, data)
        if want_short:
            for pair in pairs_short.get(t, ()):
                short_tracker.observe_pair(pair)
            short_entry = short_tracker.step(t, data)

        if long_entry is not None and short_entry is not None:
            continue
        event = long_entry if long_entry is not None else short_entry
        if event is None:
            continue
        if event.direction > 0:
            entry_long[t] = True
        else:
            entry_short[t] = True
        stop[t] = event.stop
        target[t] = event.target
        deadline[t] = event.deadline

    return SignalFrame(
        entry_long=entry_long,
        entry_short=entry_short,
        exit_long=np.zeros(n, dtype=np.bool_),
        exit_short=np.zeros(n, dtype=np.bool_),
        barriers=Barriers(stop=stop, target=target, deadline=deadline),
        position=PositionPolicy.SINGLE,
        frame_end=FrameEnd.DROP,
        cooldown_bars=spec.cooldown_bars,
    )


class SmcZigzagSweepChochStrategy:
    """策略注册表对象；参数与字段含义见 `ParamSpec` 与 `.memory/94-strategy-smc-zigzag-sweep-choch.md`。"""

    id: str = "smc_zigzag_sweep_choch"
    name: str = "SMC ZigZag 扫损 CHoCH 回踩"
    description: str = (
        "外层价格 ZigZag 匹配等高/低点流动性池，扫盘后跌破/升破冲刺前最后内层折点形成 CHoCH，"
        "回踩被跌破/升破的折点位（支撑阻力转换）或 FVG/订单块回踩区顺势入场；"
        "可选 RSI 背离与 50 中轴过滤，结构止损、池/2R/3R 目标。"
    )
    version: str = "1.1.0"
    family: str = "strategy-smc-zigzag-sweep-choch"
    hypothesis_id: str = "SMC_ZIGZAG_SWEEP_CHOCH"
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    intervals: tuple[str, ...] = SUPPORTED_INTERVALS
    params: tuple[ParamSpec, ...] = _PARAMS
    requires_htf: bool = False
    htf_minutes: int = 240
    exit_mode: ExitMode = ExitMode.STATIC

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        del htf
        return plan_signals(frame, params)
