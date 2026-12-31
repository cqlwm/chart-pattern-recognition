"""L4.7 策略回测的契约：参数、信号、成交与成本。

策略是**向量化的**：`signals(frame, params)` 只返回四个布尔数组，不持有仓位、不做撮合。
持仓状态机只存在于 `engine.py` 一份实现，新增策略不需要复制交易逻辑。

口径见 `.memory/04-evaluation.md` 第二十七节。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..core.instruments import Market

ParamKind = Literal["int", "float", "bool"]


class PositionPolicy(StrEnum):
    """持仓模型：单仓翻转 / 每笔独立并发。"""

    SINGLE = "single"
    INDEPENDENT = "independent"


class ExitMode(StrEnum):
    """离场类型：动态 / 静态 / 混合。

    - `DYNAMIC`：入场时不预设价格止损/止盈，行情条件不再支持持仓时离场；
    - `STATIC`：入场时定好止损/止盈，只等价格触发；
    - `HYBRID`：预设止损/止盈，同时按行情条件动态离场。
    """

    DYNAMIC = "dynamic"
    STATIC = "static"
    HYBRID = "hybrid"


class FrameEnd(StrEnum):
    """帧末仍有持仓时的处理：丢弃 / 按最后收盘结算。"""

    DROP = "drop"
    MARK_OPEN = "mark_open"


class ExitKind(StrEnum):
    """出场原因。"""

    SIGNAL = "signal"
    MANUAL = "manual"
    REVERSE = "reverse"
    STOP = "stop"
    TARGET = "target"
    TIMEOUT = "timeout"
    OPEN = "open"


class PathShape(StrEnum):
    """单笔路径形态：最大有利/不利极值的先后关系。"""

    FAVORABLE_FIRST = "favorable_first"
    ADVERSE_FIRST = "adverse_first"
    SAME_BAR = "same_bar"
    FAVORABLE_ONLY = "favorable_only"
    ADVERSE_ONLY = "adverse_only"
    FLAT = "flat"


class PathUnit(StrEnum):
    """路径聚合的计量单位：有止损用 R，无止损退回入场价百分比。"""

    R = "r"
    PCT = "pct"


class Lifecycle(StrEnum):
    """策略生命周期：退休后不再参与研究台排序。"""

    ACTIVE = "active"
    RETIRED = "retired"

_COLUMN_TIME = "time"
_COLUMN_CLOSE = "close"
_COLUMN_HIGH = "high"
_COLUMN_LOW = "low"


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """一个数值参数的定义；bool 用 0/1 表示，保证可写进台账。"""

    name: str
    label: str
    kind: ParamKind
    default: float
    min: float
    max: float
    step: float = 1.0

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("参数名不能为空")
        if self.min > self.max:
            raise ValueError(f"参数 {self.name} 的 min 不能大于 max")
        if not (self.min <= self.default <= self.max):
            raise ValueError(f"参数 {self.name} 的默认值不在 [{self.min}, {self.max}] 内")


@dataclass(frozen=True, slots=True)
class CostModel:
    """单边成本；往返 = 2 × (fee + slippage)。"""

    fee: float = 0.0005
    slippage: float = 0.0002

    def __post_init__(self) -> None:
        if self.fee < 0.0 or self.slippage < 0.0:
            raise ValueError("手续费与滑点不能为负")

    @property
    def round_trip(self) -> float:
        return 2.0 * (self.fee + self.slippage)


DEFAULT_COST = CostModel()


@dataclass(frozen=True, slots=True)
class TrailingStop:
    """移动止损：浮盈达到 `breakeven_r` 倍 R 后把止损移到入场价。

    `trail_r` 非空时继续按「最有利价 − trail_r × R」追踪（空头方向相反）。
    R 以入场时的止损为基准，不随移动后的止损变化。
    """

    breakeven_r: float = 1.0
    trail_r: float | None = None

    def __post_init__(self) -> None:
        if self.breakeven_r <= 0.0:
            raise ValueError(f"breakeven_r 必须为正，实际 {self.breakeven_r}")
        if self.trail_r is not None and self.trail_r <= 0.0:
            raise ValueError(f"trail_r 必须为正，实际 {self.trail_r}")


@dataclass(frozen=True, slots=True)
class Barriers:
    """按入场根给出的止损/止盈/到期根；NaN 或 -1 表示没有。

    `deadline[i]` 是**到期根下标**：该根先判止损与逻辑离场，未触发则按收盘超时平仓；
    止盈在到期之后才判。
    `trail` 为可选的移动止损计划，None 表示止损入场后不再移动。
    `trail_stop[i]` 是第 i 根收盘可知的结构止损下限，从第 i+1 根起生效，
    只收紧不放宽；NaN 表示该根不更新。与 `trail` 可叠加。
    """

    stop: NDArray[np.float64]
    target: NDArray[np.float64]
    deadline: NDArray[np.int64]
    trail: TrailingStop | None = None
    trail_stop: NDArray[np.float64] | None = None

    def __post_init__(self) -> None:
        lengths = {len(self.stop), len(self.target), len(self.deadline)}
        if len(lengths) != 1:
            raise ValueError(f"barriers 三个数组必须等长，实际 {sorted(lengths)}")
        if self.trail_stop is not None and len(self.trail_stop) != len(self.stop):
            raise ValueError(
                f"trail_stop 长度必须与 stop 一致，实际 {len(self.trail_stop)} / {len(self.stop)}"
            )

    @classmethod
    def empty(cls, length: int) -> Barriers:
        return cls(
            stop=np.full(length, np.nan, dtype=np.float64),
            target=np.full(length, np.nan, dtype=np.float64),
            deadline=np.full(length, -1, dtype=np.int64),
        )


@dataclass(frozen=True, slots=True)
class RiskSizingPlan:
    """按可用资金风险比例反推名义与固定 R 目标，风险口径包含往返成本。

    可用资金 = `initial_capital` + 已实现平仓盈亏（U，已扣往返成本，不含浮盈亏）；
    含成本风险距离 `d = |入场价 − 止损价| + 入场价 × round_trip`；
    每笔风险金额 = 可用资金 × `risk`（小数，0.01 = 1%）；名义价值 =
    风险金额 × 入场价 ÷ d，使触发止损时净亏损恰为可用资金的 `risk`。
    设置 `reward_multiple` 时目标价距离 = `reward_multiple × d + 入场价 × round_trip`，
    使触发止盈时净利润恰为 `reward_multiple × 风险金额`；交易 R 口径以 d 为单位。
    可用资金 ≤ 0 时返回 0，由引擎跳过该次入场。
    """

    initial_capital: float
    risk: float
    reward_multiple: float | None = None

    def __post_init__(self) -> None:
        if not isfinite(self.initial_capital) or self.initial_capital <= 0.0:
            raise ValueError(
                f"initial_capital 必须为正的有限数，实际 {self.initial_capital}"
            )
        if not isfinite(self.risk) or not 0.0 < self.risk < 1.0:
            raise ValueError(f"risk 必须在 (0, 1) 内，实际 {self.risk}")
        if self.reward_multiple is not None and (
            not isfinite(self.reward_multiple) or self.reward_multiple <= 0.0
        ):
            raise ValueError(
                f"reward_multiple 必须为正的有限数，实际 {self.reward_multiple}"
            )

    def risk_distance(
        self, entry_price: float, stop: float, round_trip: float
    ) -> float:
        """含往返成本的单位风险距离（价格单位）。"""
        if not isfinite(entry_price) or entry_price <= 0.0:
            raise ValueError(f"入场价必须为正的有限数，实际 {entry_price}")
        distance = abs(entry_price - stop)
        if not isfinite(distance) or distance <= 0.0:
            raise ValueError(
                f"风险定仓需要有效的价格止损距离，入场价 {entry_price}，止损 {stop}"
            )
        if not isfinite(round_trip) or round_trip < 0.0:
            raise ValueError(f"round_trip 不能为负，实际 {round_trip}")
        return distance + entry_price * round_trip

    def notional(
        self,
        available: float,
        entry_price: float,
        stop: float,
        round_trip: float,
    ) -> float:
        """给定可用资金、入场价、止损价与往返成本，返回名义价值（U）；资金耗尽返回 0。"""
        if not isfinite(available) or available <= 0.0:
            return 0.0
        distance = self.risk_distance(entry_price, stop, round_trip)
        return available * self.risk * entry_price / distance

    def target_price(
        self,
        direction: int,
        entry_price: float,
        stop: float,
        round_trip: float,
    ) -> float:
        """按含成本风险距离给出目标价，使止盈净利润 = reward_multiple × 风险金额。"""
        if self.reward_multiple is None:
            raise ValueError("reward_multiple 未设置，无法计算目标价")
        if direction not in (-1, 1):
            raise ValueError(f"direction 只能是 +1/-1，实际 {direction}")
        distance = self.risk_distance(entry_price, stop, round_trip)
        move = self.reward_multiple * distance + entry_price * round_trip
        return entry_price + direction * move


class LayerPriceMode(StrEnum):
    """同向加仓的价格条件。"""

    ANY = "any"
    BETTER = "better"
    WORSE = "worse"


class LayerSlotMode(StrEnum):
    """`max_layers` 的计数方式：本轮累计开仓 / 本轮同时持有。"""

    TOTAL = "total"
    CONCURRENT = "concurrent"


@dataclass(frozen=True, slots=True)
class PyramidPlan:
    """逐层加仓的组合规则；一轮内只持有一个方向。

    - 首层 `first_notional`、后续每层 `add_notional`，单轮最多 `max_layers` 层；
    - `slot_mode` 决定 `max_layers` 是累计开仓上限（`total`，旧行为）还是
      同时持有上限（`concurrent`，层离场后释放名额）；
    - `price_mode` 控制同向加仓的价格条件：任意 / 更有利（多更高、空更低）/
      更不利（多更低、空更高）；
    - `stop_pct` 非空时，每层入场按该比例设置固定价格止损（多头下方、空头上方）；
    - `take_profit_pct` 非空时，每层入场按该比例设置固定价格止盈（多头上方、
      空头下方），盘中触及只平该层；
    - `target_net` 非空时，本轮已实现 + 在场合计扣往返成本净盈亏在收盘 ≥ 该值时全平；
    - `max_loss_net` 非空时，同一合计净盈亏在收盘 ≤ -该值时全平（组合止损）；
    - 全部层离场后本轮结束，下一次候选信号重新按首层名义开仓；
    - 反向候选信号在一轮内忽略。
    """

    first_notional: float
    add_notional: float
    max_layers: int
    slot_mode: LayerSlotMode = LayerSlotMode.TOTAL
    price_mode: LayerPriceMode = LayerPriceMode.BETTER
    stop_pct: float | None = None
    take_profit_pct: float | None = None
    target_net: float | None = None
    max_loss_net: float | None = None

    def __post_init__(self) -> None:
        if self.first_notional <= 0.0:
            raise ValueError(f"first_notional 必须为正，实际 {self.first_notional}")
        if self.add_notional <= 0.0:
            raise ValueError(f"add_notional 必须为正，实际 {self.add_notional}")
        if self.max_layers < 1:
            raise ValueError(f"max_layers 必须 >= 1，实际 {self.max_layers}")
        if self.stop_pct is not None and not 0.0 < self.stop_pct < 1.0:
            raise ValueError(f"stop_pct 必须在 (0, 1) 内，实际 {self.stop_pct}")
        if self.take_profit_pct is not None and not 0.0 < self.take_profit_pct < 1.0:
            raise ValueError(
                f"take_profit_pct 必须在 (0, 1) 内，实际 {self.take_profit_pct}"
            )
        if self.target_net is not None and self.target_net <= 0.0:
            raise ValueError(f"target_net 必须为正，实际 {self.target_net}")
        if self.max_loss_net is not None and self.max_loss_net <= 0.0:
            raise ValueError(f"max_loss_net 必须为正，实际 {self.max_loss_net}")

    def stop_for(self, direction: int, entry_price: float) -> float:
        """按方向给出该层的固定价格止损；未启用时返回 NaN。"""
        if self.stop_pct is None:
            return float("nan")
        return _layer_price(direction, entry_price, self.stop_pct, adverse=True)

    def target_for(self, direction: int, entry_price: float) -> float:
        """按方向给出该层的固定价格止盈；未启用时返回 NaN。"""
        if self.take_profit_pct is None:
            return float("nan")
        return _layer_price(direction, entry_price, self.take_profit_pct, adverse=False)

    def allows_add(self, direction: int, price: float, last_price: float) -> bool:
        """同向加仓是否满足价格条件；首层由引擎直接放行。"""
        if self.price_mode is LayerPriceMode.ANY:
            return True
        if not np.isfinite(last_price):
            return True
        if self.price_mode is LayerPriceMode.BETTER:
            return price > last_price if direction > 0 else price < last_price
        return price < last_price if direction > 0 else price > last_price


def _layer_price(
    direction: int, entry_price: float, pct: float, *, adverse: bool
) -> float:
    if direction > 0:
        return entry_price * (1.0 - pct) if adverse else entry_price * (1.0 + pct)
    if direction < 0:
        return entry_price * (1.0 + pct) if adverse else entry_price * (1.0 - pct)
    raise ValueError(f"direction 只能是 +1/-1，实际 {direction}")


@dataclass(frozen=True, slots=True)
class LimitFills:
    """逐根的首触成交事件，不是挂单簿。

    `long[i] = True` 表示第 i 根是某笔买单第一次触及限价的根，成交价 =
    `long_price[i]`；`short` 镜像。非成交根价格应为 NaN。

    策略负责找到首触根（价格只能由该根 low/high 触及），引擎负责校验空仓与
    触达并按限价记账。每笔挂单最多产生一个成交事件，因此不存在止盈后同一挂单
    再次成交的问题。
    """

    long: NDArray[np.bool_]
    short: NDArray[np.bool_]
    long_price: NDArray[np.float64]
    short_price: NDArray[np.float64]

    def __post_init__(self) -> None:
        lengths = {
            len(self.long),
            len(self.short),
            len(self.long_price),
            len(self.short_price),
        }
        if len(lengths) != 1:
            raise ValueError(f"限价成交四个数组必须等长，实际 {sorted(lengths)}")
        if np.any(self.long & self.short):
            raise ValueError("同一根不能同时有 long/short 限价成交")
        _validate_limit_price(self.long, self.long_price, "long")
        _validate_limit_price(self.short, self.short_price, "short")

    @property
    def length(self) -> int:
        return len(self.long)


def _validate_limit_price(
    active: NDArray[np.bool_], price: NDArray[np.float64], label: str
) -> None:
    if np.any(active & ~np.isfinite(price)):
        raise ValueError(f"{label} 限价成交根的价格必须有限")
    if np.any(active & (price <= 0.0)):
        raise ValueError(f"{label} 限价成交根的价格必须为正")


@dataclass(frozen=True, slots=True)
class SignalFrame:
    """四个等长布尔数组 + 可选的屏障计划与限价成交事件；在当根收盘即可知。

    `cooldown_bars`：某方向平仓后多少根内忽略该方向的新入场；0 表示不冷却。
    `exit_requires_profit`：为 True 时，`exit_long/exit_short` 只有在该方向持仓
    处于毛浮盈（收盘价优于入场价）时才生效；浮亏/打平时忽略并继续持有。
    `limits`：首触限价成交事件；None 表示全部按信号根收盘成交。
    `max_concurrent`：`INDEPENDENT` 下最多同时持有的总笔数；0 表示不限。屏障在
    入场前处理，因此当根止损释放的名额可被同一根收盘的新入场使用。
    `max_per_direction`：`INDEPENDENT` 下同一方向（多/空分别计数）最多同时持有的
    笔数；0 表示不限。与 `max_concurrent` 同时生效，任一达到上限即丢弃新入场。
    `pyramid`：逐层加仓计划；非 None 时由引擎独占层状态，且与 barriers /
    limits / cooldown_bars / max_concurrent / max_per_direction 互斥，
    要求 `position=independent`。
    `sizing`：按可用资金风险比例反推每笔名义的计划；非 None 时引擎按
    「初始资金 + 已实现平仓盈亏」在入场当根计算含往返成本的名义，若计划带
    `reward_multiple` 则同时按含成本风险距离给出目标价并接管 R 口径；与 pyramid
    互斥，且每个入场根必须有有效价格止损。
    """

    entry_long: NDArray[np.bool_]
    entry_short: NDArray[np.bool_]
    exit_long: NDArray[np.bool_]
    exit_short: NDArray[np.bool_]
    barriers: Barriers | None = None
    position: PositionPolicy = PositionPolicy.SINGLE
    frame_end: FrameEnd = FrameEnd.DROP
    cooldown_bars: int = 0
    exit_requires_profit: bool = False
    limits: LimitFills | None = None
    max_concurrent: int = 0
    max_per_direction: int = 0
    pyramid: PyramidPlan | None = None
    sizing: RiskSizingPlan | None = None

    def __post_init__(self) -> None:
        lengths = {
            len(self.entry_long),
            len(self.entry_short),
            len(self.exit_long),
            len(self.exit_short),
        }
        if len(lengths) != 1:
            raise ValueError(f"四个信号数组必须等长，实际 {sorted(lengths)}")
        if self.barriers is not None and self.barriers.stop.shape[0] != len(self.entry_long):
            raise ValueError("barriers 长度必须与信号数组一致")
        if self.cooldown_bars < 0:
            raise ValueError(f"cooldown_bars 不能为负，实际 {self.cooldown_bars}")
        if self.max_concurrent < 0:
            raise ValueError(f"max_concurrent 不能为负，实际 {self.max_concurrent}")
        if self.max_per_direction < 0:
            raise ValueError(
                f"max_per_direction 不能为负，实际 {self.max_per_direction}"
            )
        if self.limits is not None:
            _validate_limits(self)
        if self.sizing is not None and self.pyramid is not None:
            raise ValueError("sizing（风险定仓）与 pyramid 不能同时使用")
        if self.pyramid is not None:
            if self.barriers is not None:
                raise ValueError("pyramid 模式不接受 barriers：每层止损由 stop_pct 定义")
            if self.limits is not None:
                raise ValueError("pyramid 模式不接受限价成交（limits）")
            if self.cooldown_bars != 0:
                raise ValueError("pyramid 模式不支持 cooldown_bars")
            if self.max_concurrent != 0:
                raise ValueError(
                    "pyramid 模式不接受 max_concurrent：并发层数由 PyramidPlan.max_layers 定义"
                )
            if self.max_per_direction != 0:
                raise ValueError(
                    "pyramid 模式不接受 max_per_direction：并发层数由 PyramidPlan.max_layers 定义"
                )
            if self.position is not PositionPolicy.INDEPENDENT:
                raise ValueError("pyramid 模式要求 position=independent")

    @property
    def length(self) -> int:
        return len(self.entry_long)

    @classmethod
    def empty(cls, length: int) -> SignalFrame:
        zeros = np.zeros(length, dtype=np.bool_)
        return cls(
            entry_long=zeros.copy(),
            entry_short=zeros.copy(),
            exit_long=zeros.copy(),
            exit_short=zeros.copy(),
        )


def _validate_limits(signals: SignalFrame) -> None:
    limits = signals.limits
    if limits is None:
        return
    if limits.length != len(signals.entry_long):
        raise ValueError("limits 限价成交长度必须与信号数组一致")
    market = (
        signals.entry_long
        | signals.entry_short
        | signals.exit_long
        | signals.exit_short
    )
    if np.any(limits.long & market) or np.any(limits.short & market):
        raise ValueError("限价成交根不能同时有市价信号")


def validate_exit_mode(mode: ExitMode, signals: SignalFrame) -> None:
    """校验策略声明的离场类型与实际信号一致。

    - `DYNAMIC` 必须有 `exit_*`，且不得声明价格止损/止盈/移动止损或 `PyramidPlan`；
    - `STATIC` 不得输出 `exit_*`，每个入场根（含限价成交根）必须有价格止损或止盈，
      金字塔策略以 `stop_pct` / `take_profit_pct` 代替；
    - `HYBRID` 不额外限制。
    无入场根时跳过存在性检查，避免空语料误报。

    Raises
    ------
    ValueError
        声明与信号不符。
    """
    has_signal_exit = bool(np.any(signals.exit_long) or np.any(signals.exit_short))
    entry = signals.entry_long | signals.entry_short

    if mode is ExitMode.DYNAMIC:
        if signals.pyramid is not None:
            raise ValueError("DYNAMIC 策略不能声明 PyramidPlan（静态止损/止盈或组合目标）")
        barriers = signals.barriers
        if barriers is not None and barriers.trail is not None:
            raise ValueError("DYNAMIC 策略不能声明移动止损")
        if barriers is not None and (
            np.any(np.isfinite(barriers.stop))
            or np.any(np.isfinite(barriers.target))
            or (
                barriers.trail_stop is not None
                and np.any(np.isfinite(barriers.trail_stop))
            )
        ):
            raise ValueError("DYNAMIC 策略不能声明价格止损/止盈")
        if np.any(entry) and not has_signal_exit:
            raise ValueError("DYNAMIC 策略必须输出 exit_long/exit_short，否则永远无法离场")
        return

    if mode is ExitMode.HYBRID:
        return

    if has_signal_exit:
        raise ValueError("STATIC 策略不能输出 exit_long/exit_short，只允许屏障离场")

    if signals.pyramid is not None:
        plan = signals.pyramid
        if plan.stop_pct is None and plan.take_profit_pct is None:
            raise ValueError(
                "STATIC 金字塔策略必须声明 stop_pct 或 take_profit_pct"
            )
        return

    entry_mask = entry
    if signals.limits is not None:
        entry_mask = entry_mask | signals.limits.long | signals.limits.short
    if not np.any(entry_mask):
        return

    if signals.barriers is None:
        first = int(np.flatnonzero(entry_mask)[0])
        raise ValueError(f"STATIC 策略第 {first} 根入场缺少价格止损/止盈")
    covered = np.isfinite(signals.barriers.stop) | np.isfinite(signals.barriers.target)
    missing = entry_mask & ~covered
    if np.any(missing):
        first = int(np.flatnonzero(missing)[0])
        raise ValueError(f"STATIC 策略第 {first} 根入场缺少价格止损/止盈")


@dataclass(frozen=True, slots=True)
class StrategyTrade:
    """一笔已平仓交易；`net` 是按 `notional` 名义的小数收益。"""

    symbol: str
    market: Market
    direction: int
    entry_index: int
    exit_index: int
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    bars: int
    gross: float
    net: float
    notional: float
    mfe: float
    mae: float
    risk: float | None
    r_gross: float | None
    r_net: float | None
    exit_kind: ExitKind
    #: 持仓偏移：从入场根下一根起算、按初始风险归一；无止损时为 None。
    mfe_r: float | None = None
    mae_r: float | None = None
    bars_to_mfe: int | None = None
    bars_to_mae: int | None = None
    path_shape: PathShape = PathShape.FLAT
    #: 持仓偏移百分比：从入场根下一根起算、屏障触发侧截断到出场价。
    mfe_pct: float = 0.0
    mae_pct: float = 0.0

    @property
    def is_win(self) -> bool:
        return self.net > 0.0

    @property
    def pnl(self) -> float:
        """按名义折算的净盈亏（U）。"""
        return self.notional * self.net

    @property
    def capture(self) -> float | None:
        """净收益 / 最大顺势；没有 R 口径或 MFE 为零时为 None。"""
        if self.mfe_r is None or self.r_net is None or self.mfe_r <= 0.0:
            return None
        return self.r_net / self.mfe_r

    @property
    def giveback_r(self) -> float | None:
        """从最大顺势回吐到离场的 R；没有 R 口径时为 None。"""
        if self.mfe_r is None or self.r_net is None:
            return None
        return self.mfe_r - self.r_net


@dataclass(frozen=True, slots=True)
class OpenPosition:
    """帧末仍未平仓的持仓；只用于展示，不计入已实现统计。"""

    symbol: str
    market: Market
    direction: int
    entry_index: int
    entry_time: int
    entry_price: float
    last_index: int
    last_time: int
    last_price: float
    bars: int
    mfe: float
    mae: float
    net: float
    notional: float = 1.0
    #: 当前止损 / 止盈价（已含移动止损与手动改单），未设置为 None；只用于展示。
    stop: float | None = None
    target: float | None = None


@dataclass(frozen=True, slots=True)
class BacktestOutcome:
    """一次撮合的完整结果：已平仓成交 + 帧末未平仓持仓。"""

    trades: tuple[StrategyTrade, ...]
    open_positions: tuple[OpenPosition, ...]


class Strategy(Protocol):
    """策略协议：只产出信号，不做撮合。"""

    id: str
    name: str
    description: str
    version: str
    family: str
    hypothesis_id: str
    lifecycle: Lifecycle
    intervals: tuple[str, ...]
    params: tuple[ParamSpec, ...]
    requires_htf: bool
    exit_mode: ExitMode

    def signals(
        self,
        frame: DataFrame,
        params: Mapping[str, float],
        *,
        htf: DataFrame | None = None,
    ) -> SignalFrame:
        """给定行情与参数，返回当根可见的四个信号数组（含可选屏障）。"""
        ...


@dataclass(frozen=True, slots=True)
class OpenLong:
    """回放中手动开多；按当根收盘成交，可选同时挂止损/止盈。"""

    notional: float = 1.0
    stop: float | None = None
    target: float | None = None

    def __post_init__(self) -> None:
        _validate_notional(self.notional)


@dataclass(frozen=True, slots=True)
class OpenShort:
    """回放中手动开空；按当根收盘成交，可选同时挂止损/止盈。"""

    notional: float = 1.0
    stop: float | None = None
    target: float | None = None

    def __post_init__(self) -> None:
        _validate_notional(self.notional)


@dataclass(frozen=True, slots=True)
class CloseLong:
    """回放中手动平掉全部多头。"""


@dataclass(frozen=True, slots=True)
class CloseShort:
    """回放中手动平掉全部空头。"""


@dataclass(frozen=True, slots=True)
class CloseAll:
    """回放中手动平掉全部持仓。"""


@dataclass(frozen=True, slots=True)
class SetStop:
    """给在场持仓改止损；``None`` 表示撤销。"""

    price: float | None


@dataclass(frozen=True, slots=True)
class SetTarget:
    """给在场持仓改止盈；``None`` 表示撤销。"""

    price: float | None


ManualAction = OpenLong | OpenShort | CloseLong | CloseShort | CloseAll | SetStop | SetTarget
"""回放里用户的手动动作；全部在当根收盘生效，与策略信号同一成交口径。"""


def _validate_notional(notional: float) -> None:
    if not np.isfinite(notional) or notional <= 0.0:
        raise ValueError(f"名义必须为正的有限数，实际 {notional}")


def frame_times(frame: DataFrame) -> NDArray[np.int64]:
    return frame[_COLUMN_TIME].to_numpy(dtype=np.int64)


def frame_close(frame: DataFrame) -> NDArray[np.float64]:
    return frame[_COLUMN_CLOSE].to_numpy(dtype=np.float64)


def frame_high(frame: DataFrame) -> NDArray[np.float64]:
    return frame[_COLUMN_HIGH].to_numpy(dtype=np.float64)


def frame_low(frame: DataFrame) -> NDArray[np.float64]:
    return frame[_COLUMN_LOW].to_numpy(dtype=np.float64)
