"""L4.7 撮合引擎：唯一一份持仓状态机。

逐根收盘处理，顺序固定：

1. 已持仓：按上一根推进移动止损（结构下限与 R 追踪，均只收紧）→ 先判止损 →
   再判止盈（同根双触按止损）→ 到期根按收盘超时。
2. 剩余持仓：收到本方向 `exit_*` 时按收盘平仓；`exit_requires_profit=True`
   时只有在该方向处于毛浮盈（收盘价优于入场价）时才平仓，浮亏/打平忽略。
3. 限价成交：`LimitFills` 中标记的根按限价开仓（成交根必须空仓，且该根
   low/high 必须触及限价）；成交根本身不判屏障。
4. 空仓/可加仓：按 `entry_*` 在当根收盘开仓（入场根本身不判屏障）；若该方向
   仍在 `cooldown_bars` 冷却窗口内则忽略。

两种持仓模型：

- `SINGLE`：单仓翻转，反向入场在同一根先平旧仓再开新仓，同向重复入场忽略。
- `INDEPENDENT`：每笔入场独立持仓，各自带止损/止盈/到期根，允许并发与重叠；
  `SignalFrame.max_concurrent > 0` 时最多同时持有该笔数，屏障先于入场处理，
  当根释放的名额可被同一根收盘的新入场使用。

逐层加仓（`SignalFrame.pyramid` 非空）时，引擎独占一轮内的方向、层数、最后成交价
与已实现盈亏：首层/加仓按 `PyramidPlan` 名义开仓，同向候选按 `price_mode` 过滤
（任意 / 更有利 / 更不利），`max_layers` 可按累计开仓（`total`）或同时持有
（`concurrent`）计数；每层可按 `stop_pct` 与 `take_profit_pct` 设置固定价格
止损/止盈，反向候选忽略；本轮已实现 + 在场合计扣成本净盈亏在收盘 ≥ `target_net`
或 ≤ -`max_loss_net` 时全平；全部层离场后重置，下一次候选重新按首层开仓。

帧末仍有持仓：`DROP` 只丢弃已实现统计但仍返回 `open_positions` 供图表显示；
`MARK_OPEN` 额外按最后收盘结算并标记 `ExitKind.OPEN`。

记账同时给两种口径：

- 百分比：`gross = direction*(exit/entry - 1)`，`net = gross - 2*(fee+slippage)`；
- R 倍数：`risk = direction*(entry - stop)`，`r_net = r_gross - cost*entry/risk`（无止损时为空）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from ..instruments import Instrument
from .contracts import (
    DEFAULT_COST,
    BacktestOutcome,
    Barriers,
    CostModel,
    ExitKind,
    FrameEnd,
    LayerSlotMode,
    LimitFills,
    OpenPosition,
    PositionPolicy,
    PyramidPlan,
    SignalFrame,
    StrategyTrade,
    frame_close,
    frame_high,
    frame_low,
    frame_times,
)

_LONG = 1
_SHORT = -1


class _Open:
    """引擎内部的持仓；`stop/target` 为 NaN 表示没有该屏障。"""

    __slots__ = (
        "best",
        "deadline",
        "direction",
        "entry_index",
        "entry_price",
        "initial_stop",
        "notional",
        "stop",
        "target",
    )

    def __init__(
        self,
        direction: int,
        entry_index: int,
        entry_price: float,
        stop: float,
        target: float,
        deadline: int,
        notional: float,
    ) -> None:
        self.direction = direction
        self.entry_index = entry_index
        self.entry_price = entry_price
        self.stop = stop
        self.initial_stop = stop
        self.target = target
        self.deadline = deadline
        self.notional = notional
        self.best = entry_price


@dataclass(slots=True)
class _PyramidState:
    """引擎内部的逐层加仓状态；只在 PyramidPlan 非空时使用。"""

    direction: int = 0
    layers: int = 0
    last_price: float = float("nan")
    realized: float = 0.0

    def reset(self) -> None:
        self.direction = 0
        self.layers = 0
        self.last_price = float("nan")
        self.realized = 0.0


_Finish = Callable[[_Open, int, float, ExitKind], None]


def run_backtest(
    frame: DataFrame,
    signals: SignalFrame,
    instrument: Instrument,
    *,
    cost: CostModel = DEFAULT_COST,
) -> BacktestOutcome:
    """把信号序列翻译成已平仓成交与帧末未平仓持仓。

    Raises
    ------
    ValueError
        信号长度与行情不一致、同根同时触发多空入场、或屏障方向与入场方向矛盾。
    """
    if len(frame) != signals.length:
        raise ValueError(f"信号长度 {signals.length} 与行情长度 {len(frame)} 不一致")

    times = frame_times(frame)
    close = frame_close(frame)
    high = frame_high(frame)
    low = frame_low(frame)
    n = len(close)
    barriers = signals.barriers or Barriers.empty(n)
    round_trip = cost.round_trip

    pyramid = signals.pyramid
    pyramid_state = _PyramidState()

    trades: list[StrategyTrade] = []
    open_positions: list[_Open] = []
    last_exit: dict[int, int] = {}

    def finish(position: _Open, exit_index: int, exit_price: float, kind: ExitKind) -> None:
        last_exit[position.direction] = exit_index
        trade = _make_trade(
            instrument,
            position,
            exit_index,
            exit_price,
            kind,
            times,
            close,
            high,
            low,
            round_trip,
        )
        trades.append(trade)
        if pyramid is not None:
            pyramid_state.realized += trade.pnl

    for i in range(n):
        long_in = bool(signals.entry_long[i])
        short_in = bool(signals.entry_short[i])
        if long_in and short_in:
            raise ValueError(f"第 {i} 根同时触发多空入场信号，策略输出非法")

        # 1) 屏障与到期：只在入场根之后判定
        still_open: list[_Open] = []
        for position in open_positions:
            if position.entry_index >= i:
                still_open.append(position)
                continue
            if pyramid is None:
                _advance_stop(position, i - 1, high, low, barriers)
            hit = _barrier_exit(position, i, high, low, close)
            if hit is None:
                still_open.append(position)
            else:
                kind, exit_index, exit_price = hit
                finish(position, exit_index, exit_price, kind)
        open_positions = still_open

        if pyramid is not None and not open_positions:
            pyramid_state.reset()

        # 2) 显式出场信号：平掉对应方向的全部持仓
        if signals.exit_long[i] and any(p.direction > 0 for p in open_positions):
            _close_direction(
                open_positions,
                _LONG,
                i,
                close[i],
                ExitKind.SIGNAL,
                finish,
                require_profit=signals.exit_requires_profit,
            )
        if signals.exit_short[i] and any(p.direction < 0 for p in open_positions):
            _close_direction(
                open_positions,
                _SHORT,
                i,
                close[i],
                ExitKind.SIGNAL,
                finish,
                require_profit=signals.exit_requires_profit,
            )

        if pyramid is not None and not open_positions:
            pyramid_state.reset()

        # 3) 逐层加仓的组合目标：收盘确认，计入已实现盈亏与往返成本
        basket_closed = False
        if pyramid is not None and open_positions:
            total = _pyramid_basket_pnl(
                pyramid_state.realized, open_positions, float(close[i]), round_trip
            )
            kind = _pyramid_exit_kind(pyramid, total)
            if kind is not None:
                _close_all(open_positions, i, float(close[i]), kind, finish)
                pyramid_state.reset()
                basket_closed = True

        # 4) 限价首触成交：成交根必须空仓，价格必须被该根 low/high 触及
        _fill_limits(
            open_positions,
            signals.limits,
            i,
            low,
            high,
            barriers,
            signals.position,
            finish,
            cooldown_bars=signals.cooldown_bars,
            max_concurrent=signals.max_concurrent,
            last_exit=last_exit,
        )

        # 5) 市价入场
        if long_in:
            if pyramid is None:
                _enter(
                    open_positions, _LONG, i, close[i], barriers, signals.position, finish,
                    cooldown_bars=signals.cooldown_bars,
                    max_concurrent=signals.max_concurrent,
                    last_exit=last_exit,
                )
            elif not basket_closed:
                _enter_pyramid(
                    open_positions, _LONG, i, float(close[i]), pyramid, pyramid_state
                )
        elif short_in:
            if pyramid is None:
                _enter(
                    open_positions, _SHORT, i, close[i], barriers, signals.position, finish,
                    cooldown_bars=signals.cooldown_bars,
                    max_concurrent=signals.max_concurrent,
                    last_exit=last_exit,
                )
            elif not basket_closed:
                _enter_pyramid(
                    open_positions, _SHORT, i, float(close[i]), pyramid, pyramid_state
                )

    last = n - 1
    open_at_end = tuple(
        _make_open_position(
            instrument, position, last, times, close, high, low, round_trip
        )
        for position in open_positions
    )
    if signals.frame_end is FrameEnd.MARK_OPEN:
        for position in open_positions:
            finish(position, last, float(close[last]), ExitKind.OPEN)

    return BacktestOutcome(trades=tuple(trades), open_positions=open_at_end)


def _advance_stop(
    position: _Open,
    previous: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    barriers: Barriers,
) -> None:
    """用上一根已知的信息推进止损；入场根本身不计入浮盈。

    结构下限（`trail_stop`）与 R 追踪都只收紧，不放松。
    """
    if previous <= position.entry_index:
        return

    if barriers.trail_stop is not None:
        level = float(barriers.trail_stop[previous])
        if np.isfinite(level):
            if position.direction > 0:
                position.stop = max(position.stop, level)
            else:
                position.stop = min(position.stop, level)

    trail = barriers.trail
    if trail is None:
        return
    risk = abs(position.entry_price - position.initial_stop)
    if not np.isfinite(risk) or risk <= 0.0:
        return

    if position.direction > 0:
        position.best = max(position.best, float(high[previous]))
        progress = (position.best - position.entry_price) / risk
    else:
        position.best = min(position.best, float(low[previous]))
        progress = (position.entry_price - position.best) / risk
    if progress < trail.breakeven_r:
        return

    if position.direction > 0:
        position.stop = max(position.stop, position.entry_price)
        if trail.trail_r is not None:
            position.stop = max(position.stop, position.best - trail.trail_r * risk)
    else:
        position.stop = min(position.stop, position.entry_price)
        if trail.trail_r is not None:
            position.stop = min(position.stop, position.best + trail.trail_r * risk)


def _barrier_exit(
    position: _Open,
    i: int,
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
) -> tuple[ExitKind, int, float] | None:
    """当根是否有出场；止损优先于止盈，到期根在两者之后按收盘平。"""
    if position.direction > 0:
        if np.isfinite(position.stop) and low[i] <= position.stop:
            return ExitKind.STOP, i, position.stop
        if np.isfinite(position.target) and high[i] >= position.target:
            return ExitKind.TARGET, i, position.target
    else:
        if np.isfinite(position.stop) and high[i] >= position.stop:
            return ExitKind.STOP, i, position.stop
        if np.isfinite(position.target) and low[i] <= position.target:
            return ExitKind.TARGET, i, position.target
    if position.deadline >= 0 and i >= position.deadline:
        return ExitKind.TIMEOUT, i, float(close[i])
    return None


def _close_direction(
    open_positions: list[_Open],
    direction: int,
    exit_index: int,
    exit_price: float,
    kind: ExitKind,
    finish: _Finish,
    *,
    require_profit: bool = False,
) -> None:
    keeper: list[_Open] = []
    for position in open_positions:
        if position.direction != direction:
            keeper.append(position)
            continue
        if require_profit and not _in_profit(position, exit_price):
            keeper.append(position)
            continue
        finish(position, exit_index, exit_price, kind)
    open_positions[:] = keeper


def _in_profit(position: _Open, price: float) -> bool:
    """按退出价判断毛浮盈；打平视为非浮盈。"""
    if position.direction > 0:
        return price > position.entry_price
    return price < position.entry_price


def _close_all(
    open_positions: list[_Open],
    exit_index: int,
    exit_price: float,
    kind: ExitKind,
    finish: _Finish,
) -> None:
    """收盘一次平掉全部层。"""
    for position in open_positions:
        finish(position, exit_index, exit_price, kind)
    open_positions.clear()


def _pyramid_basket_pnl(
    realized: float,
    open_positions: list[_Open],
    price: float,
    round_trip: float,
) -> float:
    """本轮已实现 + 在场按收盘估值的合计净盈亏（U）。"""
    total = realized
    for position in open_positions:
        gross = position.direction * (price / position.entry_price - 1.0)
        total += position.notional * (gross - round_trip)
    return total


def _pyramid_exit_kind(plan: PyramidPlan, total: float) -> ExitKind | None:
    """组合净盈亏是否触发止盈或止损。"""
    if plan.target_net is not None and total >= plan.target_net:
        return ExitKind.TARGET
    if plan.max_loss_net is not None and total <= -plan.max_loss_net:
        return ExitKind.STOP
    return None


def _enter_pyramid(
    open_positions: list[_Open],
    direction: int,
    index: int,
    price: float,
    plan: PyramidPlan,
    state: _PyramidState,
) -> None:
    """按 `PyramidPlan` 开首层或加仓；反向候选直接忽略。"""
    if state.direction == 0:
        notional = plan.first_notional
    elif direction != state.direction:
        return
    else:
        active = (
            len(open_positions)
            if plan.slot_mode is LayerSlotMode.CONCURRENT
            else state.layers
        )
        if active >= plan.max_layers:
            return
        if not plan.allows_add(direction, price, state.last_price):
            return
        notional = plan.add_notional

    stop = plan.stop_for(direction, price)
    target = plan.target_for(direction, price)
    open_positions.append(
        _Open(direction, index, price, stop, target, -1, notional)
    )
    state.direction = direction
    state.layers += 1
    state.last_price = price


def _fill_limits(
    open_positions: list[_Open],
    limits: LimitFills | None,
    index: int,
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    barriers: Barriers,
    policy: PositionPolicy,
    finish: _Finish,
    *,
    cooldown_bars: int,
    max_concurrent: int,
    last_exit: dict[int, int],
) -> None:
    """处理首触限价成交：成交根必须空仓，且价格必须被该根 low/high 触及。

    成交价固定为限价，不读 open、不模拟跳空改善。信号与成交事件的互斥已在
    `SignalFrame` 构造时校验；这里只校验仓位与几何。
    """
    if limits is None:
        return

    if bool(limits.long[index]):
        price = float(limits.long_price[index])
        if open_positions:
            raise ValueError(f"第 {index} 根 long 限价成交要求空仓")
        if low[index] > price:
            raise ValueError(f"第 {index} 根 long 限价成交未被最低价触及")
        _enter(
            open_positions,
            _LONG,
            index,
            price,
            barriers,
            policy,
            finish,
            cooldown_bars=cooldown_bars,
            max_concurrent=max_concurrent,
            last_exit=last_exit,
        )

    if bool(limits.short[index]):
        price = float(limits.short_price[index])
        if open_positions:
            raise ValueError(f"第 {index} 根 short 限价成交要求空仓")
        if high[index] < price:
            raise ValueError(f"第 {index} 根 short 限价成交未被最高价触及")
        _enter(
            open_positions,
            _SHORT,
            index,
            price,
            barriers,
            policy,
            finish,
            cooldown_bars=cooldown_bars,
            max_concurrent=max_concurrent,
            last_exit=last_exit,
        )


def _enter(
    open_positions: list[_Open],
    direction: int,
    index: int,
    price: float,
    barriers: Barriers,
    policy: PositionPolicy,
    finish: _Finish,
    *,
    cooldown_bars: int,
    max_concurrent: int,
    last_exit: dict[int, int],
) -> None:
    if cooldown_bars > 0:
        last = last_exit.get(direction)
        if last is not None and index < last + cooldown_bars:
            return
    if (
        policy is PositionPolicy.INDEPENDENT
        and max_concurrent > 0
        and len(open_positions) >= max_concurrent
    ):
        return

    stop = float(barriers.stop[index])
    target = float(barriers.target[index])
    deadline = int(barriers.deadline[index])
    _validate_barriers(direction, price, stop, target, index)

    if policy is PositionPolicy.SINGLE and open_positions:
        existing = open_positions[0]
        if existing.direction == direction:
            return
        finish(existing, index, price, ExitKind.REVERSE)
        open_positions.clear()
    open_positions.append(_Open(direction, index, price, stop, target, deadline, 1.0))


def _validate_barriers(
    direction: int, price: float, stop: float, target: float, index: int
) -> None:
    if np.isfinite(stop):
        if direction > 0 and stop >= price:
            raise ValueError(f"第 {index} 根多头止损必须在入场价下方")
        if direction < 0 and stop <= price:
            raise ValueError(f"第 {index} 根空头止损必须在入场价上方")
    if np.isfinite(target):
        if direction > 0 and target <= price:
            raise ValueError(f"第 {index} 根多头止盈必须在入场价上方")
        if direction < 0 and target >= price:
            raise ValueError(f"第 {index} 根空头止盈必须在入场价下方")


def _make_open_position(
    instrument: Instrument,
    position: _Open,
    last_index: int,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    round_trip: float,
) -> OpenPosition:
    entry_price = position.entry_price
    last_price = float(close[last_index])
    gross = position.direction * (last_price / entry_price - 1.0)
    window_high = float(high[position.entry_index : last_index + 1].max())
    window_low = float(low[position.entry_index : last_index + 1].min())
    if position.direction > 0:
        mfe = (window_high - entry_price) / entry_price
        mae = (window_low - entry_price) / entry_price
    else:
        mfe = (entry_price - window_low) / entry_price
        mae = (entry_price - window_high) / entry_price

    return OpenPosition(
        symbol=instrument.symbol,
        market=instrument.market,
        direction=position.direction,
        entry_index=position.entry_index,
        entry_time=int(times[position.entry_index]),
        entry_price=entry_price,
        last_index=last_index,
        last_time=int(times[last_index]),
        last_price=last_price,
        bars=last_index - position.entry_index,
        mfe=mfe,
        mae=mae,
        net=gross - round_trip,
    )


def _make_trade(
    instrument: Instrument,
    position: _Open,
    exit_index: int,
    exit_price: float,
    kind: ExitKind,
    times: NDArray[np.int64],
    close: NDArray[np.float64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    round_trip: float,
) -> StrategyTrade:
    entry_price = position.entry_price
    direction = position.direction
    gross = direction * (exit_price / entry_price - 1.0)
    window_high = float(high[position.entry_index : exit_index + 1].max())
    window_low = float(low[position.entry_index : exit_index + 1].min())
    if direction > 0:
        mfe = (window_high - entry_price) / entry_price
        mae = (window_low - entry_price) / entry_price
    else:
        mfe = (entry_price - window_low) / entry_price
        mae = (entry_price - window_high) / entry_price

    risk: float | None = None
    r_gross: float | None = None
    r_net: float | None = None
    if np.isfinite(position.initial_stop):
        risk = direction * (entry_price - position.initial_stop)
        if risk > 0.0:
            r_gross = direction * (exit_price - entry_price) / risk
            r_net = r_gross - entry_price * round_trip / risk
        else:
            risk = None

    return StrategyTrade(
        symbol=instrument.symbol,
        market=instrument.market,
        direction=direction,
        entry_index=position.entry_index,
        exit_index=exit_index,
        entry_time=int(times[position.entry_index]),
        exit_time=int(times[exit_index]),
        entry_price=entry_price,
        exit_price=exit_price,
        bars=exit_index - position.entry_index,
        gross=gross,
        net=gross - round_trip,
        notional=position.notional,
        mfe=mfe,
        mae=mae,
        risk=risk,
        r_gross=r_gross,
        r_net=r_net,
        exit_kind=kind,
    )
