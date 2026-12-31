"""tick 引擎：1m 已收盘 K 线驱动撮合、风控、资金费、打工、破产与统计。

引擎是 live 游戏库的唯一状态写者；AI 工具只入队挂单、决策、复盘与打工请求。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from ..trading.enums import OrderSide, OrderType, PositionSide
from .config import ArenaConfig
from .enums import (
    AgentStatus,
    ArenaDataMode,
    ArenaExitReason,
    ArenaOrderStatus,
    EventKind,
    LeaderboardPeriod,
    WorkJob,
    WorkRequestStatus,
)
from .errors import ArenaEngineError
from .models import (
    Agent,
    ArenaState,
    EquityPoint,
    Event,
    MarketBar,
    Order,
    PeriodStat,
    Position,
    Season,
    Trade,
    WorkState,
    new_trade_id,
)
from .store import ArenaStore

__all__ = ["ArenaEngine", "TickReport"]

_SIDE_LABELS: dict[PositionSide, str] = {
    PositionSide.LONG: "多",
    PositionSide.SHORT: "空",
}
_JOB_LABELS: dict[WorkJob, str] = {
    WorkJob.BRICK: "搬砖",
    WorkJob.DELIVERY: "送外卖",
    WorkJob.MINING: "挖矿",
    WorkJob.CODING: "写代码",
}
_EPSILON = 1e-9
_TRADE_EXIT_REASONS: frozenset[str] = frozenset(
    reason.value for reason in ArenaExitReason
)


@dataclass(frozen=True, slots=True)
class TickReport:
    """一次 tick 的处理摘要。"""

    tick_time: int
    filled_orders: int = 0
    rejected_orders: int = 0
    closed_trades: int = 0
    liquidations: int = 0
    bankruptcies: int = 0
    work_started: int = 0
    work_ended: int = 0


@dataclass(slots=True)
class _TickContext:
    tick_time: int
    bars: dict[str, MarketBar]
    agents: dict[str, Agent]
    positions: dict[tuple[str, str], Position]
    filled_orders: int = 0
    rejected_orders: int = 0
    closed_trades: int = 0
    liquidations: int = 0
    bankruptcies: int = 0
    work_started: int = 0
    work_ended: int = 0


class ArenaEngine:
    """tick 引擎；配置默认值与 `.memory/58-game-arena.md` 一致。"""

    def __init__(
        self,
        store: ArenaStore,
        config: ArenaConfig | None = None,
    ) -> None:
        self._store = store
        self._config = config if config is not None else ArenaConfig()

    def process_tick(
        self,
        bars: Mapping[str, MarketBar],
        funding_rates: Mapping[str, float] | None = None,
    ) -> TickReport:
        """处理一个 1m 已收盘 tick；重复/过期/非法行情直接拒绝。"""
        bar_map = self._validate_bars(bars)
        state = self._store.state()
        if state is None or state.data_mode is not ArenaDataMode.LIVE:
            raise ArenaEngineError("游戏库尚未初始化为 live 模式")
        first_bar = next(iter(bar_map.values()))
        bar_ts = first_bar.ts
        tick_time = bar_ts + self._config.tick_seconds
        if state.last_bar_time is not None and bar_ts <= state.last_bar_time:
            raise ArenaEngineError(
                f"重复或过期的 tick：bar_ts={bar_ts} <= {state.last_bar_time}"
            )
        season = self._store.season()
        if season is None:
            raise ArenaEngineError("缺少赛季信息")
        self._store.upsert_bars(list(bar_map.values()))

        ctx = _TickContext(
            tick_time=tick_time,
            bars=bar_map,
            agents={agent.id: agent for agent in self._store.list_agents()},
            positions={
                (position.agent_id, position.symbol): position
                for position in self._store.list_all_positions()
            },
        )
        self._process_work_requests(ctx)
        self._process_orders(ctx)
        self._apply_risk_exits(ctx)
        self._apply_funding(ctx, funding_rates or {})
        self._accrue_work(ctx)
        self._apply_bankruptcy(ctx)
        benchmark_start = self._finalize_agents(ctx, state)
        self._update_period_stats(ctx, season)
        self._update_season_day(season, tick_time)
        self._store.save_state(
            replace(
                state,
                world_time=tick_time,
                last_bar_time=bar_ts,
                benchmark_start=benchmark_start,
                updated_at=tick_time,
            )
        )
        return TickReport(
            tick_time=tick_time,
            filled_orders=ctx.filled_orders,
            rejected_orders=ctx.rejected_orders,
            closed_trades=ctx.closed_trades,
            liquidations=ctx.liquidations,
            bankruptcies=ctx.bankruptcies,
            work_started=ctx.work_started,
            work_ended=ctx.work_ended,
        )

    # ---------- 校验与事件 ----------

    def _validate_bars(
        self, bars: Mapping[str, MarketBar]
    ) -> dict[str, MarketBar]:
        if not bars:
            raise ArenaEngineError("缺少行情")
        bar_map = dict(bars)
        timestamps = {bar.ts for bar in bar_map.values()}
        if len(timestamps) != 1:
            raise ArenaEngineError("同一 tick 的所有标的必须使用相同 bar 时间")
        missing = [symbol for symbol in self._config.symbols if symbol not in bar_map]
        if missing:
            raise ArenaEngineError(f"缺少标的行情：{', '.join(missing)}")
        for symbol, bar in bar_map.items():
            if bar.symbol != symbol:
                raise ArenaEngineError(f"bar 标的与键不一致：{symbol} != {bar.symbol}")
            prices = (bar.open, bar.high, bar.low, bar.close)
            if any(price <= 0 for price in prices):
                raise ArenaEngineError(f"{symbol} 价格必须大于 0")
            if bar.high < max(bar.open, bar.close) or bar.low > min(
                bar.open, bar.close
            ):
                raise ArenaEngineError(f"{symbol} OHLC 关系非法")
            if bar.high < bar.low:
                raise ArenaEngineError(f"{symbol} high < low")
        return bar_map

    def _emit_event(
        self,
        ctx: _TickContext,
        kind: EventKind,
        agent_id: str | None,
        symbol: str | None,
        message: str,
    ) -> None:
        self._store.insert_event(
            Event(
                ts=ctx.tick_time,
                kind=kind,
                agent_id=agent_id,
                symbol=symbol,
                message=message,
            )
        )

    # ---------- 打工申请 ----------

    def _process_work_requests(self, ctx: _TickContext) -> None:
        existing_work = {work.agent_id for work in self._store.list_work_states()}
        for request in self._store.list_pending_work_requests():
            agent = ctx.agents.get(request.agent_id)
            if (
                agent is None
                or agent.status is not AgentStatus.BANKRUPT
                or agent.id in existing_work
            ):
                self._store.update_work_request_status(
                    request.id, WorkRequestStatus.REJECTED
                )
                continue
            work = WorkState(
                agent_id=agent.id,
                job=request.job,
                started_at=ctx.tick_time,
                ends_at=ctx.tick_time + request.duration_seconds,
                wage_per_hour=self._config.wage_per_hour,
                last_paid_at=ctx.tick_time,
            )
            self._store.upsert_work_state(work)
            existing_work.add(agent.id)
            ctx.agents[agent.id] = replace(agent, status=AgentStatus.WORKING)
            self._store.update_work_request_status(
                request.id, WorkRequestStatus.ACCEPTED
            )
            self._emit_event(
                ctx,
                EventKind.WORK_START,
                agent.id,
                None,
                f"{agent.name} 破产后进入赛博工地，选择"
                f"{_JOB_LABELS[request.job]}，时薪 "
                f"{self._config.wage_per_hour:.0f} USDT",
            )
            ctx.work_started += 1

    # ---------- 订单撮合 ----------

    def _process_orders(self, ctx: _TickContext) -> None:
        for order in self._store.list_open_orders():
            agent = ctx.agents.get(order.agent_id)
            if agent is None:
                self._reject_order(ctx, order, "选手不存在")
                continue
            if agent.status in (AgentStatus.WORKING, AgentStatus.BANKRUPT):
                self._reject_order(ctx, order, "打工或破产状态禁止下单")
                continue
            bar = ctx.bars.get(order.symbol)
            if bar is None:
                self._reject_order(ctx, order, f"缺少 {order.symbol} 行情")
                continue
            if order.quantity <= 0:
                self._reject_order(ctx, order, "下单数量必须大于 0")
                continue
            if order.order_type is OrderType.MARKET:
                self._fill_market_order(ctx, order, agent, bar)
            else:
                self._try_fill_limit_order(ctx, order, agent, bar)

    def _fill_market_order(
        self,
        ctx: _TickContext,
        order: Order,
        agent: Agent,
        bar: MarketBar,
    ) -> None:
        if order.side is OrderSide.BUY:
            fill_price = bar.open * (1.0 + self._config.slippage)
        else:
            fill_price = bar.open * (1.0 - self._config.slippage)
        slippage_cost = abs(fill_price - bar.open) * order.quantity
        self._execute_order(
            ctx,
            order,
            agent,
            fill_price,
            self._config.taker_fee,
            slippage_cost,
        )

    def _try_fill_limit_order(
        self,
        ctx: _TickContext,
        order: Order,
        agent: Agent,
        bar: MarketBar,
    ) -> None:
        if order.price <= 0:
            self._reject_order(ctx, order, "限价必须大于 0")
            return
        if order.side is OrderSide.BUY:
            if bar.open <= order.price:
                fill_price = bar.open
            elif bar.low <= order.price:
                fill_price = order.price
            else:
                return
        else:
            if bar.open >= order.price:
                fill_price = bar.open
            elif bar.high >= order.price:
                fill_price = order.price
            else:
                return
        self._execute_order(
            ctx,
            order,
            agent,
            fill_price,
            self._config.maker_fee,
            0.0,
        )

    def _execute_order(
        self,
        ctx: _TickContext,
        order: Order,
        agent: Agent,
        fill_price: float,
        fee_rate: float,
        slippage_cost: float,
    ) -> None:
        fee = fill_price * order.quantity * fee_rate
        ok, reason = self._apply_fill(ctx, agent, order, fill_price, fee)
        if not ok:
            self._reject_order(ctx, order, reason)
            return
        updated = replace(
            order,
            status=ArenaOrderStatus.FILLED,
            filled_at=ctx.tick_time,
            filled_price=fill_price,
            fee=fee,
            slippage_cost=slippage_cost,
            reason="",
        )
        self._store.update_order(updated)
        ctx.filled_orders += 1

    def _reject_order(self, ctx: _TickContext, order: Order, reason: str) -> None:
        updated = replace(
            order,
            status=ArenaOrderStatus.REJECTED,
            reason=reason,
        )
        self._store.update_order(updated)
        ctx.rejected_orders += 1

    def _apply_fill(
        self,
        ctx: _TickContext,
        agent: Agent,
        order: Order,
        fill_price: float,
        fee: float,
    ) -> tuple[bool, str]:
        current = ctx.agents.get(agent.id, agent)
        key = (order.agent_id, order.symbol)
        existing = ctx.positions.get(key)
        if order.reduce_only:
            return self._apply_close_fill(ctx, current, order, existing, fill_price, fee)
        if existing is not None and existing.side is not order.position_side:
            return False, "存在反向持仓，请先平仓"
        if existing is None:
            return self._open_position(ctx, current, order, fill_price, fee)
        return self._add_to_position(ctx, current, existing, order, fill_price, fee)

    def _apply_close_fill(
        self,
        ctx: _TickContext,
        agent: Agent,
        order: Order,
        existing: Position | None,
        fill_price: float,
        fee: float,
    ) -> tuple[bool, str]:
        if existing is None:
            return False, "无持仓可平"
        if existing.side is not order.position_side:
            return False, "平仓方向与持仓不一致"
        if order.side is not existing.side.close_side():
            return False, "平仓买卖方向错误"
        if order.quantity > existing.quantity + _EPSILON:
            return False, "平仓数量超过持仓"
        reason = (
            ArenaExitReason(order.reason)
            if order.reason in _TRADE_EXIT_REASONS
            else ArenaExitReason.SIGNAL
        )
        self._close_position(
            ctx,
            agent,
            existing,
            order.quantity,
            fill_price,
            fee,
            reason,
            EventKind.TRADE_CLOSE,
        )
        return True, ""

    def _open_position(
        self,
        ctx: _TickContext,
        agent: Agent,
        order: Order,
        fill_price: float,
        fee: float,
    ) -> tuple[bool, str]:
        leverage = order.leverage
        if leverage < 1.0 or leverage > self._config.max_leverage + _EPSILON:
            return False, f"杠杆必须在 1–{self._config.max_leverage:g}x 之间"
        notional = fill_price * order.quantity
        margin = notional / leverage
        available = agent.balance - self._used_margin(ctx, agent.id)
        if available + _EPSILON < margin + fee:
            return False, "保证金不足"
        direction = order.position_side.direction
        position = Position(
            id=f"pos_{agent.id}_{order.symbol}",
            agent_id=agent.id,
            symbol=order.symbol,
            side=order.position_side,
            leverage=leverage,
            quantity=order.quantity,
            entry_price=fill_price,
            mark_price=fill_price,
            liquidation_price=self._config.liquidation_price(
                fill_price, leverage, direction
            ),
            unrealized_pnl=0.0,
            opened_at=ctx.tick_time,
            entry_fee=fee,
            stop_loss=order.stop_loss,
            take_profit=order.take_profit,
        )
        ctx.agents[agent.id] = replace(agent, balance=agent.balance - fee)
        ctx.positions[(agent.id, order.symbol)] = position
        self._store.upsert_position(position)
        self._emit_event(
            ctx,
            EventKind.TRADE_OPEN,
            agent.id,
            order.symbol,
            f"{agent.name} 开{_SIDE_LABELS[order.position_side]} "
            f"{order.symbol} {leverage:g}x，名义 {notional:.2f} USDT",
        )
        return True, ""

    def _add_to_position(
        self,
        ctx: _TickContext,
        agent: Agent,
        existing: Position,
        order: Order,
        fill_price: float,
        fee: float,
    ) -> tuple[bool, str]:
        leverage = order.leverage
        if abs(existing.leverage - leverage) > _EPSILON:
            return False, "加仓杠杆需与现有持仓一致"
        if leverage < 1.0 or leverage > self._config.max_leverage + _EPSILON:
            return False, f"杠杆必须在 1–{self._config.max_leverage:g}x 之间"
        old_margin = existing.entry_price * existing.quantity / existing.leverage
        new_quantity = existing.quantity + order.quantity
        new_entry = (
            existing.entry_price * existing.quantity + fill_price * order.quantity
        ) / new_quantity
        new_margin = new_entry * new_quantity / existing.leverage
        additional_margin = new_margin - old_margin
        available = agent.balance - self._used_margin(ctx, agent.id)
        if available + _EPSILON < additional_margin + fee:
            return False, "保证金不足"
        direction = existing.side.direction
        updated = replace(
            existing,
            quantity=new_quantity,
            entry_price=new_entry,
            entry_fee=existing.entry_fee + fee,
            mark_price=fill_price,
            liquidation_price=self._config.liquidation_price(
                new_entry, existing.leverage, direction
            ),
            unrealized_pnl=direction * (fill_price - new_entry) * new_quantity,
            stop_loss=order.stop_loss
            if order.stop_loss is not None
            else existing.stop_loss,
            take_profit=order.take_profit
            if order.take_profit is not None
            else existing.take_profit,
        )
        ctx.agents[agent.id] = replace(agent, balance=agent.balance - fee)
        ctx.positions[(agent.id, order.symbol)] = updated
        self._store.upsert_position(updated)
        self._emit_event(
            ctx,
            EventKind.TRADE_OPEN,
            agent.id,
            order.symbol,
            f"{agent.name} 加{_SIDE_LABELS[existing.side]} "
            f"{order.symbol} {existing.leverage:g}x，名义 "
            f"{fill_price * order.quantity:.2f} USDT",
        )
        return True, ""

    def _used_margin(self, ctx: _TickContext, agent_id: str) -> float:
        return sum(
            position.entry_price * position.quantity / position.leverage
            for position in ctx.positions.values()
            if position.agent_id == agent_id
        )

    # ---------- 风控平仓 ----------

    def _apply_risk_exits(self, ctx: _TickContext) -> None:
        for key in sorted(ctx.positions.keys()):
            position = ctx.positions.get(key)
            if position is None:
                continue
            bar = ctx.bars.get(position.symbol)
            if bar is None:
                continue
            direction = position.side.direction
            adverse_level = position.liquidation_price
            adverse_reason = ArenaExitReason.LIQUIDATION
            stop = position.stop_loss
            if stop is not None and (
                (direction > 0 and stop > adverse_level)
                or (direction < 0 and stop < adverse_level)
            ):
                adverse_level = stop
                adverse_reason = ArenaExitReason.STOP
            triggered = (
                bar.low <= adverse_level
                if direction > 0
                else bar.high >= adverse_level
            )
            if triggered:
                exit_price = (
                    min(bar.open, adverse_level)
                    if direction > 0
                    else max(bar.open, adverse_level)
                )
                agent = ctx.agents[position.agent_id]
                fee = exit_price * position.quantity * self._config.taker_fee
                is_liquidation = adverse_reason is ArenaExitReason.LIQUIDATION
                self._close_position(
                    ctx,
                    agent,
                    position,
                    position.quantity,
                    exit_price,
                    fee,
                    adverse_reason,
                    EventKind.LIQUIDATION if is_liquidation else EventKind.TRADE_CLOSE,
                )
                if is_liquidation:
                    ctx.liquidations += 1
                continue
            take_profit = position.take_profit
            if take_profit is not None:
                if direction > 0:
                    hit = bar.high >= take_profit
                    exit_price = max(bar.open, take_profit)
                else:
                    hit = bar.low <= take_profit
                    exit_price = min(bar.open, take_profit)
                if hit:
                    agent = ctx.agents[position.agent_id]
                    fee = exit_price * position.quantity * self._config.maker_fee
                    self._close_position(
                        ctx,
                        agent,
                        position,
                        position.quantity,
                        exit_price,
                        fee,
                        ArenaExitReason.TARGET,
                        EventKind.TRADE_CLOSE,
                    )
                    continue
        for key, position in list(ctx.positions.items()):
            bar = ctx.bars[position.symbol]
            mark = bar.close
            unrealized = (
                position.side.direction
                * (mark - position.entry_price)
                * position.quantity
            )
            updated = replace(
                position,
                mark_price=mark,
                unrealized_pnl=unrealized,
            )
            ctx.positions[key] = updated
            self._store.upsert_position(updated)

    def _close_position(
        self,
        ctx: _TickContext,
        agent: Agent,
        position: Position,
        quantity: float,
        exit_price: float,
        exit_fee: float,
        exit_reason: ArenaExitReason,
        event_kind: EventKind,
    ) -> Trade:
        current = ctx.agents.get(agent.id, agent)
        direction = position.side.direction
        gross = direction * (exit_price - position.entry_price) * quantity
        entry_fee_alloc = (
            position.entry_fee * (quantity / position.quantity)
            if position.quantity > 0
            else 0.0
        )
        net_pnl = gross - exit_fee - entry_fee_alloc
        margin_alloc = position.entry_price * quantity / position.leverage
        pnl_pct = net_pnl / margin_alloc * 100.0 if margin_alloc > 0 else 0.0
        ctx.agents[agent.id] = replace(
            current, balance=current.balance + gross - exit_fee
        )
        remaining = position.quantity - quantity
        key = (position.agent_id, position.symbol)
        if remaining > _EPSILON:
            updated = replace(
                position,
                quantity=remaining,
                entry_fee=position.entry_fee - entry_fee_alloc,
            )
            ctx.positions[key] = updated
            self._store.upsert_position(updated)
        else:
            ctx.positions.pop(key, None)
            self._store.delete_position(position.agent_id, position.symbol)
        trade = Trade(
            id=new_trade_id(),
            agent_id=position.agent_id,
            symbol=position.symbol,
            side=position.side,
            leverage=position.leverage,
            quantity=quantity,
            entry_price=position.entry_price,
            exit_price=exit_price,
            pnl=net_pnl,
            pnl_pct=pnl_pct,
            opened_at=position.opened_at,
            closed_at=ctx.tick_time,
            exit_reason=exit_reason,
            fee=entry_fee_alloc + exit_fee,
        )
        self._store.insert_trade(trade)
        ctx.closed_trades += 1
        if event_kind is EventKind.LIQUIDATION:
            message = (
                f"{current.name} {position.symbol} "
                f"{_SIDE_LABELS[position.side]}单强平，盈亏 {net_pnl:+.2f} USDT"
            )
        else:
            message = (
                f"{current.name} 平{_SIDE_LABELS[position.side]} "
                f"{position.symbol} {position.leverage:g}x，"
                f"盈亏 {net_pnl:+.2f} USDT"
            )
        self._emit_event(ctx, event_kind, position.agent_id, position.symbol, message)
        return trade

    # ---------- 资金费与打工 ----------

    def _apply_funding(
        self, ctx: _TickContext, funding_rates: Mapping[str, float]
    ) -> None:
        if ctx.tick_time % self._config.funding_interval_seconds != 0:
            return
        for position in list(ctx.positions.values()):
            bar = ctx.bars[position.symbol]
            rate = funding_rates.get(
                position.symbol, self._config.default_funding_rate
            )
            cashflow = (
                -position.side.direction * (bar.close * position.quantity) * rate
            )
            agent = ctx.agents[position.agent_id]
            ctx.agents[agent.id] = replace(
                agent, balance=agent.balance + cashflow
            )

    def _accrue_work(self, ctx: _TickContext) -> None:
        for work in self._store.list_work_states():
            agent = ctx.agents.get(work.agent_id)
            if agent is None:
                continue
            paid_from = max(
                work.started_at,
                work.last_paid_at if work.last_paid_at > 0 else work.started_at,
            )
            target = min(ctx.tick_time, work.ends_at)
            elapsed = max(0, target - paid_from)
            wage = work.wage_per_hour * elapsed / 3600.0
            new_balance = agent.balance + wage
            if ctx.tick_time >= work.ends_at:
                self._store.delete_work_state(agent.id)
                has_positions = any(
                    position.agent_id == agent.id
                    for position in ctx.positions.values()
                )
                status = (
                    AgentStatus.HOLDING if has_positions else AgentStatus.TRADING
                )
                ctx.agents[agent.id] = replace(
                    agent, balance=new_balance, status=status
                )
                self._emit_event(
                    ctx,
                    EventKind.WORK_END,
                    agent.id,
                    None,
                    f"{agent.name} 打工结束，带着 {new_balance:.2f} USDT 重返市场",
                )
                ctx.work_ended += 1
            else:
                ctx.agents[agent.id] = replace(agent, balance=new_balance)
                self._store.upsert_work_state(
                    replace(work, last_paid_at=max(paid_from, target))
                )

    # ---------- 破产与收尾 ----------

    def _apply_bankruptcy(self, ctx: _TickContext) -> None:
        for agent_id in sorted(ctx.agents.keys()):
            agent = ctx.agents[agent_id]
            if agent.status is AgentStatus.WORKING:
                continue
            positions = [
                position
                for position in ctx.positions.values()
                if position.agent_id == agent_id
            ]
            unrealized = sum(position.unrealized_pnl for position in positions)
            equity = agent.balance + unrealized
            if equity > _EPSILON:
                continue
            if agent.status is AgentStatus.BANKRUPT and not positions:
                continue
            for position in sorted(positions, key=lambda item: item.symbol):
                bar = ctx.bars.get(position.symbol)
                price = bar.close if bar is not None else position.mark_price
                fee = price * position.quantity * self._config.taker_fee
                current = ctx.agents[agent_id]
                self._close_position(
                    ctx,
                    current,
                    position,
                    position.quantity,
                    price,
                    fee,
                    ArenaExitReason.LIQUIDATION,
                    EventKind.LIQUIDATION,
                )
            for order in self._store.list_open_orders():
                if order.agent_id == agent_id:
                    self._store.update_order(
                        replace(
                            order,
                            status=ArenaOrderStatus.CANCELED,
                            reason="破产撤单",
                        )
                    )
            current = ctx.agents[agent_id]
            was_bankrupt = current.status is AgentStatus.BANKRUPT
            final_balance = max(0.0, current.balance)
            ctx.agents[agent_id] = replace(
                current,
                balance=final_balance,
                equity=final_balance,
                status=AgentStatus.BANKRUPT,
            )
            if not was_bankrupt:
                ctx.bankruptcies += 1
                self._emit_event(
                    ctx,
                    EventKind.LIQUIDATION,
                    agent_id,
                    None,
                    f"{current.name} 权益归零，进入破产状态",
                )

    def _finalize_agents(
        self, ctx: _TickContext, state: ArenaState
    ) -> float | None:
        for agent_id in sorted(ctx.agents.keys()):
            agent = ctx.agents[agent_id]
            positions = [
                position
                for position in ctx.positions.values()
                if position.agent_id == agent_id
            ]
            unrealized = sum(position.unrealized_pnl for position in positions)
            equity = agent.balance + unrealized
            if agent.status in (AgentStatus.WORKING, AgentStatus.BANKRUPT):
                status = agent.status
            else:
                status = (
                    AgentStatus.HOLDING if positions else AgentStatus.TRADING
                )
            updated = replace(
                agent,
                balance=agent.balance,
                equity=equity,
                status=status,
            )
            ctx.agents[agent_id] = updated
            self._store.update_agent(updated)
            self._store.insert_equity_point(agent_id, ctx.tick_time, equity)
            cutoff = (
                ctx.tick_time
                - self._config.max_equity_points * self._config.tick_seconds
            )
            if cutoff > 0:
                self._store.prune_equity_points(agent_id, cutoff)

        benchmark_symbol = (
            "BTCUSDT" if "BTCUSDT" in ctx.bars else self._config.symbols[0]
        )
        benchmark_close = ctx.bars[benchmark_symbol].close
        benchmark_start = state.benchmark_start
        if benchmark_start is None or benchmark_start <= 0:
            benchmark_start = benchmark_close
        benchmark_equity = (
            self._config.initial_balance * benchmark_close / benchmark_start
        )
        self._store.insert_benchmark_point(ctx.tick_time, benchmark_equity)
        cutoff = (
            ctx.tick_time
            - self._config.max_equity_points * self._config.tick_seconds
        )
        if cutoff > 0:
            self._store.prune_benchmark_points(cutoff)
        return benchmark_start

    def _update_period_stats(
        self, ctx: _TickContext, season: Season
    ) -> None:
        all_trades = self._store.list_all_trades()
        points_by_agent = {
            agent_id: self._store.list_equity(agent_id)
            for agent_id in ctx.agents
        }
        day_start = ctx.tick_time - ctx.tick_time % 86_400
        weekday = datetime.fromtimestamp(ctx.tick_time, tz=UTC).weekday()
        week_start = day_start - weekday * 86_400
        starts: dict[LeaderboardPeriod, int] = {
            LeaderboardPeriod.DAY: day_start,
            LeaderboardPeriod.WEEK: week_start,
            LeaderboardPeriod.SEASON: season.started_at,
        }
        for period in (
            LeaderboardPeriod.DAY,
            LeaderboardPeriod.WEEK,
            LeaderboardPeriod.SEASON,
        ):
            start_ts = starts[period]
            old_stats = self._store.list_period_stats(period)
            old_ranks = _rank_stats(old_stats)
            pending: list[PeriodStat] = []
            for agent_id in sorted(ctx.agents):
                agent = ctx.agents[agent_id]
                points = points_by_agent[agent_id]
                start_equity = _equity_at_or_before(
                    points, start_ts, agent.initial_balance
                )
                pnl = agent.equity - start_equity
                base = (
                    start_equity
                    if start_equity > 0
                    else agent.initial_balance
                )
                pnl_pct = pnl / base * 100.0 if base > 0 else 0.0
                max_drawdown = _max_drawdown_pct(
                    start_equity, points, start_ts
                )
                trades = [
                    trade
                    for trade in all_trades
                    if trade.agent_id == agent_id
                    and trade.closed_at >= start_ts
                    and trade.closed_at <= ctx.tick_time
                ]
                wins = [trade.pnl for trade in trades if trade.pnl > 0]
                losses = [-trade.pnl for trade in trades if trade.pnl < 0]
                trades_count = len(trades)
                win_rate = (
                    len(wins) / trades_count if trades_count > 0 else 0.0
                )
                gross_profit = sum(wins)
                gross_loss = sum(losses)
                if gross_loss > 0:
                    profit_factor = gross_profit / gross_loss
                elif gross_profit > 0:
                    profit_factor = gross_profit
                else:
                    profit_factor = 0.0
                pending.append(
                    PeriodStat(
                        agent_id=agent_id,
                        period=period,
                        pnl=pnl,
                        pnl_pct=pnl_pct,
                        max_drawdown_pct=max_drawdown,
                        win_rate=win_rate,
                        profit_factor=profit_factor,
                        trades_count=trades_count,
                        previous_rank=0,
                    )
                )
            ranked = sorted(
                pending,
                key=lambda stat: (
                    -stat.pnl_pct,
                    -ctx.agents[stat.agent_id].equity,
                    stat.agent_id,
                ),
            )
            new_ranks = {
                stat.agent_id: index
                for index, stat in enumerate(ranked, start=1)
            }
            for stat in pending:
                previous_rank = old_ranks.get(
                    stat.agent_id, new_ranks[stat.agent_id]
                )
                self._store.upsert_period_stat(
                    replace(stat, previous_rank=previous_rank)
                )

    def _update_season_day(self, season: Season, tick_time: int) -> None:
        day = max(1, (tick_time - season.started_at) // 86_400 + 1)
        if day != season.day:
            self._store.save_season(replace(season, day=day))


def _rank_stats(stats: list[PeriodStat]) -> dict[str, int]:
    ranked = sorted(stats, key=lambda stat: (-stat.pnl_pct, stat.agent_id))
    return {
        stat.agent_id: index for index, stat in enumerate(ranked, start=1)
    }


def _equity_at_or_before(
    points: list[EquityPoint], ts: int, fallback: float
) -> float:
    value = fallback
    for point in points:
        if point.ts <= ts:
            value = point.equity
        else:
            break
    return value


def _max_drawdown_pct(
    start_equity: float, points: list[EquityPoint], start_ts: int
) -> float:
    peak = start_equity
    max_drawdown = 0.0
    for point in points:
        if point.ts < start_ts:
            continue
        peak = max(peak, point.equity)
        if peak > 0:
            drawdown = (peak - point.equity) / peak * 100.0
            max_drawdown = max(max_drawdown, drawdown)
    return max_drawdown
