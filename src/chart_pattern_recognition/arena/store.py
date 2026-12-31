"""竞技场独立 SQLite 游戏库：整包替换写入与按选手隔离的只读查询。

游戏库与 `trading.db`、研究证据、前向验证台账完全隔离；P0 只由演示数据播种，
后续 tick 引擎写入同一套表，API 契约保持不变。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

from ..trading.enums import OrderSide, OrderType, PositionSide
from .config import (
    DEFAULT_AGENT_MAX_STEPS,
    DEFAULT_AGENT_MODEL_ID,
    DEFAULT_AGENT_PROVIDER_ID,
    DEFAULT_MODELS,
    DEFAULT_PROVIDERS,
    ArenaConfig,
    config_from_dict,
    config_to_dict,
)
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
from .models import (
    Agent,
    AgentConfig,
    ArenaDataset,
    ArenaState,
    Decision,
    EquityPoint,
    Event,
    LLMModel,
    MarketBar,
    Order,
    PeriodStat,
    Position,
    ProviderConfig,
    Review,
    Season,
    Trade,
    WorkRequest,
    WorkState,
)

__all__ = ["ArenaStore"]

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS arena_season (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    day INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    tick_seconds INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS arena_agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    initials TEXT NOT NULL,
    color TEXT NOT NULL,
    model TEXT NOT NULL,
    persona TEXT NOT NULL,
    tagline TEXT NOT NULL,
    status TEXT NOT NULL,
    initial_balance REAL NOT NULL,
    balance REAL NOT NULL,
    equity REAL NOT NULL,
    streak INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS arena_period_stats (
    agent_id TEXT NOT NULL,
    period TEXT NOT NULL,
    pnl REAL NOT NULL,
    pnl_pct REAL NOT NULL,
    max_drawdown_pct REAL NOT NULL,
    win_rate REAL NOT NULL,
    profit_factor REAL NOT NULL,
    trades_count INTEGER NOT NULL,
    previous_rank INTEGER NOT NULL,
    PRIMARY KEY (agent_id, period)
);

CREATE TABLE IF NOT EXISTS arena_equity_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    equity REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_arena_equity_agent
    ON arena_equity_points (agent_id, ts);

CREATE TABLE IF NOT EXISTS arena_benchmark_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    equity REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS arena_positions (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    leverage REAL NOT NULL,
    quantity REAL NOT NULL,
    entry_price REAL NOT NULL,
    mark_price REAL NOT NULL,
    liquidation_price REAL NOT NULL,
    unrealized_pnl REAL NOT NULL,
    opened_at INTEGER NOT NULL,
    entry_fee REAL NOT NULL DEFAULT 0,
    stop_loss REAL,
    take_profit REAL
);
CREATE INDEX IF NOT EXISTS idx_arena_positions_agent
    ON arena_positions (agent_id, opened_at);

CREATE TABLE IF NOT EXISTS arena_orders (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    position_side TEXT NOT NULL,
    order_type TEXT NOT NULL,
    price REAL NOT NULL,
    quantity REAL NOT NULL,
    status TEXT NOT NULL,
    reduce_only INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    filled_at INTEGER,
    filled_price REAL,
    fee REAL NOT NULL DEFAULT 0,
    slippage_cost REAL NOT NULL DEFAULT 0,
    stop_loss REAL,
    take_profit REAL,
    reason TEXT NOT NULL DEFAULT '',
    leverage REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS idx_arena_orders_agent
    ON arena_orders (agent_id, created_at);

CREATE TABLE IF NOT EXISTS arena_trades (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    leverage REAL NOT NULL,
    quantity REAL NOT NULL,
    entry_price REAL NOT NULL,
    exit_price REAL NOT NULL,
    pnl REAL NOT NULL,
    pnl_pct REAL NOT NULL,
    opened_at INTEGER NOT NULL,
    closed_at INTEGER NOT NULL,
    exit_reason TEXT NOT NULL,
    fee REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_arena_trades_agent
    ON arena_trades (agent_id, closed_at);

CREATE TABLE IF NOT EXISTS arena_decisions (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    action TEXT NOT NULL,
    symbol TEXT,
    summary TEXT NOT NULL,
    reason TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    tool_calls_json TEXT NOT NULL,
    no_trade_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_arena_decisions_agent
    ON arena_decisions (agent_id, ts);

CREATE TABLE IF NOT EXISTS arena_reviews (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    period TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    result_pct REAL
);
CREATE INDEX IF NOT EXISTS idx_arena_reviews_agent
    ON arena_reviews (agent_id, ts);

CREATE TABLE IF NOT EXISTS arena_work_states (
    agent_id TEXT PRIMARY KEY,
    job TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ends_at INTEGER NOT NULL,
    wage_per_hour REAL NOT NULL,
    last_paid_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS arena_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    agent_id TEXT,
    symbol TEXT,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_arena_events_ts
    ON arena_events (ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_arena_events_agent
    ON arena_events (agent_id, ts DESC);

CREATE TABLE IF NOT EXISTS arena_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data_mode TEXT NOT NULL,
    world_time INTEGER NOT NULL,
    last_bar_time INTEGER,
    benchmark_start REAL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS arena_bars (
    symbol TEXT NOT NULL,
    ts INTEGER NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    PRIMARY KEY (symbol, ts)
);
CREATE INDEX IF NOT EXISTS idx_arena_bars_symbol_ts
    ON arena_bars (symbol, ts);

CREATE TABLE IF NOT EXISTS arena_agent_configs (
    agent_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    base_url TEXT,
    api_key_env TEXT,
    system_prompt TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    cadence_ticks INTEGER NOT NULL DEFAULT 1,
    temperature REAL,
    max_steps INTEGER NOT NULL DEFAULT 6
);

CREATE TABLE IF NOT EXISTS arena_providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    api_key_env TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    temperature REAL NOT NULL DEFAULT 0.2,
    timeout_seconds REAL NOT NULL DEFAULT 60.0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS arena_models (
    provider_id TEXT NOT NULL,
    id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    temperature REAL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider_id, id)
);

CREATE TABLE IF NOT EXISTS arena_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS arena_work_requests (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    job TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL,
    requested_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS idx_arena_work_requests_status
    ON arena_work_requests (status, requested_at);
"""

_TABLES: tuple[str, ...] = (
    "arena_work_requests",
    "arena_bars",
    "arena_state",
    "arena_events",
    "arena_work_states",
    "arena_reviews",
    "arena_decisions",
    "arena_trades",
    "arena_orders",
    "arena_positions",
    "arena_benchmark_points",
    "arena_equity_points",
    "arena_period_stats",
    "arena_agents",
    "arena_season",
)

_COLUMN_MIGRATIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "arena_positions": (
        ("entry_fee", "REAL NOT NULL DEFAULT 0"),
        ("stop_loss", "REAL"),
        ("take_profit", "REAL"),
    ),
    "arena_orders": (
        ("filled_price", "REAL"),
        ("fee", "REAL NOT NULL DEFAULT 0"),
        ("slippage_cost", "REAL NOT NULL DEFAULT 0"),
        ("stop_loss", "REAL"),
        ("take_profit", "REAL"),
        ("reason", "TEXT NOT NULL DEFAULT ''"),
        ("leverage", "REAL NOT NULL DEFAULT 1.0"),
    ),
    "arena_trades": (("fee", "REAL NOT NULL DEFAULT 0"),),
    "arena_work_states": (("last_paid_at", "INTEGER NOT NULL DEFAULT 0"),),
    "arena_agent_configs": (
        ("temperature", "REAL"),
        ("max_steps", "INTEGER NOT NULL DEFAULT 6"),
    ),
}


class ArenaStore:
    """竞技场游戏库连接；短生命周期使用，调用方负责关闭。"""

    def __init__(self, db_path: str | Path) -> None:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)
        self._migrate_columns()
        self._ensure_config()

    def _migrate_columns(self) -> None:
        """为旧游戏库补齐新增列；已存在则跳过。"""
        for table, columns in _COLUMN_MIGRATIONS.items():
            existing = {
                str(row["name"])
                for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for name, ddl in columns:
                if name not in existing:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def is_empty(self) -> bool:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM arena_agents").fetchone()
        return row is None or int(row["n"]) == 0

    def replace_dataset(self, dataset: ArenaDataset) -> None:
        """整包替换游戏库内容；演示播种与测试构造共用。"""
        conn = self._conn
        with conn:
            for table in _TABLES:
                conn.execute(f"DELETE FROM {table}")
            conn.execute(
                """
                INSERT INTO arena_season (id, name, day, started_at, tick_seconds)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    dataset.season.id,
                    dataset.season.name,
                    dataset.season.day,
                    dataset.season.started_at,
                    dataset.season.tick_seconds,
                ),
            )
            conn.executemany(
                """
                INSERT INTO arena_agents (
                    id, name, initials, color, model, persona, tagline, status,
                    initial_balance, balance, equity, streak, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        agent.id,
                        agent.name,
                        agent.initials,
                        agent.color,
                        agent.model,
                        agent.persona,
                        agent.tagline,
                        agent.status.value,
                        agent.initial_balance,
                        agent.balance,
                        agent.equity,
                        agent.streak,
                        agent.created_at,
                    )
                    for agent in dataset.agents
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_period_stats (
                    agent_id, period, pnl, pnl_pct, max_drawdown_pct, win_rate,
                    profit_factor, trades_count, previous_rank
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        stat.agent_id,
                        stat.period.value,
                        stat.pnl,
                        stat.pnl_pct,
                        stat.max_drawdown_pct,
                        stat.win_rate,
                        stat.profit_factor,
                        stat.trades_count,
                        stat.previous_rank,
                    )
                    for stat in dataset.period_stats
                ],
            )
            conn.executemany(
                "INSERT INTO arena_equity_points (agent_id, ts, equity) VALUES (?, ?, ?)",
                [
                    (agent_id, point.ts, point.equity)
                    for agent_id, points in dataset.equity.items()
                    for point in points
                ],
            )
            conn.executemany(
                "INSERT INTO arena_benchmark_points (ts, equity) VALUES (?, ?)",
                [(point.ts, point.equity) for point in dataset.benchmark],
            )
            conn.executemany(
                """
                INSERT INTO arena_positions (
                    id, agent_id, symbol, side, leverage, quantity, entry_price,
                    mark_price, liquidation_price, unrealized_pnl, opened_at,
                    entry_fee, stop_loss, take_profit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        position.id,
                        position.agent_id,
                        position.symbol,
                        position.side.value,
                        position.leverage,
                        position.quantity,
                        position.entry_price,
                        position.mark_price,
                        position.liquidation_price,
                        position.unrealized_pnl,
                        position.opened_at,
                        position.entry_fee,
                        position.stop_loss,
                        position.take_profit,
                    )
                    for position in dataset.positions
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_orders (
                    id, agent_id, symbol, side, position_side, order_type, price,
                    quantity, status, reduce_only, created_at, filled_at,
                    filled_price, fee, slippage_cost, stop_loss, take_profit,
                    reason, leverage
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        order.id,
                        order.agent_id,
                        order.symbol,
                        order.side.value,
                        order.position_side.value,
                        order.order_type.value,
                        order.price,
                        order.quantity,
                        order.status.value,
                        int(order.reduce_only),
                        order.created_at,
                        order.filled_at,
                        order.filled_price,
                        order.fee,
                        order.slippage_cost,
                        order.stop_loss,
                        order.take_profit,
                        order.reason,
                        order.leverage,
                    )
                    for order in dataset.orders
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_trades (
                    id, agent_id, symbol, side, leverage, quantity, entry_price,
                    exit_price, pnl, pnl_pct, opened_at, closed_at, exit_reason, fee
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        trade.id,
                        trade.agent_id,
                        trade.symbol,
                        trade.side.value,
                        trade.leverage,
                        trade.quantity,
                        trade.entry_price,
                        trade.exit_price,
                        trade.pnl,
                        trade.pnl_pct,
                        trade.opened_at,
                        trade.closed_at,
                        trade.exit_reason.value,
                        trade.fee,
                    )
                    for trade in dataset.trades
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_decisions (
                    id, agent_id, ts, action, symbol, summary, reason,
                    snapshot_hash, tool_calls_json, no_trade_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        decision.id,
                        decision.agent_id,
                        decision.ts,
                        decision.action.value,
                        decision.symbol,
                        decision.summary,
                        decision.reason,
                        decision.snapshot_hash,
                        json.dumps(list(decision.tool_calls), ensure_ascii=False),
                        decision.no_trade_reason,
                    )
                    for decision in dataset.decisions
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_reviews (
                    id, agent_id, ts, period, title, content, tags_json, result_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        review.id,
                        review.agent_id,
                        review.ts,
                        review.period.value,
                        review.title,
                        review.content,
                        json.dumps(list(review.tags), ensure_ascii=False),
                        review.result_pct,
                    )
                    for review in dataset.reviews
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_work_states (
                    agent_id, job, started_at, ends_at, wage_per_hour, last_paid_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        work.agent_id,
                        work.job.value,
                        work.started_at,
                        work.ends_at,
                        work.wage_per_hour,
                        work.last_paid_at,
                    )
                    for work in dataset.work_states
                ],
            )
            conn.executemany(
                """
                INSERT INTO arena_events (ts, kind, agent_id, symbol, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        event.ts,
                        event.kind.value,
                        event.agent_id,
                        event.symbol,
                        event.message,
                    )
                    for event in dataset.events
                ],
            )
        self._ensure_agent_configs()

    def season(self) -> Season | None:
        row = self._conn.execute("SELECT * FROM arena_season LIMIT 1").fetchone()
        if row is None:
            return None
        return Season(
            id=str(row["id"]),
            name=str(row["name"]),
            day=int(row["day"]),
            started_at=int(row["started_at"]),
            tick_seconds=int(row["tick_seconds"]),
        )

    def list_agents(self) -> list[Agent]:
        rows = self._conn.execute("SELECT * FROM arena_agents ORDER BY id").fetchall()
        return [_agent_from_row(row) for row in rows]

    def get_agent(self, agent_id: str) -> Agent | None:
        row = self._conn.execute(
            "SELECT * FROM arena_agents WHERE id = ?", (agent_id,)
        ).fetchone()
        return None if row is None else _agent_from_row(row)

    def list_period_stats(self, period: LeaderboardPeriod) -> list[PeriodStat]:
        rows = self._conn.execute(
            "SELECT * FROM arena_period_stats WHERE period = ? ORDER BY agent_id",
            (period.value,),
        ).fetchall()
        return [
            PeriodStat(
                agent_id=str(row["agent_id"]),
                period=LeaderboardPeriod(str(row["period"])),
                pnl=float(row["pnl"]),
                pnl_pct=float(row["pnl_pct"]),
                max_drawdown_pct=float(row["max_drawdown_pct"]),
                win_rate=float(row["win_rate"]),
                profit_factor=float(row["profit_factor"]),
                trades_count=int(row["trades_count"]),
                previous_rank=int(row["previous_rank"]),
            )
            for row in rows
        ]

    def list_equity(self, agent_id: str) -> list[EquityPoint]:
        rows = self._conn.execute(
            """
            SELECT ts, equity FROM arena_equity_points
            WHERE agent_id = ? ORDER BY ts ASC, id ASC
            """,
            (agent_id,),
        ).fetchall()
        return [_equity_point(row) for row in rows]

    def list_benchmark(self) -> list[EquityPoint]:
        rows = self._conn.execute(
            "SELECT ts, equity FROM arena_benchmark_points ORDER BY ts ASC, id ASC"
        ).fetchall()
        return [_equity_point(row) for row in rows]

    def list_positions(self, agent_id: str) -> list[Position]:
        rows = self._conn.execute(
            """
            SELECT * FROM arena_positions
            WHERE agent_id = ? ORDER BY opened_at ASC, id ASC
            """,
            (agent_id,),
        ).fetchall()
        return [_position_from_row(row) for row in rows]

    def list_all_positions(self) -> list[Position]:
        rows = self._conn.execute(
            "SELECT * FROM arena_positions ORDER BY agent_id ASC, symbol ASC"
        ).fetchall()
        return [_position_from_row(row) for row in rows]

    def list_orders(self, agent_id: str, limit: int = 20) -> list[Order]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            """
            SELECT * FROM arena_orders
            WHERE agent_id = ? ORDER BY created_at DESC, id ASC LIMIT ?
            """,
            (agent_id, limit),
        ).fetchall()
        return [_order_from_row(row) for row in rows]

    def list_trades(self, agent_id: str, limit: int = 50) -> list[Trade]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            """
            SELECT * FROM arena_trades
            WHERE agent_id = ? ORDER BY closed_at DESC, id ASC LIMIT ?
            """,
            (agent_id, limit),
        ).fetchall()
        return [_trade_from_row(row) for row in rows]

    def list_decisions(self, agent_id: str, limit: int = 20) -> list[Decision]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            """
            SELECT * FROM arena_decisions
            WHERE agent_id = ? ORDER BY ts DESC, id ASC LIMIT ?
            """,
            (agent_id, limit),
        ).fetchall()
        return [
            Decision(
                id=str(row["id"]),
                agent_id=str(row["agent_id"]),
                ts=int(row["ts"]),
                action=DecisionAction(str(row["action"])),
                symbol=None if row["symbol"] is None else str(row["symbol"]),
                summary=str(row["summary"]),
                reason=str(row["reason"]),
                snapshot_hash=str(row["snapshot_hash"]),
                tool_calls=_json_strings(str(row["tool_calls_json"])),
                no_trade_reason=None
                if row["no_trade_reason"] is None
                else str(row["no_trade_reason"]),
            )
            for row in rows
        ]

    def list_reviews(self, agent_id: str, limit: int = 10) -> list[Review]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            """
            SELECT * FROM arena_reviews
            WHERE agent_id = ? ORDER BY ts DESC, id ASC LIMIT ?
            """,
            (agent_id, limit),
        ).fetchall()
        return [
            Review(
                id=str(row["id"]),
                agent_id=str(row["agent_id"]),
                ts=int(row["ts"]),
                period=ReviewPeriod(str(row["period"])),
                title=str(row["title"]),
                content=str(row["content"]),
                tags=_json_strings(str(row["tags_json"])),
                result_pct=None
                if row["result_pct"] is None
                else float(row["result_pct"]),
            )
            for row in rows
        ]

    def get_work(self, agent_id: str) -> WorkState | None:
        row = self._conn.execute(
            "SELECT * FROM arena_work_states WHERE agent_id = ?", (agent_id,)
        ).fetchone()
        return None if row is None else _work_from_row(row)

    def list_work_states(self) -> list[WorkState]:
        rows = self._conn.execute(
            "SELECT * FROM arena_work_states ORDER BY agent_id"
        ).fetchall()
        return [_work_from_row(row) for row in rows]

    def list_events(
        self, limit: int = 30, agent_id: str | None = None
    ) -> list[Event]:
        if limit <= 0:
            return []
        base = """
            SELECT e.id, e.ts, e.kind, e.agent_id, e.symbol, e.message,
                   COALESCE(a.name, '') AS agent_name,
                   COALESCE(a.color, '') AS agent_color
            FROM arena_events e
            LEFT JOIN arena_agents a ON a.id = e.agent_id
        """
        if agent_id is None:
            rows = self._conn.execute(
                f"{base} ORDER BY e.ts DESC, e.id DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = self._conn.execute(
                f"{base} WHERE e.agent_id = ? ORDER BY e.ts DESC, e.id DESC LIMIT ?",
                (agent_id, limit),
            ).fetchall()
        return [
            Event(
                id=int(row["id"]),
                ts=int(row["ts"]),
                kind=EventKind(str(row["kind"])),
                agent_id=None if row["agent_id"] is None else str(row["agent_id"]),
                agent_name=str(row["agent_name"]),
                agent_color=str(row["agent_color"]),
                symbol=None if row["symbol"] is None else str(row["symbol"]),
                message=str(row["message"]),
            )
            for row in rows
        ]

    # ---------- live 引擎与工具网关写入 ----------

    def clear_all(self) -> None:
        """清空全部游戏库表（live 初始化/重置用）。"""
        with self._conn:
            for table in _TABLES:
                self._conn.execute(f"DELETE FROM {table}")

    def save_season(self, season: Season) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM arena_season")
            self._conn.execute(
                """
                INSERT INTO arena_season (id, name, day, started_at, tick_seconds)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    season.id,
                    season.name,
                    season.day,
                    season.started_at,
                    season.tick_seconds,
                ),
            )

    def insert_agent(self, agent: Agent) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_agents (
                    id, name, initials, color, model, persona, tagline, status,
                    initial_balance, balance, equity, streak, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    agent.id,
                    agent.name,
                    agent.initials,
                    agent.color,
                    agent.model,
                    agent.persona,
                    agent.tagline,
                    agent.status.value,
                    agent.initial_balance,
                    agent.balance,
                    agent.equity,
                    agent.streak,
                    agent.created_at,
                ),
            )

    def update_agent(self, agent: Agent) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE arena_agents SET
                    name = ?, initials = ?, color = ?, model = ?, persona = ?,
                    tagline = ?, status = ?, initial_balance = ?, balance = ?,
                    equity = ?, streak = ?, created_at = ?
                WHERE id = ?
                """,
                (
                    agent.name,
                    agent.initials,
                    agent.color,
                    agent.model,
                    agent.persona,
                    agent.tagline,
                    agent.status.value,
                    agent.initial_balance,
                    agent.balance,
                    agent.equity,
                    agent.streak,
                    agent.created_at,
                    agent.id,
                ),
            )

    def state(self) -> ArenaState | None:
        row = self._conn.execute(
            "SELECT * FROM arena_state WHERE id = 1"
        ).fetchone()
        if row is None:
            return None
        return ArenaState(
            data_mode=ArenaDataMode(str(row["data_mode"])),
            world_time=int(row["world_time"]),
            last_bar_time=None
            if row["last_bar_time"] is None
            else int(row["last_bar_time"]),
            benchmark_start=None
            if row["benchmark_start"] is None
            else float(row["benchmark_start"]),
            updated_at=int(row["updated_at"]),
        )

    def save_state(self, state: ArenaState) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_state (
                    id, data_mode, world_time, last_bar_time, benchmark_start,
                    updated_at
                ) VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    data_mode = excluded.data_mode,
                    world_time = excluded.world_time,
                    last_bar_time = excluded.last_bar_time,
                    benchmark_start = excluded.benchmark_start,
                    updated_at = excluded.updated_at
                """,
                (
                    state.data_mode.value,
                    state.world_time,
                    state.last_bar_time,
                    state.benchmark_start,
                    state.updated_at,
                ),
            )

    def upsert_bars(self, bars: Sequence[MarketBar]) -> None:
        if not bars:
            return
        with self._conn:
            self._conn.executemany(
                """
                INSERT INTO arena_bars (symbol, ts, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, ts) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume
                """,
                [
                    (
                        bar.symbol,
                        bar.ts,
                        bar.open,
                        bar.high,
                        bar.low,
                        bar.close,
                        bar.volume,
                    )
                    for bar in bars
                ],
            )

    def list_bars(self, symbol: str, limit: int | None = None) -> list[MarketBar]:
        if limit is not None and limit <= 0:
            return []
        if limit is None:
            rows = self._conn.execute(
                """
                SELECT * FROM arena_bars WHERE symbol = ?
                ORDER BY ts ASC
                """,
                (symbol,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM arena_bars WHERE symbol = ?
                    ORDER BY ts DESC LIMIT ?
                ) ORDER BY ts ASC
                """,
                (symbol, limit),
            ).fetchall()
        return [
            MarketBar(
                symbol=str(row["symbol"]),
                ts=int(row["ts"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row["volume"]),
            )
            for row in rows
        ]

    def upsert_position(self, position: Position) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_positions (
                    id, agent_id, symbol, side, leverage, quantity, entry_price,
                    mark_price, liquidation_price, unrealized_pnl, opened_at,
                    entry_fee, stop_loss, take_profit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    agent_id = excluded.agent_id,
                    symbol = excluded.symbol,
                    side = excluded.side,
                    leverage = excluded.leverage,
                    quantity = excluded.quantity,
                    entry_price = excluded.entry_price,
                    mark_price = excluded.mark_price,
                    liquidation_price = excluded.liquidation_price,
                    unrealized_pnl = excluded.unrealized_pnl,
                    opened_at = excluded.opened_at,
                    entry_fee = excluded.entry_fee,
                    stop_loss = excluded.stop_loss,
                    take_profit = excluded.take_profit
                """,
                (
                    position.id,
                    position.agent_id,
                    position.symbol,
                    position.side.value,
                    position.leverage,
                    position.quantity,
                    position.entry_price,
                    position.mark_price,
                    position.liquidation_price,
                    position.unrealized_pnl,
                    position.opened_at,
                    position.entry_fee,
                    position.stop_loss,
                    position.take_profit,
                ),
            )

    def delete_position(self, agent_id: str, symbol: str) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM arena_positions WHERE agent_id = ? AND symbol = ?",
                (agent_id, symbol),
            )

    def insert_order(self, order: Order) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_orders (
                    id, agent_id, symbol, side, position_side, order_type, price,
                    quantity, status, reduce_only, created_at, filled_at,
                    filled_price, fee, slippage_cost, stop_loss, take_profit,
                    reason, leverage
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _order_params(order),
            )

    def update_order(self, order: Order) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE arena_orders SET
                    symbol = ?, side = ?, position_side = ?, order_type = ?,
                    price = ?, quantity = ?, status = ?, reduce_only = ?,
                    created_at = ?, filled_at = ?, filled_price = ?, fee = ?,
                    slippage_cost = ?, stop_loss = ?, take_profit = ?,
                    reason = ?, leverage = ?
                WHERE id = ? AND agent_id = ?
                """,
                (
                    order.symbol,
                    order.side.value,
                    order.position_side.value,
                    order.order_type.value,
                    order.price,
                    order.quantity,
                    order.status.value,
                    int(order.reduce_only),
                    order.created_at,
                    order.filled_at,
                    order.filled_price,
                    order.fee,
                    order.slippage_cost,
                    order.stop_loss,
                    order.take_profit,
                    order.reason,
                    order.leverage,
                    order.id,
                    order.agent_id,
                ),
            )

    def get_order(self, order_id: str) -> Order | None:
        row = self._conn.execute(
            "SELECT * FROM arena_orders WHERE id = ?", (order_id,)
        ).fetchone()
        return None if row is None else _order_from_row(row)

    def list_open_orders(self) -> list[Order]:
        rows = self._conn.execute(
            """
            SELECT * FROM arena_orders WHERE status = 'open'
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
        return [_order_from_row(row) for row in rows]

    def insert_trade(self, trade: Trade) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_trades (
                    id, agent_id, symbol, side, leverage, quantity, entry_price,
                    exit_price, pnl, pnl_pct, opened_at, closed_at, exit_reason, fee
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade.id,
                    trade.agent_id,
                    trade.symbol,
                    trade.side.value,
                    trade.leverage,
                    trade.quantity,
                    trade.entry_price,
                    trade.exit_price,
                    trade.pnl,
                    trade.pnl_pct,
                    trade.opened_at,
                    trade.closed_at,
                    trade.exit_reason.value,
                    trade.fee,
                ),
            )

    def list_all_trades(self) -> list[Trade]:
        rows = self._conn.execute(
            "SELECT * FROM arena_trades ORDER BY closed_at ASC, id ASC"
        ).fetchall()
        return [_trade_from_row(row) for row in rows]

    def insert_event(self, event: Event) -> int:
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO arena_events (ts, kind, agent_id, symbol, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event.ts,
                    event.kind.value,
                    event.agent_id,
                    event.symbol,
                    event.message,
                ),
            )
            return int(cursor.lastrowid or 0)

    def insert_equity_point(self, agent_id: str, ts: int, equity: float) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO arena_equity_points (agent_id, ts, equity) VALUES (?, ?, ?)",
                (agent_id, ts, equity),
            )

    def insert_benchmark_point(self, ts: int, equity: float) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO arena_benchmark_points (ts, equity) VALUES (?, ?)",
                (ts, equity),
            )

    def prune_equity_points(self, agent_id: str, before_ts: int) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM arena_equity_points WHERE agent_id = ? AND ts < ?",
                (agent_id, before_ts),
            )

    def prune_benchmark_points(self, before_ts: int) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM arena_benchmark_points WHERE ts < ?", (before_ts,)
            )

    def upsert_period_stat(self, stat: PeriodStat) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_period_stats (
                    agent_id, period, pnl, pnl_pct, max_drawdown_pct, win_rate,
                    profit_factor, trades_count, previous_rank
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id, period) DO UPDATE SET
                    pnl = excluded.pnl,
                    pnl_pct = excluded.pnl_pct,
                    max_drawdown_pct = excluded.max_drawdown_pct,
                    win_rate = excluded.win_rate,
                    profit_factor = excluded.profit_factor,
                    trades_count = excluded.trades_count,
                    previous_rank = excluded.previous_rank
                """,
                (
                    stat.agent_id,
                    stat.period.value,
                    stat.pnl,
                    stat.pnl_pct,
                    stat.max_drawdown_pct,
                    stat.win_rate,
                    stat.profit_factor,
                    stat.trades_count,
                    stat.previous_rank,
                ),
            )

    def insert_decision(self, decision: Decision) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_decisions (
                    id, agent_id, ts, action, symbol, summary, reason,
                    snapshot_hash, tool_calls_json, no_trade_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.id,
                    decision.agent_id,
                    decision.ts,
                    decision.action.value,
                    decision.symbol,
                    decision.summary,
                    decision.reason,
                    decision.snapshot_hash,
                    json.dumps(list(decision.tool_calls), ensure_ascii=False),
                    decision.no_trade_reason,
                ),
            )

    def insert_review(self, review: Review) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_reviews (
                    id, agent_id, ts, period, title, content, tags_json, result_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    review.id,
                    review.agent_id,
                    review.ts,
                    review.period.value,
                    review.title,
                    review.content,
                    json.dumps(list(review.tags), ensure_ascii=False),
                    review.result_pct,
                ),
            )

    def upsert_work_state(self, work: WorkState) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_work_states (
                    agent_id, job, started_at, ends_at, wage_per_hour, last_paid_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    job = excluded.job,
                    started_at = excluded.started_at,
                    ends_at = excluded.ends_at,
                    wage_per_hour = excluded.wage_per_hour,
                    last_paid_at = excluded.last_paid_at
                """,
                (
                    work.agent_id,
                    work.job.value,
                    work.started_at,
                    work.ends_at,
                    work.wage_per_hour,
                    work.last_paid_at,
                ),
            )

    def delete_work_state(self, agent_id: str) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM arena_work_states WHERE agent_id = ?", (agent_id,)
            )

    def insert_work_request(self, request: WorkRequest) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_work_requests (
                    id, agent_id, job, duration_seconds, requested_at, status
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    request.id,
                    request.agent_id,
                    request.job.value,
                    request.duration_seconds,
                    request.requested_at,
                    request.status.value,
                ),
            )

    def list_pending_work_requests(self) -> list[WorkRequest]:
        rows = self._conn.execute(
            """
            SELECT * FROM arena_work_requests WHERE status = 'pending'
            ORDER BY requested_at ASC, id ASC
            """
        ).fetchall()
        return [_work_request_from_row(row) for row in rows]

    def update_work_request_status(
        self, request_id: str, status: WorkRequestStatus
    ) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE arena_work_requests SET status = ? WHERE id = ?",
                (status.value, request_id),
            )

    def list_agent_configs(self) -> list[AgentConfig]:
        rows = self._conn.execute(
            "SELECT * FROM arena_agent_configs ORDER BY agent_id"
        ).fetchall()
        return [_agent_config_from_row(row) for row in rows]

    def get_agent_config(self, agent_id: str) -> AgentConfig | None:
        row = self._conn.execute(
            "SELECT * FROM arena_agent_configs WHERE agent_id = ?", (agent_id,)
        ).fetchone()
        return None if row is None else _agent_config_from_row(row)

    def save_agent_config(self, config: AgentConfig) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_agent_configs (
                    agent_id, provider, model, system_prompt, enabled,
                    cadence_ticks, temperature, max_steps
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    provider = excluded.provider,
                    model = excluded.model,
                    system_prompt = excluded.system_prompt,
                    enabled = excluded.enabled,
                    cadence_ticks = excluded.cadence_ticks,
                    temperature = excluded.temperature,
                    max_steps = excluded.max_steps
                """,
                (
                    config.agent_id,
                    config.provider,
                    config.model,
                    config.system_prompt,
                    int(config.enabled),
                    config.cadence_ticks,
                    config.temperature,
                    config.max_steps,
                ),
            )

    # ---------- LLM 提供商 / 模型注册表与设置 ----------

    def list_providers(self) -> list[ProviderConfig]:
        rows = self._conn.execute(
            "SELECT * FROM arena_providers ORDER BY id"
        ).fetchall()
        return [_provider_from_row(row) for row in rows]

    def get_provider(self, provider_id: str) -> ProviderConfig | None:
        row = self._conn.execute(
            "SELECT * FROM arena_providers WHERE id = ?", (provider_id,)
        ).fetchone()
        return None if row is None else _provider_from_row(row)

    def save_provider(self, provider: ProviderConfig) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_providers (
                    id, name, base_url, api_key_env, enabled, temperature,
                    timeout_seconds, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    base_url = excluded.base_url,
                    api_key_env = excluded.api_key_env,
                    enabled = excluded.enabled,
                    temperature = excluded.temperature,
                    timeout_seconds = excluded.timeout_seconds,
                    updated_at = excluded.updated_at
                """,
                (
                    provider.id,
                    provider.name,
                    provider.base_url,
                    provider.api_key_env,
                    int(provider.enabled),
                    provider.temperature,
                    provider.timeout_seconds,
                    provider.updated_at,
                ),
            )

    def delete_provider(self, provider_id: str) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM arena_models WHERE provider_id = ?", (provider_id,)
            )
            self._conn.execute(
                "DELETE FROM arena_providers WHERE id = ?", (provider_id,)
            )

    def list_models(self, provider_id: str | None = None) -> list[LLMModel]:
        if provider_id is None:
            rows = self._conn.execute(
                """
                SELECT * FROM arena_models
                ORDER BY provider_id ASC, sort_order ASC, id ASC
                """
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM arena_models WHERE provider_id = ?
                ORDER BY sort_order ASC, id ASC
                """,
                (provider_id,),
            ).fetchall()
        return [_model_from_row(row) for row in rows]

    def get_model(self, provider_id: str, model_id: str) -> LLMModel | None:
        row = self._conn.execute(
            "SELECT * FROM arena_models WHERE provider_id = ? AND id = ?",
            (provider_id, model_id),
        ).fetchone()
        return None if row is None else _model_from_row(row)

    def save_model(self, model: LLMModel) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_models (
                    provider_id, id, model_name, display_name, enabled,
                    temperature, sort_order, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider_id, id) DO UPDATE SET
                    model_name = excluded.model_name,
                    display_name = excluded.display_name,
                    enabled = excluded.enabled,
                    temperature = excluded.temperature,
                    sort_order = excluded.sort_order,
                    updated_at = excluded.updated_at
                """,
                (
                    model.provider_id,
                    model.id,
                    model.model_name,
                    model.display_name,
                    int(model.enabled),
                    model.temperature,
                    model.sort_order,
                    model.updated_at,
                ),
            )

    def delete_model(self, provider_id: str, model_id: str) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM arena_models WHERE provider_id = ? AND id = ?",
                (provider_id, model_id),
            )

    def get_setting(self, key: str) -> tuple[str, int] | None:
        row = self._conn.execute(
            "SELECT value_json, updated_at FROM arena_settings WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return str(row["value_json"]), int(row["updated_at"])

    def set_setting(self, key: str, value_json: str, updated_at: int) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO arena_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, value_json, updated_at),
            )

    def load_engine_config(self) -> ArenaConfig | None:
        entry = self.get_setting("engine")
        if entry is None:
            return None
        try:
            parsed: object = json.loads(entry[0])
        except ValueError:
            logger.warning("arena_settings.engine 不是合法 JSON，回退默认配置")
            return None
        if not isinstance(parsed, dict):
            logger.warning("arena_settings.engine 不是对象，回退默认配置")
            return None
        try:
            return config_from_dict(cast(dict[str, object], parsed))
        except (TypeError, ValueError) as exc:
            logger.warning("arena_settings.engine 配置非法，回退默认配置：%s", exc)
            return None

    def save_engine_config(self, config: ArenaConfig, *, updated_at: int) -> None:
        self.set_setting(
            "engine",
            json.dumps(config_to_dict(config), ensure_ascii=False),
            updated_at,
        )

    def _ensure_config(self) -> None:
        """首次打开时播种默认提供商/模型，并修复缺失或失效的选手配置。"""
        now = int(time.time())
        if self.get_setting("config_seeded") is None:
            for provider in DEFAULT_PROVIDERS:
                self.save_provider(replace(provider, updated_at=now))
            for model in DEFAULT_MODELS:
                self.save_model(replace(model, updated_at=now))
            self.set_setting("config_seeded", json.dumps(True), now)
        self._ensure_agent_configs()

    def _ensure_agent_configs(self) -> None:
        agents = self.list_agents()
        if not agents:
            return
        providers = {provider.id: provider for provider in self.list_providers()}
        if not providers:
            return
        fallback = self._fallback_assignment(providers)
        for agent in agents:
            config = self.get_agent_config(agent.id)
            if config is not None and config.provider in providers:
                models = self.list_models(config.provider)
                if models and self.get_model(config.provider, config.model) is not None:
                    continue
                if models:
                    preferred = next(
                        (item for item in models if item.id == DEFAULT_AGENT_MODEL_ID),
                        models[0],
                    )
                    self.save_agent_config(replace(config, model=preferred.id))
                    continue
            if fallback is None:
                continue
            provider_id, model_id = fallback
            if config is None:
                config = AgentConfig(
                    agent_id=agent.id,
                    provider=provider_id,
                    model=model_id,
                    system_prompt=None,
                    enabled=True,
                    cadence_ticks=1,
                    temperature=None,
                    max_steps=DEFAULT_AGENT_MAX_STEPS,
                )
            else:
                config = replace(config, provider=provider_id, model=model_id)
            self.save_agent_config(config)

    def _fallback_assignment(
        self, providers: dict[str, ProviderConfig]
    ) -> tuple[str, str] | None:
        ordered = [DEFAULT_AGENT_PROVIDER_ID, *sorted(providers)]
        seen: set[str] = set()
        for provider_id in ordered:
            if provider_id in seen or provider_id not in providers:
                continue
            seen.add(provider_id)
            models = self.list_models(provider_id)
            if not models:
                continue
            preferred = next(
                (item for item in models if item.id == DEFAULT_AGENT_MODEL_ID),
                models[0],
            )
            return provider_id, preferred.id
        return None


def _order_params(order: Order) -> tuple[object, ...]:
    return (
        order.id,
        order.agent_id,
        order.symbol,
        order.side.value,
        order.position_side.value,
        order.order_type.value,
        order.price,
        order.quantity,
        order.status.value,
        int(order.reduce_only),
        order.created_at,
        order.filled_at,
        order.filled_price,
        order.fee,
        order.slippage_cost,
        order.stop_loss,
        order.take_profit,
        order.reason,
        order.leverage,
    )


def _position_from_row(row: sqlite3.Row) -> Position:
    return Position(
        id=str(row["id"]),
        agent_id=str(row["agent_id"]),
        symbol=str(row["symbol"]),
        side=PositionSide(str(row["side"])),
        leverage=float(row["leverage"]),
        quantity=float(row["quantity"]),
        entry_price=float(row["entry_price"]),
        mark_price=float(row["mark_price"]),
        liquidation_price=float(row["liquidation_price"]),
        unrealized_pnl=float(row["unrealized_pnl"]),
        opened_at=int(row["opened_at"]),
        entry_fee=float(row["entry_fee"]),
        stop_loss=None if row["stop_loss"] is None else float(row["stop_loss"]),
        take_profit=None
        if row["take_profit"] is None
        else float(row["take_profit"]),
    )


def _order_from_row(row: sqlite3.Row) -> Order:
    return Order(
        id=str(row["id"]),
        agent_id=str(row["agent_id"]),
        symbol=str(row["symbol"]),
        side=OrderSide(str(row["side"])),
        position_side=PositionSide(str(row["position_side"])),
        order_type=OrderType(str(row["order_type"])),
        price=float(row["price"]),
        quantity=float(row["quantity"]),
        status=ArenaOrderStatus(str(row["status"])),
        reduce_only=bool(row["reduce_only"]),
        created_at=int(row["created_at"]),
        filled_at=None if row["filled_at"] is None else int(row["filled_at"]),
        filled_price=None
        if row["filled_price"] is None
        else float(row["filled_price"]),
        fee=float(row["fee"]),
        slippage_cost=float(row["slippage_cost"]),
        stop_loss=None if row["stop_loss"] is None else float(row["stop_loss"]),
        take_profit=None
        if row["take_profit"] is None
        else float(row["take_profit"]),
        reason=str(row["reason"]),
        leverage=float(row["leverage"]),
    )


def _trade_from_row(row: sqlite3.Row) -> Trade:
    return Trade(
        id=str(row["id"]),
        agent_id=str(row["agent_id"]),
        symbol=str(row["symbol"]),
        side=PositionSide(str(row["side"])),
        leverage=float(row["leverage"]),
        quantity=float(row["quantity"]),
        entry_price=float(row["entry_price"]),
        exit_price=float(row["exit_price"]),
        pnl=float(row["pnl"]),
        pnl_pct=float(row["pnl_pct"]),
        opened_at=int(row["opened_at"]),
        closed_at=int(row["closed_at"]),
        exit_reason=ArenaExitReason(str(row["exit_reason"])),
        fee=float(row["fee"]),
    )


def _work_request_from_row(row: sqlite3.Row) -> WorkRequest:
    return WorkRequest(
        id=str(row["id"]),
        agent_id=str(row["agent_id"]),
        job=WorkJob(str(row["job"])),
        duration_seconds=int(row["duration_seconds"]),
        requested_at=int(row["requested_at"]),
        status=WorkRequestStatus(str(row["status"])),
    )


def _agent_config_from_row(row: sqlite3.Row) -> AgentConfig:
    return AgentConfig(
        agent_id=str(row["agent_id"]),
        provider=str(row["provider"]),
        model=str(row["model"]),
        system_prompt=None
        if row["system_prompt"] is None
        else str(row["system_prompt"]),
        enabled=bool(row["enabled"]),
        cadence_ticks=int(row["cadence_ticks"]),
        temperature=None
        if row["temperature"] is None
        else float(row["temperature"]),
        max_steps=int(row["max_steps"]),
    )


def _provider_from_row(row: sqlite3.Row) -> ProviderConfig:
    return ProviderConfig(
        id=str(row["id"]),
        name=str(row["name"]),
        base_url=str(row["base_url"]),
        api_key_env=str(row["api_key_env"]),
        enabled=bool(row["enabled"]),
        temperature=float(row["temperature"]),
        timeout_seconds=float(row["timeout_seconds"]),
        updated_at=int(row["updated_at"]),
    )


def _model_from_row(row: sqlite3.Row) -> LLMModel:
    return LLMModel(
        provider_id=str(row["provider_id"]),
        id=str(row["id"]),
        model_name=str(row["model_name"]),
        display_name=str(row["display_name"]),
        enabled=bool(row["enabled"]),
        temperature=None
        if row["temperature"] is None
        else float(row["temperature"]),
        sort_order=int(row["sort_order"]),
        updated_at=int(row["updated_at"]),
    )


def _agent_from_row(row: sqlite3.Row) -> Agent:
    return Agent(
        id=str(row["id"]),
        name=str(row["name"]),
        initials=str(row["initials"]),
        color=str(row["color"]),
        model=str(row["model"]),
        persona=str(row["persona"]),
        tagline=str(row["tagline"]),
        status=AgentStatus(str(row["status"])),
        initial_balance=float(row["initial_balance"]),
        balance=float(row["balance"]),
        equity=float(row["equity"]),
        streak=int(row["streak"]),
        created_at=int(row["created_at"]),
    )


def _equity_point(row: sqlite3.Row) -> EquityPoint:
    return EquityPoint(ts=int(row["ts"]), equity=float(row["equity"]))


def _work_from_row(row: sqlite3.Row) -> WorkState:
    return WorkState(
        agent_id=str(row["agent_id"]),
        job=WorkJob(str(row["job"])),
        started_at=int(row["started_at"]),
        ends_at=int(row["ends_at"]),
        wage_per_hour=float(row["wage_per_hour"]),
        last_paid_at=int(row["last_paid_at"]),
    )


def _json_strings(raw: str) -> tuple[str, ...]:
    parsed = cast(Sequence[object], json.loads(raw))
    return tuple(str(item) for item in parsed)
