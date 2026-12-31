"""L4.10 逐根回放的会话服务：内存会话表 + 把市场视图与持仓视图拼成一帧。

本模块不做任何 I/O：行情由 `app.py` 加载后传入，错误以异常形式抛出、由端点映射状态码。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite

from pandas import DataFrame

from ..core.instruments import Instrument, Market
from ..replay import (
    ReplayAccount,
    ReplayFill,
    ReplayMode,
    ReplayPosition,
    ReplaySession,
    ReplayTrader,
)
from ..strategy import resolve_params
from ..strategy.contracts import (
    CloseAll,
    CloseLong,
    CloseShort,
    CostModel,
    ManualAction,
    OpenLong,
    OpenShort,
    SetStop,
    SetTarget,
    Strategy,
)
from .overview_schemas import snapshot_dto
from .replay_schemas import (
    ReplayAccountDTO,
    ReplayFillDTO,
    ReplayFrameResponse,
    ReplayManualAction,
    ReplayPositionDTO,
    ReplaySessionRequest,
    ReplaySessionResponse,
    ReplayStepRequest,
)


class ReplaySessionNotFound(LookupError):
    """会话不存在或已过期。"""


class ReplaySessionStore[V]:
    """线程不安全的内存会话表：按访问续期，超容量淘汰最久未访问的会话。

    服务端每个会话只被创建它的那个页面顺序调用，不需要锁。
    """

    __slots__ = ("_clock", "_entries", "_max_sessions", "_ttl")

    def __init__(
        self,
        *,
        ttl_seconds: float = 1800.0,
        max_sessions: int = 16,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._entries: dict[str, tuple[float, V]] = {}
        self._ttl = ttl_seconds
        self._max_sessions = max_sessions
        self._clock = clock if clock is not None else time.monotonic

    def put(self, key: str, value: V) -> None:
        now = self._clock()
        if key not in self._entries and len(self._entries) >= self._max_sessions:
            oldest = min(self._entries, key=lambda k: self._entries[k][0])
            del self._entries[oldest]
        self._entries[key] = (now, value)

    def get(self, key: str) -> V | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        used, value = entry
        now = self._clock()
        if now - used > self._ttl:
            del self._entries[key]
            return None
        self._entries[key] = (now, value)
        return value

    def delete(self, key: str) -> bool:
        return self._entries.pop(key, None) is not None

    def keys(self) -> list[str]:
        return list(self._entries)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(frozen=True, slots=True)
class ReplaySessionEntry:
    session: ReplaySession
    trader: ReplayTrader
    symbol: str
    market: Market
    interval: str
    mode: ReplayMode
    strategy_id: str | None
    account_notional: float


def create_session(
    store: ReplaySessionStore[ReplaySessionEntry],
    request: ReplaySessionRequest,
    *,
    instrument: Instrument,
    frame: DataFrame,
    strategy: Strategy | None,
    htf: DataFrame | None,
) -> ReplaySessionResponse:
    """创建会话；行情与策略已由调用方解析好。

    Raises
    ------
    ValueError
        模式与策略不匹配。
    """
    if (request.mode is ReplayMode.MANUAL) != (strategy is None):
        raise ValueError(
            "手动模式不能指定 strategy_id；策略模式必须指定 strategy_id"
            if request.mode is ReplayMode.MANUAL
            else "策略模式必须指定 strategy_id"
        )
    market_view = ReplaySession(
        frame, symbol=instrument.symbol, interval=request.interval
    )
    params = {} if strategy is None else resolve_params(strategy, request.params)
    unit = 1.0 if request.mode is ReplayMode.MANUAL else request.account_notional
    trader = ReplayTrader(
        frame,
        instrument,
        mode=request.mode,
        length=market_view.length,
        strategy=strategy,
        params=params,
        htf=htf,
        unit_notional=unit,
        cost=CostModel(fee=request.fee, slippage=request.slippage),
    )
    session_id = uuid.uuid4().hex[:16]
    store.put(
        session_id,
        ReplaySessionEntry(
            session=market_view,
            trader=trader,
            symbol=instrument.symbol,
            market=instrument.market,
            interval=request.interval,
            mode=request.mode,
            strategy_id=None if strategy is None else strategy.id,
            account_notional=request.account_notional,
        ),
    )
    times = market_view.times
    return ReplaySessionResponse(
        session_id=session_id,
        symbol=instrument.symbol,
        market=instrument.market,
        interval=request.interval,
        mode=request.mode,
        strategy_id=None if strategy is None else strategy.id,
        account_notional=request.account_notional,
        length=market_view.length,
        first_time=int(times[0]),
        last_time=int(times[-1]),
    )


def step(
    store: ReplaySessionStore[ReplaySessionEntry], request: ReplayStepRequest
) -> ReplayFrameResponse:
    """推进会话并返回当前帧。

    Raises
    ------
    ReplaySessionNotFound
        会话不存在或已过期。
    ValueError
        下标回退 / 越界、`index` 与 `manual` 同时给出、手动动作非法、策略模式下的手动动作、
        或已推进到最后一根。
    """
    entry = store.get(request.session_id)
    if entry is None:
        raise ReplaySessionNotFound(f"回放会话 {request.session_id} 不存在或已过期")
    if request.index is not None and request.manual:
        raise ValueError("index 与 manual 不能同时给出：按 index 推进时不应用手动动作")

    if request.index is None:
        actions = [to_manual_action(action) for action in request.manual]
        try:
            account = entry.trader.step(actions)
        except RuntimeError as exc:
            raise ValueError("回放已到最后一根，不能再前进") from exc
    else:
        account = entry.trader.step_to(request.index)

    frame = entry.session.frame(account.index)
    return ReplayFrameResponse(
        session_id=request.session_id,
        index=account.index,
        time=frame.time,
        finished=entry.trader.finished,
        snapshot=snapshot_dto(frame.snapshot),
        account=_account_dto(account),
    )


def delete_session(store: ReplaySessionStore[ReplaySessionEntry], session_id: str) -> bool:
    """删除会话；返回它是否存在过。"""
    return store.delete(session_id)


def to_manual_action(action: ReplayManualAction) -> ManualAction:
    """API 手动动作 → 引擎手动动作。

    Raises
    ------
    ValueError
        动作缺字段或带了不该带的字段。
    """
    kind = action.type
    provided = action.model_fields_set
    if kind in ("open_long", "open_short"):
        _forbid(provided, kind, {"price"}, {"notional"})
        if action.notional is None or not isfinite(action.notional) or action.notional <= 0.0:
            raise ValueError(f"{kind} 需要正数 notional（U）")
        opener = OpenLong if kind == "open_long" else OpenShort
        return opener(notional=action.notional, stop=action.stop, target=action.target)
    if kind in ("close_long", "close_short", "close_all"):
        _forbid(provided, kind, {"notional", "stop", "target", "price"}, set())
        closer = {"close_long": CloseLong, "close_short": CloseShort, "close_all": CloseAll}[kind]
        return closer()
    if "price" not in provided:
        raise ValueError(f"{kind} 必须显式给出 price（null 表示撤销）")
    _forbid(provided, kind, {"notional", "stop", "target"}, set())
    if action.price is not None and (not isfinite(action.price) or action.price <= 0.0):
        raise ValueError(f"{kind} 的 price 必须为正数")
    setter = SetStop if kind == "set_stop" else SetTarget
    return setter(action.price)


def _forbid(
    provided: set[str], kind: str, forbidden: set[str], required: set[str]
) -> None:
    extra = provided & forbidden - {"type"}
    if extra:
        raise ValueError(f"{kind} 不接受字段：{'、'.join(sorted(extra))}")
    missing = required - provided
    if missing:
        raise ValueError(f"{kind} 缺少字段：{'、'.join(sorted(missing))}")


def _account_dto(account: ReplayAccount) -> ReplayAccountDTO:
    return ReplayAccountDTO(
        index=account.index,
        realized=account.realized,
        unrealized=account.unrealized,
        equity=account.equity,
        positions=[_position_dto(p) for p in account.positions],
        opened=[_position_dto(p) for p in account.opened],
        closed=[_fill_dto(f) for f in account.closed],
    )


def _position_dto(position: ReplayPosition) -> ReplayPositionDTO:
    return ReplayPositionDTO(
        direction=position.direction,
        entry_index=position.entry_index,
        entry_time=position.entry_time,
        entry_price=position.entry_price,
        notional=position.notional,
        stop=position.stop,
        target=position.target,
        pnl=position.pnl,
        pnl_pct=position.pnl_pct,
    )


def _fill_dto(fill: ReplayFill) -> ReplayFillDTO:
    return ReplayFillDTO(
        direction=fill.direction,
        entry_index=fill.entry_index,
        entry_time=fill.entry_time,
        exit_index=fill.exit_index,
        exit_time=fill.exit_time,
        entry_price=fill.entry_price,
        exit_price=fill.exit_price,
        pnl=fill.pnl,
        exit_kind=fill.exit_kind,
    )
