"""AI 工具网关：快照、K 线聚合、下单/撤单/平仓、决策、复盘与打工申请。

网关只做参数与状态校验、写入挂单/决策/复盘/打工请求；仓位、成交、强平、
工资结算由 tick 引擎唯一写入。所有返回值均为 JSON 兼容字典。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import cast

from ..core.intervals import interval_seconds
from ..market.market_cap import MarketCapProvider
from ..trading.enums import OrderSide, OrderType, PositionSide
from .config import ArenaConfig
from .enums import (
    AgentStatus,
    ArenaDataMode,
    ArenaExitReason,
    ArenaOrderStatus,
    DecisionAction,
    EventKind,
    LeaderboardPeriod,
    ReviewPeriod,
    WorkJob,
    WorkRequestStatus,
)
from .errors import (
    ArenaConflict,
    ArenaNotFound,
    ArenaValidationError,
)
from .models import (
    Agent,
    ArenaState,
    Decision,
    Event,
    MarketBar,
    Order,
    Position,
    Review,
    WorkRequest,
    new_decision_id,
    new_order_id,
    new_review_id,
    new_work_request_id,
)
from .serialize import jsonable
from .service import ArenaService, work_view
from .store import ArenaStore

__all__ = ["ArenaToolGateway"]

_KLINES_INTERVALS: frozenset[str] = frozenset(
    {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"}
)
_EPSILON = 1e-9
_REVIEW_PERIODS: dict[ReviewPeriod, LeaderboardPeriod] = {
    ReviewPeriod.DAY: LeaderboardPeriod.DAY,
    ReviewPeriod.WEEK: LeaderboardPeriod.WEEK,
}
_PERIOD_LABELS: dict[ReviewPeriod, str] = {
    ReviewPeriod.DAY: "日度",
    ReviewPeriod.WEEK: "周度",
}


class ArenaToolGateway:
    """工具网关；HTTP 端点与 AI Worker 本地测试共用。"""

    def __init__(
        self,
        store: ArenaStore,
        config: ArenaConfig | None = None,
        *,
        market_cap_provider: MarketCapProvider | None = None,
    ) -> None:
        self._store = store
        self._config = config if config is not None else ArenaConfig()
        self._market_cap_provider = market_cap_provider

    # ---------- 只读工具 ----------

    def snapshot(self, agent_id: str) -> dict[str, object]:
        state = self._require_live_state()
        agent = self._require_agent(agent_id)
        world_time = state.world_time
        positions = self._store.list_positions(agent_id)
        orders = self._store.list_orders(agent_id, limit=20)
        work = self._store.get_work(agent_id)
        symbols = [self._symbol_snapshot(symbol, world_time) for symbol in self._config.symbols]
        rank = self._agent_rank(agent_id, world_time)
        pnl = agent.equity - agent.initial_balance
        pnl_pct = (
            pnl / agent.initial_balance * 100.0
            if agent.initial_balance > 0
            else 0.0
        )
        return {
            "world_time": world_time,
            "tick_seconds": self._config.tick_seconds,
            "agent": {
                "id": agent.id,
                "name": agent.name,
                "persona": agent.persona,
                "model": agent.model,
                "status": agent.status.value,
                "equity": agent.equity,
                "balance": agent.balance,
                "initial_balance": agent.initial_balance,
                "pnl": pnl,
                "pnl_pct": pnl_pct,
                "rank": rank,
            },
            "positions": [self._position_payload(position) for position in positions],
            "orders": [_as_dict(jsonable(order)) for order in orders],
            "work": None
            if work is None
            else _as_dict(jsonable(work_view(work, world_time))),
            "symbols": symbols,
            "events": [
                _as_dict(jsonable(event))
                for event in self._store.list_events(
                    limit=10, agent_id=agent_id
                )
            ],
            "snapshot_hash": self._snapshot_hash(state, agent_id),
        }

    def klines(
        self,
        symbol: str,
        interval: str = "1m",
        limit: int = 120,
    ) -> dict[str, object]:
        state = self._require_live_state()
        self._validate_symbol(symbol)
        if interval not in _KLINES_INTERVALS:
            raise ArenaValidationError(
                f"不支持的 K 线周期：{interval}；支持 1m/3m/5m/15m/30m/1h/2h/4h"
            )
        if limit < 1 or limit > 500:
            raise ArenaValidationError("limit 必须在 1–500 之间")
        step = interval_seconds(interval)
        step_minutes = step // self._config.tick_seconds
        raw_limit = limit * step_minutes + step_minutes
        raw = self._closed_bars(symbol, state.world_time, raw_limit)
        buckets: dict[int, list[MarketBar]] = {}
        for bar in raw:
            bucket = bar.ts - bar.ts % step
            if bucket + step > state.world_time:
                continue
            buckets.setdefault(bucket, []).append(bar)
        bars: list[dict[str, object]] = []
        for bucket in sorted(buckets)[-limit:]:
            group = buckets[bucket]
            bars.append(
                {
                    "time": bucket,
                    "open": group[0].open,
                    "high": max(bar.high for bar in group),
                    "low": min(bar.low for bar in group),
                    "close": group[-1].close,
                    "volume": sum(bar.volume for bar in group),
                }
            )
        return {
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
            "world_time": state.world_time,
            "bars": bars,
        }

    # ---------- 交易工具 ----------

    def place_order(
        self,
        agent_id: str,
        *,
        symbol: str,
        side: str,
        order_type: str = "market",
        quantity: float | None = None,
        notional: float | None = None,
        price: float | None = None,
        leverage: float = 1.0,
        reduce_only: bool = False,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        reason: str = "",
    ) -> dict[str, object]:
        state = self._require_live_state()
        agent = self._require_agent(agent_id)
        if agent.status in (AgentStatus.WORKING, AgentStatus.BANKRUPT):
            raise ArenaConflict("打工或破产状态禁止下单")
        self._validate_symbol(symbol)
        try:
            order_side = OrderSide(side)
            kind = OrderType(order_type)
        except ValueError as exc:
            raise ArenaValidationError(
                f"非法的方向或订单类型：{side}/{order_type}"
            ) from exc
        if leverage < 1.0 or leverage > self._config.max_leverage + _EPSILON:
            raise ArenaValidationError(
                f"杠杆必须在 1–{self._config.max_leverage:g}x 之间"
            )
        bar = self._latest_closed_bar(symbol, state.world_time)
        if bar is None:
            raise ArenaNotFound(f"暂无 {symbol} 行情")
        if kind is OrderType.LIMIT:
            if price is None or price <= 0:
                raise ArenaValidationError("限价单必须提供大于 0 的 price")
            reference_price = price
        else:
            reference_price = bar.close
        resolved_quantity = self._resolve_quantity(
            quantity, notional, reference_price
        )
        existing = next(
            (
                position
                for position in self._store.list_positions(agent_id)
                if position.symbol == symbol
            ),
            None,
        )
        if reduce_only:
            if existing is None:
                raise ArenaValidationError("无持仓可平")
            if stop_loss is not None or take_profit is not None:
                raise ArenaValidationError("平仓单不支持止盈止损")
            position_side = existing.side
            if order_side is not existing.side.close_side():
                raise ArenaValidationError("平仓买卖方向错误")
            if resolved_quantity > existing.quantity + _EPSILON:
                raise ArenaValidationError("平仓数量超过持仓")
            leverage = existing.leverage
        else:
            position_side = (
                PositionSide.LONG
                if order_side is OrderSide.BUY
                else PositionSide.SHORT
            )
            if existing is not None:
                if existing.side is not position_side:
                    raise ArenaConflict("存在反向持仓，请先平仓")
                if abs(existing.leverage - leverage) > _EPSILON:
                    raise ArenaValidationError("加仓杠杆需与现有持仓一致")
            self._validate_protection(
                position_side,
                reference_price,
                stop_loss,
                take_profit,
            )
        order = Order(
            id=new_order_id(),
            agent_id=agent_id,
            symbol=symbol,
            side=order_side,
            position_side=position_side,
            order_type=kind,
            price=reference_price,
            quantity=resolved_quantity,
            status=ArenaOrderStatus.OPEN,
            reduce_only=reduce_only,
            created_at=state.world_time,
            filled_at=None,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reason=reason
            if reason
            else ("manual" if reduce_only else ""),
            leverage=leverage,
        )
        self._store.insert_order(order)
        return _as_dict(jsonable(order))

    def cancel_order(self, agent_id: str, order_id: str) -> dict[str, object]:
        self._require_live_state()
        self._require_agent(agent_id)
        order = self._store.get_order(order_id)
        if order is None or order.agent_id != agent_id:
            raise ArenaNotFound(f"订单不存在：{order_id}")
        if order.status is not ArenaOrderStatus.OPEN:
            raise ArenaConflict("只能撤销未成交挂单")
        updated = replace(order, status=ArenaOrderStatus.CANCELED, reason="AI 撤单")
        self._store.update_order(updated)
        return _as_dict(jsonable(updated))

    def close_position(
        self,
        agent_id: str,
        *,
        symbol: str,
        quantity: float | None = None,
        reason: str = "manual",
    ) -> dict[str, object]:
        state = self._require_live_state()
        agent = self._require_agent(agent_id)
        if agent.status in (AgentStatus.WORKING, AgentStatus.BANKRUPT):
            raise ArenaConflict("打工或破产状态禁止平仓")
        self._validate_symbol(symbol)
        position = next(
            (
                item
                for item in self._store.list_positions(agent_id)
                if item.symbol == symbol
            ),
            None,
        )
        if position is None:
            raise ArenaNotFound(f"{agent_id} 无 {symbol} 持仓")
        close_quantity = position.quantity if quantity is None else quantity
        if close_quantity <= 0 or close_quantity > position.quantity + _EPSILON:
            raise ArenaValidationError("平仓数量必须在 (0, 持仓数量] 内")
        bar = self._latest_closed_bar(symbol, state.world_time)
        if bar is None:
            raise ArenaNotFound(f"暂无 {symbol} 行情")
        exit_reason = (
            reason
            if reason in {item.value for item in ArenaExitReason}
            else ArenaExitReason.MANUAL.value
        )
        order = Order(
            id=new_order_id(),
            agent_id=agent_id,
            symbol=symbol,
            side=position.side.close_side(),
            position_side=position.side,
            order_type=OrderType.MARKET,
            price=bar.close,
            quantity=close_quantity,
            status=ArenaOrderStatus.OPEN,
            reduce_only=True,
            created_at=state.world_time,
            filled_at=None,
            reason=exit_reason,
            leverage=position.leverage,
        )
        self._store.insert_order(order)
        return _as_dict(jsonable(order))

    # ---------- 决策、复盘与打工 ----------

    def record_decision(
        self,
        agent_id: str,
        *,
        action: str,
        summary: str,
        reason: str,
        symbol: str | None = None,
        tool_calls: tuple[str, ...] = (),
        no_trade_reason: str | None = None,
    ) -> dict[str, object]:
        state = self._require_live_state()
        self._require_agent(agent_id)
        try:
            parsed_action = DecisionAction(action)
        except ValueError as exc:
            raise ArenaValidationError(f"非法的决策动作：{action}") from exc
        if symbol is not None:
            self._validate_symbol(symbol)
        if not summary.strip():
            raise ArenaValidationError("summary 不能为空")
        if not reason.strip():
            raise ArenaValidationError("reason 不能为空")
        decision = Decision(
            id=new_decision_id(),
            agent_id=agent_id,
            ts=state.world_time,
            action=parsed_action,
            symbol=symbol,
            summary=summary.strip(),
            reason=reason.strip(),
            snapshot_hash=self._snapshot_hash(state, agent_id),
            tool_calls=tuple(tool_calls),
            no_trade_reason=no_trade_reason,
        )
        self._store.insert_decision(decision)
        return _as_dict(jsonable(decision))

    def write_review(
        self,
        agent_id: str,
        *,
        period: str,
        title: str,
        content: str,
        tags: tuple[str, ...] = (),
    ) -> dict[str, object]:
        state = self._require_live_state()
        agent = self._require_agent(agent_id)
        try:
            parsed_period = ReviewPeriod(period)
        except ValueError as exc:
            raise ArenaValidationError(f"非法的复盘周期：{period}") from exc
        if not title.strip():
            raise ArenaValidationError("title 不能为空")
        if not content.strip():
            raise ArenaValidationError("content 不能为空")
        leaderboard_period = _REVIEW_PERIODS[parsed_period]
        result_pct: float | None = None
        for stat in self._store.list_period_stats(leaderboard_period):
            if stat.agent_id == agent_id:
                result_pct = stat.pnl_pct
                break
        review = Review(
            id=new_review_id(),
            agent_id=agent_id,
            ts=state.world_time,
            period=parsed_period,
            title=title.strip(),
            content=content.strip(),
            tags=tuple(tag for tag in tags if tag),
            result_pct=result_pct,
        )
        self._store.insert_review(review)
        self._store.insert_event(
            Event(
                ts=state.world_time,
                kind=EventKind.REVIEW,
                agent_id=agent_id,
                symbol=None,
                message=f"{agent.name} 发布{_PERIOD_LABELS[parsed_period]}复盘：{review.title}",
            )
        )
        return _as_dict(jsonable(review))

    def request_work(
        self,
        agent_id: str,
        *,
        job: str,
        duration_seconds: int,
    ) -> dict[str, object]:
        state = self._require_live_state()
        agent = self._require_agent(agent_id)
        if agent.status is not AgentStatus.BANKRUPT:
            raise ArenaConflict("只有破产后才能打工")
        try:
            parsed_job = WorkJob(job)
        except ValueError as exc:
            raise ArenaValidationError(f"非法的打工职业：{job}") from exc
        if (
            duration_seconds < self._config.min_work_seconds
            or duration_seconds > self._config.max_work_seconds
        ):
            raise ArenaValidationError(
                f"打工时长必须在 {self._config.min_work_seconds}–"
                f"{self._config.max_work_seconds} 秒之间"
            )
        request = WorkRequest(
            id=new_work_request_id(),
            agent_id=agent_id,
            job=parsed_job,
            duration_seconds=duration_seconds,
            requested_at=state.world_time,
            status=WorkRequestStatus.PENDING,
        )
        self._store.insert_work_request(request)
        return _as_dict(jsonable(request))

    # ---------- 内部辅助 ----------

    def _require_live_state(self) -> ArenaState:
        state = self._store.state()
        if state is None or state.data_mode is not ArenaDataMode.LIVE:
            raise ArenaConflict("游戏库尚未初始化为 live 模式")
        return state

    def _require_agent(self, agent_id: str) -> Agent:
        agent = self._store.get_agent(agent_id)
        if agent is None:
            raise ArenaNotFound(f"选手不存在：{agent_id}")
        return agent

    def _validate_symbol(self, symbol: str) -> None:
        if symbol not in self._config.symbols:
            raise ArenaValidationError(f"不支持的标的：{symbol}")

    def _validate_protection(
        self,
        side: PositionSide,
        reference_price: float,
        stop_loss: float | None,
        take_profit: float | None,
    ) -> None:
        if stop_loss is not None and stop_loss <= 0:
            raise ArenaValidationError("stop_loss 必须大于 0")
        if take_profit is not None and take_profit <= 0:
            raise ArenaValidationError("take_profit 必须大于 0")
        if side is PositionSide.LONG:
            if stop_loss is not None and stop_loss >= reference_price:
                raise ArenaValidationError("多单止损必须低于参考价")
            if take_profit is not None and take_profit <= reference_price:
                raise ArenaValidationError("多单止盈必须高于参考价")
        else:
            if stop_loss is not None and stop_loss <= reference_price:
                raise ArenaValidationError("空单止损必须高于参考价")
            if take_profit is not None and take_profit >= reference_price:
                raise ArenaValidationError("空单止盈必须低于参考价")

    def _resolve_quantity(
        self,
        quantity: float | None,
        notional: float | None,
        reference_price: float,
    ) -> float:
        if quantity is not None:
            if quantity <= 0:
                raise ArenaValidationError("quantity 必须大于 0")
            return quantity
        if notional is None or notional <= 0:
            raise ArenaValidationError("必须提供 quantity 或大于 0 的 notional")
        if reference_price <= 0:
            raise ArenaValidationError("参考价必须大于 0")
        return notional / reference_price

    def _closed_bars(
        self, symbol: str, world_time: int, limit: int | None = None
    ) -> list[MarketBar]:
        bars = self._store.list_bars(symbol, limit=limit)
        return [
            bar
            for bar in bars
            if bar.ts + self._config.tick_seconds <= world_time
        ]

    def _latest_closed_bar(
        self, symbol: str, world_time: int
    ) -> MarketBar | None:
        bars = self._closed_bars(symbol, world_time, limit=5)
        return bars[-1] if bars else None

    def _symbol_snapshot(
        self, symbol: str, world_time: int
    ) -> dict[str, object]:
        market_cap = (
            self._market_cap_provider(symbol)
            if self._market_cap_provider is not None
            else None
        )
        market_cap_usd = (
            None if market_cap is None else market_cap.market_cap_usd
        )
        circulating_supply = (
            None if market_cap is None else market_cap.circulating_supply
        )
        bars = self._closed_bars(symbol, world_time, limit=20)
        if not bars:
            return {
                "symbol": symbol,
                "mark_price": None,
                "market_cap_usd": market_cap_usd,
                "circulating_supply": circulating_supply,
                "bar": None,
                "change_pct_1m": None,
                "recent_closes": [],
            }
        latest = bars[-1]
        change = (
            (latest.close - latest.open) / latest.open * 100.0
            if latest.open > 0
            else 0.0
        )
        return {
            "symbol": symbol,
            "mark_price": latest.close,
            "market_cap_usd": market_cap_usd,
            "circulating_supply": circulating_supply,
            "bar": {
                "ts": latest.ts,
                "open": latest.open,
                "high": latest.high,
                "low": latest.low,
                "close": latest.close,
                "volume": latest.volume,
            },
            "change_pct_1m": change,
            "recent_closes": [bar.close for bar in bars],
        }

    def _agent_rank(self, agent_id: str, world_time: int) -> int | None:
        service = ArenaService(self._store, now_fn=lambda: world_time)
        for entry in service.leaderboard(LeaderboardPeriod.SEASON).entries:
            if entry.id == agent_id:
                return entry.rank
        return None

    def _snapshot_hash(self, state: ArenaState, agent_id: str) -> str:
        bars: dict[str, list[object]] = {}
        for symbol in self._config.symbols:
            bar = self._latest_closed_bar(symbol, state.world_time)
            if bar is not None:
                bars[symbol] = [bar.ts, bar.open, bar.high, bar.low, bar.close]
        positions = [
            [
                position.symbol,
                position.side.value,
                position.quantity,
                position.entry_price,
                position.mark_price,
                position.stop_loss,
                position.take_profit,
            ]
            for position in self._store.list_positions(agent_id)
        ]
        orders = [
            [
                order.id,
                order.symbol,
                order.side.value,
                order.order_type.value,
                order.price,
                order.quantity,
                order.reduce_only,
            ]
            for order in self._store.list_orders(agent_id, limit=20)
            if order.status is ArenaOrderStatus.OPEN
        ]
        payload = {
            "world_time": state.world_time,
            "bars": bars,
            "positions": positions,
            "orders": orders,
        }
        raw = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def _position_payload(self, position: Position) -> dict[str, object]:
        notional = position.entry_price * position.quantity
        margin = (
            notional / position.leverage if position.leverage > 0 else 0.0
        )
        unrealized_pct = (
            position.unrealized_pnl / margin * 100.0 if margin > 0 else 0.0
        )
        liquidation_distance = (
            abs(position.mark_price - position.liquidation_price)
            / position.mark_price
            * 100.0
            if position.mark_price > 0
            else 0.0
        )
        return {
            "id": position.id,
            "symbol": position.symbol,
            "side": position.side.value,
            "leverage": position.leverage,
            "quantity": position.quantity,
            "entry_price": position.entry_price,
            "mark_price": position.mark_price,
            "liquidation_price": position.liquidation_price,
            "notional": notional,
            "margin": margin,
            "unrealized_pnl": position.unrealized_pnl,
            "unrealized_pct": unrealized_pct,
            "liquidation_distance_pct": liquidation_distance,
            "stop_loss": position.stop_loss,
            "take_profit": position.take_profit,
            "opened_at": position.opened_at,
        }


def _as_dict(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    raise TypeError(f"期望字典结果，实际 {type(value).__name__}")
