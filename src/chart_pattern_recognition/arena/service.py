"""竞技场只读服务：排名、首页聚合、选手详情与打工进度。

纯业务聚合，不依赖 FastAPI；时间由 `now_fn` 注入，测试可固定时钟。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from ..trading.enums import PositionSide
from .enums import AgentStatus, EventKind, LeaderboardPeriod
from .errors import ArenaNotFound
from .models import (
    Agent,
    Event,
    Order,
    PeriodStat,
    Position,
    Trade,
    WorkState,
)
from .store import ArenaStore
from .views import (
    AgentCardView,
    AgentDetailView,
    AgentProfileView,
    ArenaOverviewView,
    DecisionView,
    EquityPointView,
    EquityRaceView,
    EventView,
    HighlightView,
    LeaderboardEntryView,
    LeaderboardView,
    OrderView,
    PositionView,
    RaceSeriesView,
    ReviewView,
    SeasonView,
    SummaryView,
    TradeView,
    WorkView,
)

__all__ = ["ArenaService"]

_OVERVIEW_EVENT_LIMIT = 20
_TOP_AGENT_LIMIT = 8
_AGENT_EVENT_LIMIT = 15
_AGENT_ORDER_LIMIT = 20
_AGENT_TRADE_LIMIT = 30
_AGENT_DECISION_LIMIT = 12
_AGENT_REVIEW_LIMIT = 10
_COMEBACK_SCAN_LIMIT = 100

_SIDE_LABEL: dict[PositionSide, str] = {
    PositionSide.LONG: "多",
    PositionSide.SHORT: "空",
}


@dataclass(frozen=True, slots=True)
class _RankedAgent:
    rank: int
    agent: Agent
    stat: PeriodStat


class ArenaService:
    """竞技场只读聚合服务。"""

    def __init__(
        self,
        store: ArenaStore,
        now_fn: Callable[[], int] | None = None,
    ) -> None:
        self._store = store
        self._now_fn: Callable[[], int] = (
            now_fn if now_fn is not None else lambda: int(time.time())
        )

    def overview(self) -> ArenaOverviewView:
        season = self._store.season()
        if season is None:
            raise ArenaNotFound("赛季尚未初始化")
        now = self._now_fn()
        season_ranked = self._ranked(LeaderboardPeriod.SEASON)
        day_ranked = self._ranked(LeaderboardPeriod.DAY)
        day_stats: dict[str, PeriodStat] = {
            item.agent.id: item.stat for item in day_ranked
        }
        positions_by_agent: dict[str, list[Position]] = {
            item.agent.id: self._store.list_positions(item.agent.id)
            for item in season_ranked
        }
        works: dict[str, WorkState] = {
            work.agent_id: work for work in self._store.list_work_states()
        }
        cards = tuple(
            self._card(
                item,
                day_stats.get(item.agent.id),
                positions_by_agent.get(item.agent.id, []),
                works.get(item.agent.id),
                now,
            )
            for item in season_ranked
        )
        events = tuple(
            _event_view(event)
            for event in self._store.list_events(limit=_OVERVIEW_EVENT_LIMIT)
        )
        return ArenaOverviewView(
            season=SeasonView(
                name=season.name,
                day=season.day,
                started_at=season.started_at,
                tick_seconds=season.tick_seconds,
            ),
            server_time=now,
            next_tick_at=_next_tick_at(now, season.tick_seconds),
            summary=_summary(cards),
            top_agents=cards[:_TOP_AGENT_LIMIT],
            cards=cards,
            race=self._race(season_ranked),
            events=events,
            highlights=self._highlights(season_ranked, day_ranked),
        )

    def leaderboard(self, period: LeaderboardPeriod) -> LeaderboardView:
        ranked = self._ranked(period)
        entries = tuple(
            LeaderboardEntryView(
                rank=item.rank,
                previous_rank=item.stat.previous_rank,
                rank_change=item.stat.previous_rank - item.rank,
                id=item.agent.id,
                name=item.agent.name,
                initials=item.agent.initials,
                color=item.agent.color,
                model=item.agent.model,
                persona=item.agent.persona,
                status=item.agent.status,
                equity=item.agent.equity,
                streak=item.agent.streak,
                pnl=item.stat.pnl,
                pnl_pct=item.stat.pnl_pct,
                max_drawdown_pct=item.stat.max_drawdown_pct,
                win_rate=item.stat.win_rate,
                profit_factor=item.stat.profit_factor,
                trades_count=item.stat.trades_count,
            )
            for item in ranked
        )
        return LeaderboardView(period=period, entries=entries)

    def agent_detail(self, agent_id: str) -> AgentDetailView:
        agent = self._store.get_agent(agent_id)
        if agent is None:
            raise ArenaNotFound(f"选手不存在：{agent_id}")
        now = self._now_fn()
        season_ranked = self._ranked(LeaderboardPeriod.SEASON)
        item = next(
            (entry for entry in season_ranked if entry.agent.id == agent_id),
            None,
        )
        if item is None:
            item = _RankedAgent(
                rank=len(season_ranked) + 1,
                agent=agent,
                stat=_zero_stat(agent_id, LeaderboardPeriod.SEASON, len(season_ranked) + 1),
            )
        day_stat = self._stat_for(agent_id, LeaderboardPeriod.DAY)
        week_stat = self._stat_for(agent_id, LeaderboardPeriod.WEEK)
        work_state = self._store.get_work(agent_id)
        profile = AgentProfileView(
            id=agent.id,
            name=agent.name,
            initials=agent.initials,
            color=agent.color,
            model=agent.model,
            persona=agent.persona,
            tagline=agent.tagline,
            status=agent.status,
            rank=item.rank,
            rank_change=item.stat.previous_rank - item.rank,
            equity=agent.equity,
            balance=agent.balance,
            initial_balance=agent.initial_balance,
            pnl=item.stat.pnl,
            pnl_pct=item.stat.pnl_pct,
            daily_pnl_pct=day_stat.pnl_pct,
            weekly_pnl_pct=week_stat.pnl_pct,
            max_drawdown_pct=item.stat.max_drawdown_pct,
            win_rate=item.stat.win_rate,
            profit_factor=item.stat.profit_factor,
            trades_count=item.stat.trades_count,
            streak=agent.streak,
            created_at=agent.created_at,
        )
        return AgentDetailView(
            profile=profile,
            equity_curve=tuple(
                EquityPointView(ts=point.ts, equity=point.equity)
                for point in self._store.list_equity(agent_id)
            ),
            benchmark_curve=tuple(
                EquityPointView(ts=point.ts, equity=point.equity)
                for point in self._store.list_benchmark()
            ),
            positions=tuple(
                _position_view(position)
                for position in self._store.list_positions(agent_id)
            ),
            orders=tuple(
                _order_view(order)
                for order in self._store.list_orders(
                    agent_id, limit=_AGENT_ORDER_LIMIT
                )
            ),
            trades=tuple(
                _trade_view(trade)
                for trade in self._store.list_trades(
                    agent_id, limit=_AGENT_TRADE_LIMIT
                )
            ),
            decisions=tuple(
                DecisionView(
                    id=decision.id,
                    ts=decision.ts,
                    action=decision.action,
                    symbol=decision.symbol,
                    summary=decision.summary,
                    reason=decision.reason,
                    snapshot_hash=decision.snapshot_hash,
                    tool_calls=decision.tool_calls,
                    no_trade_reason=decision.no_trade_reason,
                )
                for decision in self._store.list_decisions(
                    agent_id, limit=_AGENT_DECISION_LIMIT
                )
            ),
            reviews=tuple(
                ReviewView(
                    id=review.id,
                    ts=review.ts,
                    period=review.period,
                    title=review.title,
                    content=review.content,
                    tags=review.tags,
                    result_pct=review.result_pct,
                )
                for review in self._store.list_reviews(
                    agent_id, limit=_AGENT_REVIEW_LIMIT
                )
            ),
            work=None if work_state is None else work_view(work_state, now),
            events=tuple(
                _event_view(event)
                for event in self._store.list_events(
                    limit=_AGENT_EVENT_LIMIT, agent_id=agent_id
                )
            ),
        )

    def _ranked(self, period: LeaderboardPeriod) -> list[_RankedAgent]:
        agents = self._store.list_agents()
        stats: dict[str, PeriodStat] = {
            stat.agent_id: stat for stat in self._store.list_period_stats(period)
        }
        rows: list[tuple[Agent, PeriodStat]] = [
            (
                agent,
                stats.get(agent.id)
                or _zero_stat(agent.id, period, len(agents) + 1),
            )
            for agent in agents
        ]
        rows.sort(key=lambda item: (-item[1].pnl_pct, -item[0].equity, item[0].id))
        ranked: list[_RankedAgent] = []
        for index, (agent, stat) in enumerate(rows, start=1):
            if stat.previous_rank <= 0:
                stat = replace(stat, previous_rank=index)
            ranked.append(_RankedAgent(rank=index, agent=agent, stat=stat))
        return ranked

    def _stat_for(self, agent_id: str, period: LeaderboardPeriod) -> PeriodStat:
        for stat in self._store.list_period_stats(period):
            if stat.agent_id == agent_id:
                return stat
        return _zero_stat(agent_id, period, 0)

    def _card(
        self,
        item: _RankedAgent,
        day_stat: PeriodStat | None,
        positions: list[Position],
        work_state: WorkState | None,
        now: int,
    ) -> AgentCardView:
        agent = item.agent
        position_views = [_position_view(position) for position in positions]
        position_summary: str | None = None
        liquidation_distance: float | None = None
        if position_views:
            first = position_views[0]
            position_summary = (
                f"{first.symbol} {_SIDE_LABEL[first.side]} {first.leverage:g}x"
            )
            liquidation_distance = min(
                view.liquidation_distance_pct for view in position_views
            )
        return AgentCardView(
            id=agent.id,
            name=agent.name,
            initials=agent.initials,
            color=agent.color,
            model=agent.model,
            persona=agent.persona,
            tagline=agent.tagline,
            status=agent.status,
            rank=item.rank,
            rank_change=item.stat.previous_rank - item.rank,
            equity=agent.equity,
            initial_balance=agent.initial_balance,
            pnl=item.stat.pnl,
            pnl_pct=item.stat.pnl_pct,
            daily_pnl_pct=0.0 if day_stat is None else day_stat.pnl_pct,
            max_drawdown_pct=item.stat.max_drawdown_pct,
            win_rate=item.stat.win_rate,
            profit_factor=item.stat.profit_factor,
            trades_count=item.stat.trades_count,
            streak=agent.streak,
            position_summary=position_summary,
            liquidation_distance_pct=liquidation_distance,
            work=None if work_state is None else work_view(work_state, now),
        )

    def _race(self, ranked: list[_RankedAgent]) -> EquityRaceView:
        curves: dict[str, dict[int, float]] = {}
        timestamp_set: set[int] = set()
        for item in ranked:
            points = self._store.list_equity(item.agent.id)
            curve: dict[int, float] = {point.ts: point.equity for point in points}
            curves[item.agent.id] = curve
            timestamp_set.update(curve)
        timestamps = tuple(sorted(timestamp_set))
        if not timestamps:
            return EquityRaceView(timestamps=(), series=())
        series: list[RaceSeriesView] = []
        for item in ranked:
            curve = curves[item.agent.id]
            last = item.agent.initial_balance
            values: list[float] = []
            for ts in timestamps:
                if ts in curve:
                    last = curve[ts]
                values.append(last)
            series.append(
                RaceSeriesView(
                    agent_id=item.agent.id,
                    name=item.agent.name,
                    color=item.agent.color,
                    rank=item.rank,
                    values=tuple(values),
                )
            )
        return EquityRaceView(timestamps=timestamps, series=tuple(series))

    def _highlights(
        self,
        season_ranked: list[_RankedAgent],
        day_ranked: list[_RankedAgent],
    ) -> tuple[HighlightView, ...]:
        if not season_ranked:
            return ()
        best = max(day_ranked, key=lambda item: item.stat.pnl_pct)
        worst = min(day_ranked, key=lambda item: item.stat.pnl_pct)
        drawdown = max(
            season_ranked, key=lambda item: item.stat.max_drawdown_pct
        )
        highlights: list[HighlightView] = [
            HighlightView(
                kind="best",
                label="今日最赚",
                agent_id=best.agent.id,
                agent_name=best.agent.name,
                agent_color=best.agent.color,
                value=f"{best.stat.pnl_pct:+.2f}%",
                detail=f"净值 {best.agent.equity:.2f} USDT",
            ),
            HighlightView(
                kind="worst",
                label="今日最惨",
                agent_id=worst.agent.id,
                agent_name=worst.agent.name,
                agent_color=worst.agent.color,
                value=f"{worst.stat.pnl_pct:+.2f}%",
                detail=f"净值 {worst.agent.equity:.2f} USDT",
            ),
            HighlightView(
                kind="drawdown",
                label="最大回撤",
                agent_id=drawdown.agent.id,
                agent_name=drawdown.agent.name,
                agent_color=drawdown.agent.color,
                value=f"{drawdown.stat.max_drawdown_pct:.2f}%",
                detail=f"净值 {drawdown.agent.equity:.2f} USDT",
            ),
        ]
        comeback = next(
            (
                event
                for event in self._store.list_events(limit=_COMEBACK_SCAN_LIMIT)
                if event.kind is EventKind.WORK_END and event.agent_id is not None
            ),
            None,
        )
        if comeback is not None:
            highlights.append(
                HighlightView(
                    kind="comeback",
                    label="逆袭回本",
                    agent_id=comeback.agent_id or "",
                    agent_name=comeback.agent_name,
                    agent_color=comeback.agent_color,
                    value="已复工",
                    detail=comeback.message,
                )
            )
        return tuple(highlights)


def _zero_stat(
    agent_id: str, period: LeaderboardPeriod, previous_rank: int
) -> PeriodStat:
    return PeriodStat(
        agent_id=agent_id,
        period=period,
        pnl=0.0,
        pnl_pct=0.0,
        max_drawdown_pct=0.0,
        win_rate=0.0,
        profit_factor=0.0,
        trades_count=0,
        previous_rank=previous_rank,
    )


def _next_tick_at(now: int, tick_seconds: int) -> int:
    if tick_seconds <= 0:
        return now
    return (now // tick_seconds + 1) * tick_seconds


def _summary(cards: tuple[AgentCardView, ...]) -> SummaryView:
    total_agents = len(cards)
    total_equity = sum(card.equity for card in cards)
    total_initial = sum(card.initial_balance for card in cards)
    avg_pnl_pct = (
        sum(card.pnl_pct for card in cards) / total_agents
        if total_agents > 0
        else 0.0
    )
    counts: Mapping[AgentStatus, int] = {
        status: sum(1 for card in cards if card.status is status)
        for status in AgentStatus
    }
    return SummaryView(
        total_agents=total_agents,
        trading_count=counts[AgentStatus.TRADING],
        holding_count=counts[AgentStatus.HOLDING],
        reviewing_count=counts[AgentStatus.REVIEWING],
        working_count=counts[AgentStatus.WORKING],
        bankrupt_count=counts[AgentStatus.BANKRUPT],
        total_equity=total_equity,
        total_initial=total_initial,
        avg_pnl_pct=avg_pnl_pct,
    )


def work_view(work: WorkState, now: int) -> WorkView:
    duration = max(0, work.ends_at - work.started_at)
    elapsed = min(max(0, now - work.started_at), duration)
    progress = (elapsed / duration * 100.0) if duration > 0 else 0.0
    earned = work.wage_per_hour * elapsed / 3600.0
    total_wage = work.wage_per_hour * duration / 3600.0
    remaining = max(0, work.ends_at - now)
    return WorkView(
        job=work.job,
        started_at=work.started_at,
        ends_at=work.ends_at,
        wage_per_hour=work.wage_per_hour,
        earned=earned,
        total_wage=total_wage,
        progress_pct=progress,
        remaining_seconds=remaining,
    )


def _position_view(position: Position) -> PositionView:
    notional = position.entry_price * position.quantity
    margin = notional / position.leverage if position.leverage > 0 else 0.0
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
    return PositionView(
        id=position.id,
        symbol=position.symbol,
        side=position.side,
        leverage=position.leverage,
        quantity=position.quantity,
        entry_price=position.entry_price,
        mark_price=position.mark_price,
        liquidation_price=position.liquidation_price,
        notional=notional,
        margin=margin,
        unrealized_pnl=position.unrealized_pnl,
        unrealized_pct=unrealized_pct,
        liquidation_distance_pct=liquidation_distance,
        opened_at=position.opened_at,
    )


def _order_view(order: Order) -> OrderView:
    return OrderView(
        id=order.id,
        symbol=order.symbol,
        side=order.side,
        position_side=order.position_side,
        order_type=order.order_type,
        price=order.price,
        quantity=order.quantity,
        notional=order.price * order.quantity,
        status=order.status,
        reduce_only=order.reduce_only,
        created_at=order.created_at,
        filled_at=order.filled_at,
    )


def _trade_view(trade: Trade) -> TradeView:
    return TradeView(
        id=trade.id,
        symbol=trade.symbol,
        side=trade.side,
        leverage=trade.leverage,
        quantity=trade.quantity,
        entry_price=trade.entry_price,
        exit_price=trade.exit_price,
        pnl=trade.pnl,
        pnl_pct=trade.pnl_pct,
        opened_at=trade.opened_at,
        closed_at=trade.closed_at,
        exit_reason=trade.exit_reason,
    )


def _event_view(event: Event) -> EventView:
    return EventView(
        id=event.id,
        ts=event.ts,
        kind=event.kind,
        agent_id=event.agent_id,
        agent_name=event.agent_name,
        agent_color=event.agent_color,
        symbol=event.symbol,
        message=event.message,
    )
