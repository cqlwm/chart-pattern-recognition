"""L6 交易账本：SQLite schema、事务化写入与只读查询。

单写者约定：`TradingLedger` 由交易运行时持有；API 只使用 `TradingReader` 与
`TradingLedger.submit_command` / `create_account`，不写订单、成交与持仓。
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from ..core.instruments import Instrument, Market
from .enums import (
    AccountKind,
    AccountStatus,
    CommandAction,
    CommandStatus,
    DesiredState,
    ExitReason,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionStatus,
    RunStatus,
)
from .errors import TradingConflict, TradingNotFound, TradingValidationError
from .models import (
    Account,
    Command,
    EquitySnapshot,
    Fill,
    Order,
    Position,
    RuntimeHeartbeat,
    StrategyRun,
    new_account_id,
    new_command_id,
    new_run_id,
    utc_now,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    venue TEXT NOT NULL,
    market TEXT NOT NULL,
    label TEXT NOT NULL,
    status TEXT NOT NULL,
    initial_balance REAL NOT NULL,
    balance REAL NOT NULL,
    credential_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS strategy_runs (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    instrument TEXT NOT NULL,
    market TEXT NOT NULL,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    params_json TEXT NOT NULL,
    per_order_notional REAL NOT NULL,
    qty_step REAL NOT NULL,
    min_notional REAL NOT NULL,
    fee REAL NOT NULL,
    slippage REAL NOT NULL,
    max_bars INTEGER NOT NULL,
    status TEXT NOT NULL,
    desired_state TEXT NOT NULL,
    last_bar_time INTEGER,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_active
    ON strategy_runs(account_id, instrument)
    WHERE status IN ('running', 'paused');

CREATE TABLE IF NOT EXISTS positions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    instrument TEXT NOT NULL,
    market TEXT NOT NULL,
    symbol TEXT NOT NULL,
    position_side TEXT NOT NULL,
    quantity REAL NOT NULL,
    entry_price REAL NOT NULL,
    entry_fee REAL NOT NULL,
    entry_time INTEGER NOT NULL,
    status TEXT NOT NULL,
    exit_price REAL,
    exit_time INTEGER,
    exit_reason TEXT,
    realized_pnl REAL NOT NULL,
    fees REAL NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_open
    ON positions(account_id, instrument)
    WHERE status = 'open';

CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    instrument TEXT NOT NULL,
    market TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    position_side TEXT NOT NULL,
    type TEXT NOT NULL,
    quantity REAL NOT NULL,
    reference_price REAL NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    signal_bar_time INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_run ON orders(run_id, created_at);

CREATE TABLE IF NOT EXISTS fills (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    price REAL NOT NULL,
    fee REAL NOT NULL,
    slippage_cost REAL NOT NULL,
    realized_pnl REAL NOT NULL,
    ts INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fills_run ON fills(run_id, ts);

CREATE TABLE IF NOT EXISTS commands (
    id TEXT PRIMARY KEY,
    account_id TEXT,
    run_id TEXT,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    params_json TEXT NOT NULL,
    result TEXT,
    idempotency_key TEXT,
    requested_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_commands_idem
    ON commands(idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS equity_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    balance REAL NOT NULL,
    margin_used REAL NOT NULL,
    unrealized REAL NOT NULL,
    equity REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_equity_account ON equity_snapshots(account_id, ts);

CREATE TABLE IF NOT EXISTS runtime_heartbeats (
    run_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    last_bar_time INTEGER,
    heartbeat_at TEXT NOT NULL,
    last_error TEXT
);
"""


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """一次成交/拒单的完整写入计划；由 PaperBroker 生成，账本原子提交。"""

    order: Order
    fill: Fill | None
    position: Position | None
    account_balance: float | None


def _instrument_from_key(key: str) -> Instrument:
    parts = key.split(":")
    if len(parts) != 3 or parts[0] != "binance":
        raise TradingValidationError("INSTRUMENT_INVALID", f"非法标的键：{key}")
    return Instrument(Market(parts[1]), parts[2])


def _text(row: sqlite3.Row, key: str) -> str:
    return cast(str, row[key])


def _opt_text(row: sqlite3.Row, key: str) -> str | None:
    value = row[key]
    return cast(str | None, value)


def _float(row: sqlite3.Row, key: str) -> float:
    return float(cast(float, row[key]))


def _opt_float(row: sqlite3.Row, key: str) -> float | None:
    value = row[key]
    return None if value is None else float(cast(float, value))


def _opt_int(row: sqlite3.Row, key: str) -> int | None:
    value = row[key]
    return None if value is None else int(cast(int, value))


def _account_from_row(row: sqlite3.Row) -> Account:
    return Account(
        id=_text(row, "id"),
        kind=AccountKind(_text(row, "kind")),
        venue=_text(row, "venue"),
        market=Market(_text(row, "market")),
        label=_text(row, "label"),
        status=AccountStatus(_text(row, "status")),
        initial_balance=_float(row, "initial_balance"),
        balance=_float(row, "balance"),
        credential_ref=_opt_text(row, "credential_ref"),
        created_at=_text(row, "created_at"),
        updated_at=_text(row, "updated_at"),
    )


def _run_from_row(row: sqlite3.Row) -> StrategyRun:
    raw_params = json.loads(_text(row, "params_json"))
    params = {
        str(key): float(cast(float, value))
        for key, value in cast(dict[str, object], raw_params).items()
    }
    return StrategyRun(
        id=_text(row, "id"),
        account_id=_text(row, "account_id"),
        strategy_id=_text(row, "strategy_id"),
        strategy_version=_text(row, "strategy_version"),
        instrument=_instrument_from_key(_text(row, "instrument")),
        interval=_text(row, "interval"),
        params=params,
        per_order_notional=_float(row, "per_order_notional"),
        qty_step=_float(row, "qty_step"),
        min_notional=_float(row, "min_notional"),
        fee=_float(row, "fee"),
        slippage=_float(row, "slippage"),
        max_bars=int(_float(row, "max_bars")),
        status=RunStatus(_text(row, "status")),
        desired_state=DesiredState(_text(row, "desired_state")),
        last_bar_time=_opt_int(row, "last_bar_time"),
        last_error=_opt_text(row, "last_error"),
        created_at=_text(row, "created_at"),
        updated_at=_text(row, "updated_at"),
    )


def _position_from_row(row: sqlite3.Row) -> Position:
    raw_reason = _opt_text(row, "exit_reason")
    return Position(
        id=_text(row, "id"),
        account_id=_text(row, "account_id"),
        run_id=_text(row, "run_id"),
        instrument=_instrument_from_key(_text(row, "instrument")),
        position_side=PositionSide(_text(row, "position_side")),
        quantity=_float(row, "quantity"),
        entry_price=_float(row, "entry_price"),
        entry_fee=_float(row, "entry_fee"),
        entry_time=int(_float(row, "entry_time")),
        status=PositionStatus(_text(row, "status")),
        exit_price=_opt_float(row, "exit_price"),
        exit_time=_opt_int(row, "exit_time"),
        exit_reason=None if raw_reason is None else ExitReason(raw_reason),
        realized_pnl=_float(row, "realized_pnl"),
        fees=_float(row, "fees"),
        created_at=_text(row, "created_at"),
        updated_at=_text(row, "updated_at"),
    )


def _order_from_row(row: sqlite3.Row) -> Order:
    return Order(
        id=_text(row, "id"),
        account_id=_text(row, "account_id"),
        run_id=_text(row, "run_id"),
        position_id=_text(row, "position_id"),
        instrument=_instrument_from_key(_text(row, "instrument")),
        side=OrderSide(_text(row, "side")),
        position_side=PositionSide(_text(row, "position_side")),
        type=OrderType(_text(row, "type")),
        quantity=_float(row, "quantity"),
        reference_price=_float(row, "reference_price"),
        status=OrderStatus(_text(row, "status")),
        reason=_text(row, "reason"),
        signal_bar_time=int(_float(row, "signal_bar_time")),
        created_at=_text(row, "created_at"),
        updated_at=_text(row, "updated_at"),
    )


def _fill_from_row(row: sqlite3.Row) -> Fill:
    return Fill(
        id=_text(row, "id"),
        order_id=_text(row, "order_id"),
        account_id=_text(row, "account_id"),
        run_id=_text(row, "run_id"),
        position_id=_text(row, "position_id"),
        side=OrderSide(_text(row, "side")),
        quantity=_float(row, "quantity"),
        price=_float(row, "price"),
        fee=_float(row, "fee"),
        slippage_cost=_float(row, "slippage_cost"),
        realized_pnl=_float(row, "realized_pnl"),
        ts=int(_float(row, "ts")),
    )


def _command_from_row(row: sqlite3.Row) -> Command:
    raw_params = json.loads(_text(row, "params_json"))
    return Command(
        id=_text(row, "id"),
        account_id=_opt_text(row, "account_id"),
        run_id=_opt_text(row, "run_id"),
        action=CommandAction(_text(row, "action")),
        status=CommandStatus(_text(row, "status")),
        params=cast(dict[str, object], raw_params),
        result=_opt_text(row, "result"),
        idempotency_key=_opt_text(row, "idempotency_key"),
        requested_at=_text(row, "requested_at"),
        started_at=_opt_text(row, "started_at"),
        finished_at=_opt_text(row, "finished_at"),
        updated_at=_text(row, "updated_at"),
    )


class _ReadOnlyLedger:
    """只读账本基类；API 与测试共用。"""

    def __init__(self, connection: sqlite3.Connection | None) -> None:
        self._conn = connection

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _fetchall(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        if self._conn is None:
            return []
        try:
            return self._conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise

    def _fetchone(self, sql: str, params: tuple[object, ...] = ()) -> sqlite3.Row | None:
        if self._conn is None:
            return None
        try:
            return self._conn.execute(sql, params).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return None
            raise

    def get_account(self, account_id: str) -> Account | None:
        row = self._fetchone("SELECT * FROM accounts WHERE id = ?", (account_id,))
        return None if row is None else _account_from_row(row)

    def list_accounts(self, *, include_archived: bool = False) -> list[Account]:
        sql = "SELECT * FROM accounts"
        if not include_archived:
            sql += " WHERE status = 'active'"
        sql += " ORDER BY created_at, id"
        return [_account_from_row(row) for row in self._fetchall(sql)]

    def get_run(self, run_id: str) -> StrategyRun | None:
        row = self._fetchone("SELECT * FROM strategy_runs WHERE id = ?", (run_id,))
        return None if row is None else _run_from_row(row)

    def list_runs(
        self,
        *,
        account_id: str | None = None,
        statuses: tuple[RunStatus, ...] | None = None,
    ) -> list[StrategyRun]:
        clauses: list[str] = []
        params: list[object] = []
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)
        if statuses is not None:
            placeholders = ", ".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(status.value for status in statuses)
        sql = "SELECT * FROM strategy_runs"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, id"
        return [_run_from_row(row) for row in self._fetchall(sql, tuple(params))]

    def get_position(self, position_id: str) -> Position | None:
        row = self._fetchone("SELECT * FROM positions WHERE id = ?", (position_id,))
        return None if row is None else _position_from_row(row)

    def get_open_position(
        self, account_id: str, instrument: Instrument
    ) -> Position | None:
        row = self._fetchone(
            "SELECT * FROM positions WHERE account_id = ? AND instrument = ? AND status = 'open'",
            (account_id, instrument.key),
        )
        return None if row is None else _position_from_row(row)

    def list_positions(
        self,
        *,
        account_id: str | None = None,
        run_id: str | None = None,
        open_only: bool = False,
        limit: int = 200,
    ) -> list[Position]:
        clauses: list[str] = []
        params: list[object] = []
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        if open_only:
            clauses.append("status = 'open'")
        sql = "SELECT * FROM positions"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY entry_time DESC, id DESC LIMIT ?"
        params.append(limit)
        return [_position_from_row(row) for row in self._fetchall(sql, tuple(params))]

    def list_orders(
        self,
        *,
        account_id: str | None = None,
        run_id: str | None = None,
        limit: int = 200,
    ) -> list[Order]:
        clauses: list[str] = []
        params: list[object] = []
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        sql = "SELECT * FROM orders"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit)
        return [_order_from_row(row) for row in self._fetchall(sql, tuple(params))]

    def list_fills(
        self,
        *,
        account_id: str | None = None,
        run_id: str | None = None,
        limit: int = 200,
    ) -> list[Fill]:
        clauses: list[str] = []
        params: list[object] = []
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        sql = "SELECT * FROM fills"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params.append(limit)
        return [_fill_from_row(row) for row in self._fetchall(sql, tuple(params))]

    def list_equity(
        self,
        account_id: str,
        *,
        run_id: str | None = None,
        limit: int = 500,
    ) -> list[EquitySnapshot]:
        clauses = ["account_id = ?"]
        params: list[object] = [account_id]
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        where = " AND ".join(clauses)
        rows = self._fetchall(
            f"""
            SELECT * FROM (
                SELECT * FROM equity_snapshots
                WHERE {where}
                ORDER BY ts DESC, id DESC
                LIMIT ?
            ) ORDER BY ts, id
            """,
            (*params, limit),
        )
        return [
            EquitySnapshot(
                account_id=_text(row, "account_id"),
                run_id=_text(row, "run_id"),
                ts=int(_float(row, "ts")),
                balance=_float(row, "balance"),
                margin_used=_float(row, "margin_used"),
                unrealized=_float(row, "unrealized"),
                equity=_float(row, "equity"),
            )
            for row in rows
        ]

    def latest_equity_for_run(self, run_id: str) -> EquitySnapshot | None:
        row = self._fetchone(
            """
            SELECT * FROM equity_snapshots
            WHERE run_id = ?
            ORDER BY ts DESC, id DESC
            LIMIT 1
            """,
            (run_id,),
        )
        if row is None:
            return None
        return EquitySnapshot(
            account_id=_text(row, "account_id"),
            run_id=_text(row, "run_id"),
            ts=int(_float(row, "ts")),
            balance=_float(row, "balance"),
            margin_used=_float(row, "margin_used"),
            unrealized=_float(row, "unrealized"),
            equity=_float(row, "equity"),
        )

    def margin_used(self, account_id: str) -> float:
        row = self._fetchone(
            """
            SELECT COALESCE(SUM(entry_price * quantity), 0.0) AS margin
            FROM positions WHERE account_id = ? AND status = 'open'
            """,
            (account_id,),
        )
        return 0.0 if row is None else float(cast(float, row["margin"]))

    def get_command(self, command_id: str) -> Command | None:
        row = self._fetchone("SELECT * FROM commands WHERE id = ?", (command_id,))
        return None if row is None else _command_from_row(row)

    def list_commands(
        self,
        *,
        account_id: str | None = None,
        run_id: str | None = None,
        limit: int = 100,
    ) -> list[Command]:
        clauses: list[str] = []
        params: list[object] = []
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        sql = "SELECT * FROM commands"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY requested_at DESC, id DESC LIMIT ?"
        params.append(limit)
        return [_command_from_row(row) for row in self._fetchall(sql, tuple(params))]

    def list_heartbeats(self) -> list[RuntimeHeartbeat]:
        rows = self._fetchall("SELECT * FROM runtime_heartbeats ORDER BY run_id")
        return [
            RuntimeHeartbeat(
                run_id=_text(row, "run_id"),
                status=RunStatus(_text(row, "status")),
                last_bar_time=_opt_int(row, "last_bar_time"),
                heartbeat_at=_text(row, "heartbeat_at"),
                last_error=_opt_text(row, "last_error"),
            )
            for row in rows
        ]


class TradingReader(_ReadOnlyLedger):
    """只读账本；数据库不存在或缺表时返回空集合，不创建文件。"""

    def __init__(self, path: str | Path) -> None:
        db_path = Path(path)
        conn: sqlite3.Connection | None = None
        if db_path.exists():
            uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
        super().__init__(conn)


class TradingLedger(_ReadOnlyLedger):
    """可写账本；交易运行时是唯一持有者。"""

    def __init__(self, path: str | Path) -> None:
        db_path = Path(path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.executescript(_SCHEMA)
        conn.execute("PRAGMA user_version = 1")
        self._write_lock = threading.Lock()
        super().__init__(conn)

    def _write(self, sql: str, params: tuple[object, ...] = ()) -> None:
        assert self._conn is not None
        self._conn.execute(sql, params)

    def create_account(
        self,
        *,
        label: str,
        initial_balance: float,
        kind: AccountKind = AccountKind.PAPER,
        market: Market = Market.USDM,
        venue: str = "binance",
        credential_ref: str | None = None,
    ) -> Account:
        if not label.strip():
            raise TradingValidationError("ACCOUNT_LABEL_EMPTY", "账户名称不能为空")
        if not math.isfinite(initial_balance) or initial_balance <= 0.0:
            raise TradingValidationError(
                "ACCOUNT_BALANCE_INVALID", "初始余额必须是大于 0 的有限数值"
            )
        now = utc_now()
        account = Account(
            id=new_account_id(),
            kind=kind,
            venue=venue,
            market=market,
            label=label.strip(),
            status=AccountStatus.ACTIVE,
            initial_balance=float(initial_balance),
            balance=float(initial_balance),
            credential_ref=credential_ref,
            created_at=now,
            updated_at=now,
        )
        with self._write_lock:
            self._write(
                """
                INSERT INTO accounts(id, kind, venue, market, label, status,
                    initial_balance, balance, credential_ref, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account.id,
                    account.kind.value,
                    account.venue,
                    account.market.value,
                    account.label,
                    account.status.value,
                    account.initial_balance,
                    account.balance,
                    account.credential_ref,
                    account.created_at,
                    account.updated_at,
                ),
            )
        return account

    def create_run(
        self,
        *,
        account_id: str,
        strategy_id: str,
        strategy_version: str,
        instrument: Instrument,
        interval: str,
        params: Mapping[str, float],
        per_order_notional: float,
        qty_step: float,
        min_notional: float,
        fee: float,
        slippage: float,
        max_bars: int,
    ) -> StrategyRun:
        account = self.get_account(account_id)
        if account is None:
            raise TradingNotFound("ACCOUNT_NOT_FOUND", f"账户不存在：{account_id}")
        if account.status is not AccountStatus.ACTIVE:
            raise TradingConflict("ACCOUNT_ARCHIVED", "账户已归档，不能创建策略运行")
        now = utc_now()
        run = StrategyRun(
            id=new_run_id(),
            account_id=account_id,
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            instrument=instrument,
            interval=interval,
            params={name: float(value) for name, value in params.items()},
            per_order_notional=float(per_order_notional),
            qty_step=float(qty_step),
            min_notional=float(min_notional),
            fee=float(fee),
            slippage=float(slippage),
            max_bars=int(max_bars),
            status=RunStatus.RUNNING,
            desired_state=DesiredState.RUNNING,
            last_bar_time=None,
            last_error=None,
            created_at=now,
            updated_at=now,
        )
        try:
            with self._write_lock:
                self._write(
                    """
                    INSERT INTO strategy_runs(id, account_id, strategy_id, strategy_version,
                        instrument, market, symbol, interval, params_json, per_order_notional,
                        qty_step, min_notional, fee, slippage, max_bars, status, desired_state,
                        last_bar_time, last_error, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run.id,
                        run.account_id,
                        run.strategy_id,
                        run.strategy_version,
                        run.instrument.key,
                        run.instrument.market.value,
                        run.instrument.symbol,
                        run.interval,
                        json.dumps(dict(sorted(run.params.items())), ensure_ascii=False),
                        run.per_order_notional,
                        run.qty_step,
                        run.min_notional,
                        run.fee,
                        run.slippage,
                        run.max_bars,
                        run.status.value,
                        run.desired_state.value,
                        run.last_bar_time,
                        run.last_error,
                        run.created_at,
                        run.updated_at,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise TradingConflict(
                "RUN_ALREADY_ACTIVE",
                f"同一账户同一标的已有活跃运行：{instrument.key}",
            ) from exc
        return run

    def update_run_state(
        self,
        run_id: str,
        *,
        status: RunStatus | None = None,
        desired_state: DesiredState | None = None,
        last_bar_time: int | None = None,
        last_error: str | None = None,
    ) -> None:
        if self.get_run(run_id) is None:
            raise TradingNotFound("RUN_NOT_FOUND", f"运行不存在：{run_id}")
        sets: list[str] = []
        params: list[object] = []
        if status is not None:
            sets.append("status = ?")
            params.append(status.value)
        if desired_state is not None:
            sets.append("desired_state = ?")
            params.append(desired_state.value)
        if last_bar_time is not None:
            sets.append("last_bar_time = ?")
            params.append(int(last_bar_time))
        if last_error is not None:
            sets.append("last_error = ?")
            params.append(last_error)
        if not sets:
            return
        sets.append("updated_at = ?")
        params.append(utc_now())
        params.append(run_id)
        try:
            with self._write_lock:
                self._write(
                    f"UPDATE strategy_runs SET {', '.join(sets)} WHERE id = ?",
                    tuple(params),
                )
        except sqlite3.IntegrityError as exc:
            raise TradingConflict(
                "RUN_ALREADY_ACTIVE", "同一账户同一标的已有活跃运行"
            ) from exc

    def record_execution(self, plan: ExecutionPlan) -> None:
        """原子写入订单、成交、持仓与账户余额；任一步失败全部回滚。"""
        self._validate_plan(plan)
        now = utc_now()
        order = plan.order
        with self._write_lock:
            assert self._conn is not None
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._write(
                    """
                    INSERT INTO orders(id, account_id, run_id, position_id, instrument, market,
                        symbol, side, position_side, type, quantity, reference_price, status,
                        reason, signal_bar_time, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order.id,
                        order.account_id,
                        order.run_id,
                        order.position_id,
                        order.instrument.key,
                        order.instrument.market.value,
                        order.instrument.symbol,
                        order.side.value,
                        order.position_side.value,
                        order.type.value,
                        order.quantity,
                        order.reference_price,
                        order.status.value,
                        order.reason,
                        order.signal_bar_time,
                        order.created_at,
                        order.updated_at,
                    ),
                )
                if plan.fill is not None:
                    fill = plan.fill
                    self._write(
                        """
                        INSERT INTO fills(id, order_id, account_id, run_id, position_id, side,
                            quantity, price, fee, slippage_cost, realized_pnl, ts)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            fill.id,
                            fill.order_id,
                            fill.account_id,
                            fill.run_id,
                            fill.position_id,
                            fill.side.value,
                            fill.quantity,
                            fill.price,
                            fill.fee,
                            fill.slippage_cost,
                            fill.realized_pnl,
                            fill.ts,
                        ),
                    )
                if plan.position is not None:
                    position = plan.position
                    self._write(
                        """
                        INSERT INTO positions(id, account_id, run_id, instrument, market, symbol,
                            position_side, quantity, entry_price, entry_fee, entry_time, status,
                            exit_price, exit_time, exit_reason, realized_pnl, fees,
                            created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            quantity = excluded.quantity,
                            status = excluded.status,
                            exit_price = excluded.exit_price,
                            exit_time = excluded.exit_time,
                            exit_reason = excluded.exit_reason,
                            realized_pnl = excluded.realized_pnl,
                            fees = excluded.fees,
                            updated_at = excluded.updated_at
                        """,
                        (
                            position.id,
                            position.account_id,
                            position.run_id,
                            position.instrument.key,
                            position.instrument.market.value,
                            position.instrument.symbol,
                            position.position_side.value,
                            position.quantity,
                            position.entry_price,
                            position.entry_fee,
                            position.entry_time,
                            position.status.value,
                            position.exit_price,
                            position.exit_time,
                            None
                            if position.exit_reason is None
                            else position.exit_reason.value,
                            position.realized_pnl,
                            position.fees,
                            position.created_at,
                            position.updated_at,
                        ),
                    )
                if plan.account_balance is not None:
                    self._write(
                        "UPDATE accounts SET balance = ?, updated_at = ? WHERE id = ?",
                        (plan.account_balance, now, order.account_id),
                    )
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise TradingConflict(
                    "POSITION_CONFLICT", "持仓或订单写入冲突"
                ) from exc
            except Exception:
                self._conn.rollback()
                raise

    def _validate_plan(self, plan: ExecutionPlan) -> None:
        order = plan.order
        if not math.isfinite(order.quantity) or order.quantity < 0.0:
            raise TradingValidationError("ORDER_QUANTITY_INVALID", "订单数量不能为负")
        if not math.isfinite(order.reference_price) or order.reference_price <= 0.0:
            raise TradingValidationError("ORDER_PRICE_INVALID", "订单参考价必须大于 0")
        if order.status is OrderStatus.FILLED:
            if order.quantity <= 0.0:
                raise TradingValidationError("ORDER_QUANTITY_INVALID", "成交订单数量必须大于 0")
            if plan.fill is None or plan.position is None or plan.account_balance is None:
                raise TradingValidationError(
                    "EXECUTION_INCOMPLETE", "成交订单必须同时提供成交、持仓与账户余额"
                )
            fill = plan.fill
            position = plan.position
            if fill.order_id != order.id:
                raise TradingValidationError("FILL_ORDER_MISMATCH", "成交与订单不匹配")
            if (fill.account_id, fill.run_id, fill.position_id) != (
                order.account_id,
                order.run_id,
                order.position_id,
            ):
                raise TradingValidationError("FILL_SCOPE_MISMATCH", "成交归属与订单不一致")
            if (position.account_id, position.run_id) != (
                order.account_id,
                order.run_id,
            ):
                raise TradingValidationError("POSITION_SCOPE_MISMATCH", "持仓归属与订单不一致")
            if not math.isfinite(plan.account_balance):
                raise TradingValidationError("BALANCE_INVALID", "账户余额必须是有限数值")
            if position.status is PositionStatus.OPEN and position.quantity <= 0.0:
                raise TradingValidationError("POSITION_QUANTITY_INVALID", "开仓数量必须大于 0")
            if position.status is PositionStatus.CLOSED and position.quantity != 0.0:
                raise TradingValidationError("POSITION_QUANTITY_INVALID", "平仓后数量必须为 0")
        elif plan.fill is not None or plan.position is not None or plan.account_balance is not None:
            raise TradingValidationError(
                "EXECUTION_UNEXPECTED", "未成交订单不能携带成交、持仓或余额变更"
            )

    def append_equity(
        self,
        *,
        account_id: str,
        run_id: str,
        ts: int,
        balance: float,
        margin_used: float,
        unrealized: float,
        equity: float,
    ) -> None:
        with self._write_lock:
            self._write(
                """
                INSERT INTO equity_snapshots(account_id, run_id, ts, balance, margin_used,
                    unrealized, equity)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (account_id, run_id, ts, balance, margin_used, unrealized, equity),
            )

    def submit_command(
        self,
        *,
        account_id: str | None,
        run_id: str | None,
        action: CommandAction,
        params: Mapping[str, object] | None = None,
        idempotency_key: str | None = None,
    ) -> Command:
        if idempotency_key is not None:
            existing = self._fetchone(
                "SELECT * FROM commands WHERE idempotency_key = ?",
                (idempotency_key,),
            )
            if existing is not None:
                return _command_from_row(existing)
        now = utc_now()
        command = Command(
            id=new_command_id(),
            account_id=account_id,
            run_id=run_id,
            action=action,
            status=CommandStatus.PENDING,
            params={} if params is None else dict(params),
            result=None,
            idempotency_key=idempotency_key,
            requested_at=now,
            started_at=None,
            finished_at=None,
            updated_at=now,
        )
        with self._write_lock:
            try:
                self._write(
                    """
                    INSERT INTO commands(id, account_id, run_id, action, status, params_json,
                        result, idempotency_key, requested_at, started_at, finished_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        command.id,
                        command.account_id,
                        command.run_id,
                        command.action.value,
                        command.status.value,
                        json.dumps(command.params, ensure_ascii=False),
                        command.result,
                        command.idempotency_key,
                        command.requested_at,
                        command.started_at,
                        command.finished_at,
                        command.updated_at,
                    ),
                )
            except sqlite3.IntegrityError:
                if idempotency_key is None:
                    raise
                row = self._fetchone(
                    "SELECT * FROM commands WHERE idempotency_key = ?",
                    (idempotency_key,),
                )
                if row is None:
                    raise
                return _command_from_row(row)
        return command

    def claim_pending_commands(self, *, limit: int = 10) -> list[Command]:
        assert self._conn is not None
        with self._write_lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._conn.execute(
                    """
                    SELECT * FROM commands
                    WHERE status = 'pending'
                    ORDER BY requested_at, id
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                if not rows:
                    self._conn.commit()
                    return []
                now = utc_now()
                ids = [cast(str, row["id"]) for row in rows]
                placeholders = ", ".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE commands SET status = 'running', started_at = ?, updated_at = ? "
                    f"WHERE id IN ({placeholders})",
                    (now, now, *ids),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        claimed: list[Command] = []
        for row in rows:
            claimed.append(
                Command(
                    id=cast(str, row["id"]),
                    account_id=_opt_text(row, "account_id"),
                    run_id=_opt_text(row, "run_id"),
                    action=CommandAction(_text(row, "action")),
                    status=CommandStatus.RUNNING,
                    params=cast(dict[str, object], json.loads(_text(row, "params_json"))),
                    result=_opt_text(row, "result"),
                    idempotency_key=_opt_text(row, "idempotency_key"),
                    requested_at=_text(row, "requested_at"),
                    started_at=now,
                    finished_at=None,
                    updated_at=now,
                )
            )
        return claimed

    def finish_command(
        self, command_id: str, status: CommandStatus, *, result: str | None = None
    ) -> None:
        now = utc_now()
        with self._write_lock:
            self._write(
                """
                UPDATE commands SET status = ?, result = ?, finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status.value, result, now, now, command_id),
            )

    def reset_stale_commands(self) -> None:
        """运行时启动时把上次进程遗留的 running 命令标记失败。"""
        now = utc_now()
        with self._write_lock:
            self._write(
                """
                UPDATE commands SET status = 'failed', result = 'runtime restarted',
                    finished_at = ?, updated_at = ?
                WHERE status = 'running'
                """,
                (now, now),
            )

    def upsert_heartbeat(
        self,
        *,
        run_id: str,
        status: RunStatus,
        last_bar_time: int | None,
        last_error: str | None,
    ) -> None:
        now = utc_now()
        with self._write_lock:
            self._write(
                """
                INSERT INTO runtime_heartbeats(run_id, status, last_bar_time, heartbeat_at,
                    last_error)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    last_bar_time = excluded.last_bar_time,
                    heartbeat_at = excluded.heartbeat_at,
                    last_error = excluded.last_error
                """,
                (run_id, status.value, last_bar_time, now, last_error),
            )
