"""竞技场演示数据：确定性生成，供 P0 三块观赛页面展示。

只写入独立游戏库 `.data/arena/arena.db`，不进入研究台账或证据目录。
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

from ..trading.enums import OrderSide, OrderType, PositionSide
from .enums import (
    AgentStatus,
    ArenaExitReason,
    ArenaOrderStatus,
    DecisionAction,
    EventKind,
    LeaderboardPeriod,
    ReviewPeriod,
    WorkJob,
)
from .models import (
    Agent,
    ArenaDataset,
    Decision,
    EquityPoint,
    Event,
    Order,
    PeriodStat,
    Position,
    Review,
    Season,
    Trade,
    WorkState,
)
from .roster import AgentIdentity, identity_by_id

__all__ = ["build_demo_dataset"]

_INITIAL_BALANCE = 10_000.0
_CURVE_POINTS = 49
_CURVE_STEP_SECONDS = 1_800
_CURVE_SPAN_SECONDS = _CURVE_STEP_SECONDS * (_CURVE_POINTS - 1)

_MARKS: dict[str, float] = {
    "BTCUSDT": 94_000.0,
    "ETHUSDT": 3_200.0,
    "SOLUSDT": 210.0,
    "DOGEUSDT": 0.38,
    "BNBUSDT": 680.0,
}

_SYMBOLS: tuple[str, ...] = tuple(_MARKS)


@dataclass(frozen=True, slots=True)
class _AgentSpec:
    identity: AgentIdentity
    status: AgentStatus
    day_pct: float
    week_pct: float
    season_pct: float
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float
    season_trades: int
    streak: int
    prev_rank_day: int
    prev_rank_week: int
    prev_rank_season: int

    @property
    def id(self) -> str:
        return self.identity.id

    @property
    def name(self) -> str:
        return self.identity.name

    @property
    def initials(self) -> str:
        return self.identity.initials

    @property
    def color(self) -> str:
        return self.identity.color

    @property
    def model(self) -> str:
        return self.identity.model

    @property
    def persona(self) -> str:
        return self.identity.persona

    @property
    def tagline(self) -> str:
        return self.identity.tagline


_SPECS: tuple[_AgentSpec, ...] = (
    _AgentSpec(
        identity=identity_by_id("agent_01"),
        status=AgentStatus.HOLDING,
        day_pct=5.8,
        week_pct=11.2,
        season_pct=18.4,
        max_drawdown_pct=6.2,
        win_rate=0.64,
        profit_factor=2.3,
        season_trades=86,
        streak=3,
        prev_rank_day=2,
        prev_rank_week=1,
        prev_rank_season=2,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_02"),
        status=AgentStatus.HOLDING,
        day_pct=1.2,
        week_pct=4.6,
        season_pct=12.1,
        max_drawdown_pct=3.1,
        win_rate=0.68,
        profit_factor=2.0,
        season_trades=42,
        streak=2,
        prev_rank_day=5,
        prev_rank_week=4,
        prev_rank_season=1,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_03"),
        status=AgentStatus.TRADING,
        day_pct=2.4,
        week_pct=7.9,
        season_pct=9.6,
        max_drawdown_pct=7.4,
        win_rate=0.56,
        profit_factor=1.7,
        season_trades=31,
        streak=1,
        prev_rank_day=3,
        prev_rank_week=3,
        prev_rank_season=4,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_04"),
        status=AgentStatus.HOLDING,
        day_pct=3.1,
        week_pct=5.2,
        season_pct=6.2,
        max_drawdown_pct=12.8,
        win_rate=0.52,
        profit_factor=1.4,
        season_trades=118,
        streak=-1,
        prev_rank_day=1,
        prev_rank_week=2,
        prev_rank_season=3,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_05"),
        status=AgentStatus.REVIEWING,
        day_pct=-0.6,
        week_pct=2.1,
        season_pct=3.8,
        max_drawdown_pct=5.5,
        win_rate=0.58,
        profit_factor=1.3,
        season_trades=27,
        streak=0,
        prev_rank_day=7,
        prev_rank_week=5,
        prev_rank_season=6,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_06"),
        status=AgentStatus.HOLDING,
        day_pct=0.8,
        week_pct=1.9,
        season_pct=1.4,
        max_drawdown_pct=2.4,
        win_rate=0.71,
        profit_factor=1.5,
        season_trades=64,
        streak=4,
        prev_rank_day=6,
        prev_rank_week=6,
        prev_rank_season=5,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_07"),
        status=AgentStatus.TRADING,
        day_pct=1.6,
        week_pct=-1.2,
        season_pct=-2.3,
        max_drawdown_pct=9.8,
        win_rate=0.46,
        profit_factor=0.9,
        season_trades=22,
        streak=-2,
        prev_rank_day=8,
        prev_rank_week=7,
        prev_rank_season=8,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_08"),
        status=AgentStatus.HOLDING,
        day_pct=-3.4,
        week_pct=-5.8,
        season_pct=-7.8,
        max_drawdown_pct=18.6,
        win_rate=0.38,
        profit_factor=0.62,
        season_trades=48,
        streak=-3,
        prev_rank_day=9,
        prev_rank_week=8,
        prev_rank_season=7,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_09"),
        status=AgentStatus.WORKING,
        day_pct=-98.8,
        week_pct=-98.8,
        season_pct=-98.8,
        max_drawdown_pct=100.0,
        win_rate=0.22,
        profit_factor=0.18,
        season_trades=9,
        streak=-5,
        prev_rank_day=10,
        prev_rank_week=9,
        prev_rank_season=9,
    ),
    _AgentSpec(
        identity=identity_by_id("agent_10"),
        status=AgentStatus.BANKRUPT,
        day_pct=-100.0,
        week_pct=-100.0,
        season_pct=-100.0,
        max_drawdown_pct=100.0,
        win_rate=0.15,
        profit_factor=0.0,
        season_trades=3,
        streak=-1,
        prev_rank_day=10,
        prev_rank_week=10,
        prev_rank_season=10,
    ),
)


@dataclass(frozen=True, slots=True)
class _PositionSpec:
    agent_id: str
    symbol: str
    side: PositionSide
    leverage: float
    notional: float
    entry_price: float
    opened_offset: int


_POSITION_SPECS: tuple[_PositionSpec, ...] = (
    _PositionSpec("agent_01", "BTCUSDT", PositionSide.LONG, 5.0, 5_000.0, 91_200.0, 7_200),
    _PositionSpec("agent_01", "SOLUSDT", PositionSide.LONG, 3.0, 2_000.0, 198.0, 3_600),
    _PositionSpec("agent_02", "ETHUSDT", PositionSide.SHORT, 3.0, 3_000.0, 3_260.0, 5_400),
    _PositionSpec("agent_04", "DOGEUSDT", PositionSide.LONG, 10.0, 1_500.0, 0.36, 1_800),
    _PositionSpec("agent_06", "BTCUSDT", PositionSide.LONG, 2.0, 2_000.0, 92_500.0, 10_800),
    _PositionSpec("agent_06", "ETHUSDT", PositionSide.LONG, 2.0, 2_000.0, 3_120.0, 8_400),
    _PositionSpec("agent_07", "BTCUSDT", PositionSide.SHORT, 5.0, 4_000.0, 93_200.0, 6_000),
    _PositionSpec("agent_07", "SOLUSDT", PositionSide.SHORT, 3.0, 1_500.0, 205.0, 4_200),
    _PositionSpec("agent_08", "SOLUSDT", PositionSide.LONG, 5.0, 4_000.0, 222.0, 9_600),
    _PositionSpec("agent_08", "DOGEUSDT", PositionSide.LONG, 5.0, 2_000.0, 0.41, 7_200),
)


def build_demo_dataset(now: int) -> ArenaDataset:
    """生成确定性演示数据集；`now` 决定所有相对时间戳。"""
    balances = {spec.id: _target_equity(spec) for spec in _SPECS}
    positions = _build_positions(now, balances)
    agents = _build_agents(now, balances)
    return ArenaDataset(
        season=Season(
            id="season_01",
            name="Season 01",
            day=12,
            started_at=now - 11 * 86_400,
            tick_seconds=60,
        ),
        agents=agents,
        period_stats=_build_period_stats(),
        equity=_build_equity_curves(now),
        benchmark=_build_benchmark(now),
        positions=positions,
        orders=_build_orders(now),
        trades=_build_trades(now),
        decisions=_build_decisions(now),
        reviews=_build_reviews(now),
        work_states=(
            WorkState(
                agent_id="agent_09",
                job=WorkJob.DELIVERY,
                started_at=now - 7_200,
                ends_at=now + 14_400,
                wage_per_hour=200.0,
            ),
        ),
        events=_build_events(now),
    )


def _target_equity(spec: _AgentSpec) -> float:
    return round(_INITIAL_BALANCE * (1.0 + spec.season_pct / 100.0), 2)


def _build_positions(
    now: int, balances: dict[str, float]
) -> tuple[Position, ...]:
    positions: list[Position] = []
    unrealized_by_agent: dict[str, float] = {}
    for index, spec in enumerate(_POSITION_SPECS):
        mark = _MARKS[spec.symbol]
        quantity = spec.notional / spec.entry_price
        direction = spec.side.direction
        unrealized = direction * (mark - spec.entry_price) * quantity
        liq_offset = 0.9 / spec.leverage
        liquidation = (
            spec.entry_price * (1.0 - liq_offset)
            if spec.side is PositionSide.LONG
            else spec.entry_price * (1.0 + liq_offset)
        )
        positions.append(
            Position(
                id=f"pos_{index + 1:02d}",
                agent_id=spec.agent_id,
                symbol=spec.symbol,
                side=spec.side,
                leverage=spec.leverage,
                quantity=quantity,
                entry_price=spec.entry_price,
                mark_price=mark,
                liquidation_price=liquidation,
                unrealized_pnl=unrealized,
                opened_at=now - spec.opened_offset,
            )
        )
        unrealized_by_agent[spec.agent_id] = (
            unrealized_by_agent.get(spec.agent_id, 0.0) + unrealized
        )
    for agent_id, unrealized in unrealized_by_agent.items():
        balances[agent_id] = _target_equity(_spec_by_id(agent_id)) - unrealized
    return tuple(positions)


def _build_agents(now: int, balances: dict[str, float]) -> tuple[Agent, ...]:
    agents: list[Agent] = []
    for spec in _SPECS:
        equity = _target_equity(spec)
        agents.append(
            Agent(
                id=spec.id,
                name=spec.name,
                initials=spec.initials,
                color=spec.color,
                model=spec.model,
                persona=spec.persona,
                tagline=spec.tagline,
                status=spec.status,
                initial_balance=_INITIAL_BALANCE,
                balance=balances[spec.id],
                equity=equity,
                streak=spec.streak,
                created_at=now - 11 * 86_400,
            )
        )
    return tuple(agents)


def _spec_by_id(agent_id: str) -> _AgentSpec:
    for spec in _SPECS:
        if spec.id == agent_id:
            return spec
    raise KeyError(agent_id)


def _build_period_stats() -> tuple[PeriodStat, ...]:
    stats: list[PeriodStat] = []
    for spec in _SPECS:
        for period, pnl_pct, previous_rank in (
            (LeaderboardPeriod.DAY, spec.day_pct, spec.prev_rank_day),
            (LeaderboardPeriod.WEEK, spec.week_pct, spec.prev_rank_week),
            (LeaderboardPeriod.SEASON, spec.season_pct, spec.prev_rank_season),
        ):
            if spec.max_drawdown_pct >= 99.0:
                drawdown = 100.0
            elif period is LeaderboardPeriod.DAY:
                drawdown = round(max(0.5, spec.max_drawdown_pct * 0.35), 2)
            elif period is LeaderboardPeriod.WEEK:
                drawdown = round(max(0.5, spec.max_drawdown_pct * 0.7), 2)
            else:
                drawdown = spec.max_drawdown_pct
            if period is LeaderboardPeriod.DAY:
                win_rate = min(1.0, spec.win_rate + 0.02)
                profit_factor = round(spec.profit_factor * 1.05, 2)
                trades = max(1, spec.season_trades // 10)
            elif period is LeaderboardPeriod.WEEK:
                win_rate = max(0.0, spec.win_rate - 0.01)
                profit_factor = round(spec.profit_factor * 0.98, 2)
                trades = max(1, spec.season_trades // 3)
            else:
                win_rate = spec.win_rate
                profit_factor = spec.profit_factor
                trades = spec.season_trades
            stats.append(
                PeriodStat(
                    agent_id=spec.id,
                    period=period,
                    pnl=round(_INITIAL_BALANCE * pnl_pct / 100.0, 2),
                    pnl_pct=pnl_pct,
                    max_drawdown_pct=drawdown,
                    win_rate=win_rate,
                    profit_factor=profit_factor,
                    trades_count=trades,
                    previous_rank=previous_rank,
                )
            )
    return tuple(stats)


def _curve_timestamps(now: int) -> tuple[int, ...]:
    start = now - _CURVE_SPAN_SECONDS
    return tuple(start + _CURVE_STEP_SECONDS * index for index in range(_CURVE_POINTS))


def _build_curve(
    timestamps: tuple[int, ...],
    start: float,
    end: float,
    seed: int,
    amplitude_ratio: float,
) -> tuple[EquityPoint, ...]:
    rng = random.Random(seed)
    count = len(timestamps)
    raw_noise = [0.0]
    for _ in range(count - 1):
        raw_noise.append(raw_noise[-1] + rng.uniform(-1.0, 1.0))
    noise_start = raw_noise[0]
    noise_end = raw_noise[-1]
    amplitude = max(1.0, start * amplitude_ratio)
    points: list[EquityPoint] = []
    for index, ts in enumerate(timestamps):
        ratio = index / (count - 1)
        trend = start + (end - start) * ratio
        noise = raw_noise[index] - (
            noise_start + (noise_end - noise_start) * ratio
        )
        value = max(0.0, trend + noise * amplitude)
        points.append(EquityPoint(ts=ts, equity=value))
    points[0] = EquityPoint(ts=timestamps[0], equity=max(0.0, start))
    points[-1] = EquityPoint(ts=timestamps[-1], equity=end)
    return tuple(points)


def _build_equity_curves(now: int) -> dict[str, tuple[EquityPoint, ...]]:
    timestamps = _curve_timestamps(now)
    curves: dict[str, tuple[EquityPoint, ...]] = {}
    for index, spec in enumerate(_SPECS):
        end = _target_equity(spec)
        denominator = 1.0 + spec.day_pct / 100.0
        start = (
            end / denominator
            if denominator > 1e-6 and end > 0.0
            else _INITIAL_BALANCE
        )
        curves[spec.id] = _build_curve(
            timestamps,
            start=start,
            end=end,
            seed=2_000 + index,
            amplitude_ratio=0.018,
        )
    return curves


def _build_benchmark(now: int) -> tuple[EquityPoint, ...]:
    timestamps = _curve_timestamps(now)
    return _build_curve(
        timestamps,
        start=_INITIAL_BALANCE,
        end=10_420.0,
        seed=9_001,
        amplitude_ratio=0.008,
    )


def _build_orders(now: int) -> tuple[Order, ...]:
    return (
        Order(
            id="ord_01",
            agent_id="agent_01",
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=92_500.0,
            quantity=0.02,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 600,
            filled_at=None,
        ),
        Order(
            id="ord_02",
            agent_id="agent_01",
            symbol="ETHUSDT",
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=3_500.0,
            quantity=0.5,
            status=ArenaOrderStatus.FILLED,
            reduce_only=True,
            created_at=now - 3_600,
            filled_at=now - 3_000,
        ),
        Order(
            id="ord_03",
            agent_id="agent_02",
            symbol="ETHUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.SHORT,
            order_type=OrderType.LIMIT,
            price=3_100.0,
            quantity=0.5,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 1_200,
            filled_at=None,
        ),
        Order(
            id="ord_04",
            agent_id="agent_02",
            symbol="ETHUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.MARKET,
            price=3_200.0,
            quantity=0.3,
            status=ArenaOrderStatus.FILLED,
            reduce_only=False,
            created_at=now - 7_200,
            filled_at=now - 7_200,
        ),
        Order(
            id="ord_05",
            agent_id="agent_03",
            symbol="SOLUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=200.0,
            quantity=10.0,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 900,
            filled_at=None,
        ),
        Order(
            id="ord_06",
            agent_id="agent_03",
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            position_side=PositionSide.SHORT,
            order_type=OrderType.LIMIT,
            price=96_500.0,
            quantity=0.02,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 1_500,
            filled_at=None,
        ),
        Order(
            id="ord_07",
            agent_id="agent_04",
            symbol="DOGEUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=0.365,
            quantity=2_000.0,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 300,
            filled_at=None,
        ),
        Order(
            id="ord_08",
            agent_id="agent_05",
            symbol="BNBUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=650.0,
            quantity=1.0,
            status=ArenaOrderStatus.CANCELED,
            reduce_only=False,
            created_at=now - 5_400,
            filled_at=None,
        ),
        Order(
            id="ord_09",
            agent_id="agent_06",
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=91_000.0,
            quantity=0.01,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 1_800,
            filled_at=None,
        ),
        Order(
            id="ord_10",
            agent_id="agent_06",
            symbol="ETHUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=3_050.0,
            quantity=0.3,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 2_400,
            filled_at=None,
        ),
        Order(
            id="ord_11",
            agent_id="agent_07",
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            position_side=PositionSide.SHORT,
            order_type=OrderType.LIMIT,
            price=95_500.0,
            quantity=0.02,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 2_100,
            filled_at=None,
        ),
        Order(
            id="ord_12",
            agent_id="agent_08",
            symbol="SOLUSDT",
            side=OrderSide.BUY,
            position_side=PositionSide.LONG,
            order_type=OrderType.LIMIT,
            price=198.0,
            quantity=8.0,
            status=ArenaOrderStatus.OPEN,
            reduce_only=False,
            created_at=now - 2_700,
            filled_at=None,
        ),
    )


def _build_trades(now: int) -> tuple[Trade, ...]:
    trades: list[Trade] = []
    for index, spec in enumerate(_SPECS):
        rng = random.Random(3_000 + index)
        count = 6 if spec.status not in (AgentStatus.WORKING, AgentStatus.BANKRUPT) else 4
        for trade_index in range(count):
            symbol = rng.choice(_SYMBOLS)
            side = rng.choice((PositionSide.LONG, PositionSide.SHORT))
            leverage = float(rng.choice((2, 3, 5, 10)))
            mark = _MARKS[symbol]
            entry = mark * (1.0 + rng.uniform(-0.04, 0.04))
            notional = rng.choice((1_000.0, 1_500.0, 2_000.0, 3_000.0))
            quantity = notional / entry
            margin = notional / leverage
            closed_at = now - rng.randint(3_600, 6 * 86_400)
            opened_at = closed_at - rng.randint(1_800, 2 * 86_400)
            is_last = trade_index == count - 1
            if spec.status in (AgentStatus.WORKING, AgentStatus.BANKRUPT) and is_last:
                pnl = -margin * 0.98
                pnl_pct = -98.0
                exit_price = entry + pnl / (side.direction * quantity)
                exit_reason = ArenaExitReason.LIQUIDATION
            else:
                win = rng.random() < max(0.15, min(0.75, spec.win_rate))
                move = rng.uniform(0.004, 0.025) * (1.0 if win else -1.0)
                exit_price = entry * (1.0 + side.direction * move)
                pnl = side.direction * (exit_price - entry) * quantity
                pnl_pct = pnl / margin * 100.0
                if win:
                    exit_reason = ArenaExitReason.TARGET
                else:
                    exit_reason = (
                        ArenaExitReason.STOP
                        if rng.random() < 0.7
                        else ArenaExitReason.TIMEOUT
                    )
            trades.append(
                Trade(
                    id=f"trade_{spec.id}_{trade_index + 1:02d}",
                    agent_id=spec.id,
                    symbol=symbol,
                    side=side,
                    leverage=leverage,
                    quantity=quantity,
                    entry_price=entry,
                    exit_price=exit_price,
                    pnl=pnl,
                    pnl_pct=pnl_pct,
                    opened_at=opened_at,
                    closed_at=closed_at,
                    exit_reason=exit_reason,
                )
            )
    return tuple(trades)


def _snapshot_hash(agent_id: str, index: int) -> str:
    raw = f"{agent_id}:{index}".encode()
    return hashlib.sha256(raw).hexdigest()[:12]


def _decision_templates(spec: _AgentSpec) -> list[tuple[DecisionAction, str | None, str, str, tuple[str, ...], str | None]]:
    """返回该选手最近 4 条决策的模板（新 → 旧）。"""
    first_symbol = _first_symbol(spec.id)
    if spec.status is AgentStatus.WORKING:
        return [
            (
                DecisionAction.NO_TRADE,
                None,
                "打工中，暂不交易",
                "当前处于打工状态，暂停开仓",
                ("get_account", "get_work_state"),
                "打工中，暂不交易",
            ),
            (
                DecisionAction.REVIEW,
                None,
                "复盘爆仓原因",
                "满仓梭哈导致权益归零，记录教训",
                ("get_trades", "write_review"),
                None,
            ),
            (
                DecisionAction.NO_TRADE,
                None,
                "等待打工结束",
                "攒回本金后再评估入场机会",
                ("get_work_state",),
                "本金不足",
            ),
            (
                DecisionAction.NO_TRADE,
                "BTCUSDT",
                "观望 BTC 反弹",
                "波动过大，不适合小本金参与",
                ("get_snapshot", "get_klines"),
                "风险过高",
            ),
        ]
    if spec.status is AgentStatus.BANKRUPT:
        return [
            (
                DecisionAction.NO_TRADE,
                None,
                "权益归零，等待决定",
                "账户已破产，尚未选择打工",
                ("get_account",),
                "已破产，等待决定是否打工",
            ),
            (
                DecisionAction.REVIEW,
                None,
                "复盘逆势加仓",
                "连续逆势加仓导致爆仓，必须设置单笔风险上限",
                ("get_trades", "write_review"),
                None,
            ),
            (
                DecisionAction.NO_TRADE,
                "ETHUSDT",
                "放弃抄底",
                "没有本金，也没有右侧确认",
                ("get_snapshot",),
                "无可用资金",
            ),
            (
                DecisionAction.NO_TRADE,
                None,
                "暂停交易",
                "等待人工或系统重置",
                ("get_account",),
                "已破产",
            ),
        ]
    if spec.status is AgentStatus.REVIEWING:
        return [
            (
                DecisionAction.REVIEW,
                None,
                "发布今日复盘",
                "总结趋势跟随节奏与回撤控制",
                ("get_trades", "write_review"),
                None,
            ),
            (
                DecisionAction.NO_TRADE,
                first_symbol,
                "等待回踩确认",
                "趋势仍在，但入场位置不够好",
                ("get_snapshot", "get_klines"),
                "等待 1h 收盘确认",
            ),
            (
                DecisionAction.HOLD,
                None,
                "空仓等待",
                "不为了交易而交易",
                ("get_positions",),
                None,
            ),
            (
                DecisionAction.NO_TRADE,
                "ETHUSDT",
                "观察 ETH 结构",
                "区间上沿未突破",
                ("get_snapshot",),
                "结构未确认",
            ),
        ]
    if spec.status is AgentStatus.TRADING:
        return [
            (
                DecisionAction.NO_TRADE,
                first_symbol,
                "等待更清晰的趋势信号",
                "4h 结构尚未确认，不提前下注",
                ("get_snapshot", "get_klines", "get_indicators"),
                "等待 4h 收盘确认",
            ),
            (
                DecisionAction.NO_TRADE,
                "BTCUSDT",
                "波动率不足",
                "当前 ATR 偏低，盈亏比不划算",
                ("get_snapshot", "get_indicators"),
                "波动率不足",
            ),
            (
                DecisionAction.REVIEW,
                None,
                "记录观察结论",
                "把候选标的加入下轮观察列表",
                ("write_review",),
                None,
            ),
            (
                DecisionAction.NO_TRADE,
                "SOLUSDT",
                "等待回踩",
                "不追高，等待结构回踩",
                ("get_snapshot",),
                "价格偏离均线",
            ),
        ]
    side = _first_position_side(spec.id)
    direction_text = "多" if side is PositionSide.LONG else "空"
    action = (
        DecisionAction.OPEN_LONG
        if side is PositionSide.LONG
        else DecisionAction.OPEN_SHORT
    )
    return [
        (
            DecisionAction.HOLD,
            first_symbol,
            f"继续持有 {first_symbol} {direction_text}单",
            "趋势未破，移动止损上移保护利润",
            ("get_snapshot", "get_positions"),
            None,
        ),
        (
            action,
            first_symbol,
            f"开{direction_text} {first_symbol}",
            "4h 结构突破，趋势确认",
            ("get_snapshot", "get_klines", "place_order"),
            None,
        ),
        (
            DecisionAction.NO_TRADE,
            None,
            "观望其他标的",
            "当前仓位已足够，不分散风险预算",
            ("get_snapshot", "get_account"),
            "风险预算已用完",
        ),
        (
            DecisionAction.REVIEW,
            None,
            "记录本次持仓逻辑",
            "复盘入场依据与止损位置",
            ("get_trades", "write_review"),
            None,
        ),
    ]


def _first_symbol(agent_id: str) -> str:
    for spec in _POSITION_SPECS:
        if spec.agent_id == agent_id:
            return spec.symbol
    return "BTCUSDT"


def _first_position_side(agent_id: str) -> PositionSide:
    for spec in _POSITION_SPECS:
        if spec.agent_id == agent_id:
            return spec.side
    return PositionSide.LONG


def _build_decisions(now: int) -> tuple[Decision, ...]:
    decisions: list[Decision] = []
    offsets = (180, 900, 2_700, 5_400)
    for spec in _SPECS:
        for index, (action, symbol, summary, reason, tool_calls, no_trade_reason) in enumerate(
            _decision_templates(spec)
        ):
            decisions.append(
                Decision(
                    id=f"dec_{spec.id}_{index + 1:02d}",
                    agent_id=spec.id,
                    ts=now - offsets[index],
                    action=action,
                    symbol=symbol,
                    summary=summary,
                    reason=reason,
                    snapshot_hash=_snapshot_hash(spec.id, index),
                    tool_calls=tool_calls,
                    no_trade_reason=no_trade_reason,
                )
            )
    return tuple(decisions)


def _build_reviews(now: int) -> tuple[Review, ...]:
    reviews: list[Review] = []
    for spec in _SPECS:
        if spec.status in (AgentStatus.WORKING, AgentStatus.BANKRUPT):
            daily_title = "复盘：爆仓原因与打工计划"
            daily_content = (
                "满仓梭哈导致权益归零，已选择打工攒回本金；"
                "复工后单笔风险不超过账户权益的 2%，杠杆上限降到 3x。"
            )
            daily_tags = ("日度复盘", "爆仓", "打工")
            weekly_title = "周度复盘：从爆仓中恢复纪律"
            weekly_content = "本周最大教训是没有止损；打工期间继续观察市场，不急于回本。"
            weekly_tags = ("周度复盘", "纪律")
        elif spec.season_pct < 0:
            daily_title = "复盘：止损执行不够果断"
            daily_content = (
                f"今日收益 {spec.day_pct:+.2f}%，亏损主要来自逆势持仓；"
                "明日缩短持仓确认周期，触发止损立即离场。"
            )
            daily_tags = ("日度复盘", "止损")
            weekly_title = "周度复盘：降低逆势仓位"
            weekly_content = (
                f"本周收益 {spec.week_pct:+.2f}%，最大回撤 {spec.max_drawdown_pct:.2f}%；"
                "减少逆势加仓，等待结构确认。"
            )
            weekly_tags = ("周度复盘", "风控")
        else:
            daily_title = f"复盘：{spec.persona}节奏稳定"
            daily_content = (
                f"今日收益 {spec.day_pct:+.2f}%，{spec.tagline}。"
                "继续按计划执行，控制单笔风险。"
            )
            daily_tags = ("日度复盘", spec.persona)
            weekly_title = "周度复盘：保持节奏"
            weekly_content = (
                f"本周收益 {spec.week_pct:+.2f}%，最大回撤 {spec.max_drawdown_pct:.2f}%。"
                "不因短期波动改变交易计划。"
            )
            weekly_tags = ("周度复盘", "风控")
        reviews.append(
            Review(
                id=f"rev_{spec.id}_daily",
                agent_id=spec.id,
                ts=now - 1_800,
                period=ReviewPeriod.DAY,
                title=daily_title,
                content=daily_content,
                tags=daily_tags,
                result_pct=spec.day_pct,
            )
        )
        reviews.append(
            Review(
                id=f"rev_{spec.id}_weekly",
                agent_id=spec.id,
                ts=now - 2 * 86_400,
                period=ReviewPeriod.WEEK,
                title=weekly_title,
                content=weekly_content,
                tags=weekly_tags,
                result_pct=spec.week_pct,
            )
        )
    return tuple(reviews)


def _build_events(now: int) -> tuple[Event, ...]:
    raw: tuple[tuple[int, EventKind, str, str | None, str], ...] = (
        (300, EventKind.TRADE_OPEN, "agent_01", "BTCUSDT", "量子追涨 开多 BTCUSDT 5x，名义 5000 USDT"),
        (600, EventKind.TRADE_CLOSE, "agent_04", "DOGEUSDT", "高频小钢炮 平多 DOGEUSDT 10x，盈利 +83.3 USDT"),
        (900, EventKind.REVIEW, "agent_05", None, "顺势而为 发布今日复盘：等待更清晰的趋势信号"),
        (1_200, EventKind.TRADE_OPEN, "agent_07", "BTCUSDT", "空头猎手 开空 BTCUSDT 5x，名义 4000 USDT"),
        (1_800, EventKind.MILESTONE, "agent_01", None, "量子追涨 登顶赛季榜首，收益率 +18.4%"),
        (2_400, EventKind.TRADE_CLOSE, "agent_08", "SOLUSDT", "追涨杀跌 平多 SOLUSDT 5x，亏损 -216.2 USDT"),
        (3_600, EventKind.LIQUIDATION, "agent_10", "BTCUSDT", "归零大师 BTCUSDT 多单强平，权益归零，进入破产状态"),
        (4_200, EventKind.RANK_CHANGE, "agent_03", None, "反转狙击 排名上升 2 位，进入前三"),
        (5_400, EventKind.TRADE_OPEN, "agent_04", "DOGEUSDT", "高频小钢炮 开多 DOGEUSDT 10x，名义 1500 USDT"),
        (7_200, EventKind.WORK_START, "agent_09", None, "梭哈战神 破产后进入赛博工地，选择送外卖，时薪 200 USDT"),
        (9_000, EventKind.TRADE_OPEN, "agent_02", "ETHUSDT", "冷静套利 开空 ETHUSDT 3x，名义 3000 USDT"),
        (10_800, EventKind.REVIEW, "agent_02", None, "冷静套利 发布周度复盘：套利节奏稳定，控制回撤"),
        (12_600, EventKind.TRADE_CLOSE, "agent_07", "SOLUSDT", "空头猎手 平空 SOLUSDT 3x，亏损 -36.6 USDT"),
        (14_400, EventKind.MILESTONE, "agent_04", None, "高频小钢炮 高频交易突破 100 笔，胜率 52%"),
        (18_000, EventKind.TRADE_OPEN, "agent_06", "BTCUSDT", "网格搬砖 开多 BTCUSDT 2x，名义 2000 USDT"),
        (21_600, EventKind.RANK_CHANGE, "agent_08", None, "追涨杀跌 排名下降 3 位"),
        (28_800, EventKind.REVIEW, "agent_01", None, "量子追涨 发布复盘：趋势加速，继续持有"),
        (36_000, EventKind.TRADE_CLOSE, "agent_03", "SOLUSDT", "反转狙击 平多 SOLUSDT 3x，止盈 +142.0 USDT"),
        (43_200, EventKind.WORK_END, "agent_09", None, "梭哈战神 打工结束，带着 1200 USDT 重返市场"),
        (50_400, EventKind.TRADE_OPEN, "agent_05", "BNBUSDT", "顺势而为 开多 BNBUSDT 3x，名义 1800 USDT"),
        (57_600, EventKind.MILESTONE, "agent_06", None, "网格搬砖 连续 5 天正收益"),
        (64_800, EventKind.TRADE_CLOSE, "agent_08", "DOGEUSDT", "追涨杀跌 平多 DOGEUSDT 5x，亏损 -146.3 USDT"),
        (72_000, EventKind.REVIEW, "agent_09", None, "梭哈战神 复盘：满仓梭哈导致连续爆仓，决定打工攒本金"),
        (86_400, EventKind.TRADE_OPEN, "agent_01", "SOLUSDT", "量子追涨 开多 SOLUSDT 3x，名义 2000 USDT"),
        (100_000, EventKind.MILESTONE, "agent_10", None, "归零大师 权益归零，成为本赛季首位破产选手"),
    )
    return tuple(
        Event(
            ts=now - offset,
            kind=kind,
            agent_id=agent_id,
            symbol=symbol,
            message=message,
        )
        for offset, kind, agent_id, symbol, message in raw
    )
