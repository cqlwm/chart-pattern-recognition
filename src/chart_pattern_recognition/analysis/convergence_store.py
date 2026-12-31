"""收敛候选的 SQLite 存储：候选投影表 + 追加式事件表。

设计约束：

- **一行 = 一段结构（episode），不是一次扫描**：同一 ``(market, symbol, interval)``
  的同一段结构随扫描原地更新；首锚点晚于旧结构末锚点时才另起一行。
- 同槽位发现更新的结构时，此前所有未终结的旧候选（含已处理 / 已忽略 / 已关注）
  自动过期，写入 ``expired`` 状态与事件。
- 结构状态（系统写入）与人工处置（用户写入）分两列，互不覆盖。
- 事件表 append-only，候选表只做投影更新；两者在同一事务内写。
- 只存绝对时间（UTC epoch 秒），不存窗口下标，避免跨 tick 漂移。
- 已终结（invalidated / expired）的行不会被后续重叠扫描复活。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self, cast

from ..core.instruments import Market
from ..core.intervals import bar_open, next_open
from ..core.zigzag import PivotKind
from .convergence import (
    ACTIVE_STATES,
    TERMINAL_STATES,
    TRACKED_STATES,
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceDisposition,
    ConvergenceEvaluation,
    ConvergenceEventKind,
    ConvergenceLevel,
    ConvergenceSort,
    ConvergenceState,
    ConvergenceStructure,
)
from .convergence_settings import ConvergenceSettings

__all__ = [
    "ConvergenceCandidate",
    "ConvergenceEvent",
    "ConvergenceStore",
    "UpsertResult",
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS convergence_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT NOT NULL,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    state TEXT NOT NULL,
    level TEXT NOT NULL,
    score REAL NOT NULL,
    volume REAL NOT NULL DEFAULT 0,
    favorite INTEGER NOT NULL DEFAULT 0,
    anchors TEXT NOT NULL,
    upper_slope REAL NOT NULL,
    lower_slope REAL NOT NULL,
    apex_time INTEGER NOT NULL,
    known_at INTEGER NOT NULL DEFAULT 0,
    breakout_stage INTEGER NOT NULL DEFAULT 0,
    breakout_at INTEGER,
    expires_at INTEGER NOT NULL,
    bars_to_apex INTEGER NOT NULL,
    width_start REAL NOT NULL,
    width_end REAL NOT NULL,
    direction TEXT,
    disposition TEXT NOT NULL DEFAULT 'none',
    disposition_at INTEGER,
    archived_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_convergence_slot
    ON convergence_candidates (market, symbol, interval, id);
CREATE INDEX IF NOT EXISTS idx_convergence_expiry
    ON convergence_candidates (state, expires_at);

CREATE TABLE IF NOT EXISTS convergence_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    at INTEGER NOT NULL,
    stage INTEGER
);
CREATE INDEX IF NOT EXISTS idx_convergence_events_candidate
    ON convergence_events (candidate_id, id);

CREATE TABLE IF NOT EXISTS convergence_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    universe_size INTEGER NOT NULL,
    intervals TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
"""

_TRACKED_PLACEHOLDERS = ", ".join("?" for _ in TRACKED_STATES)
_TRACKED_VALUES: tuple[str, ...] = tuple(
    state.value for state in sorted(TRACKED_STATES, key=lambda item: item.value)
)
_TERMINAL_PLACEHOLDERS = ", ".join("?" for _ in TERMINAL_STATES)
_TERMINAL_VALUES: tuple[str, ...] = tuple(
    state.value for state in sorted(TERMINAL_STATES, key=lambda item: item.value)
)

_STATE_EVENTS: dict[ConvergenceState, ConvergenceEventKind | None] = {
    ConvergenceState.FORMING: None,
    ConvergenceState.APPROACHING: ConvergenceEventKind.APPROACHED,
    ConvergenceState.BROKEN_OUT: ConvergenceEventKind.BROKEN_OUT,
    ConvergenceState.INVALIDATED: ConvergenceEventKind.INVALIDATED,
    ConvergenceState.EXPIRED: ConvergenceEventKind.EXPIRED,
}

_DISPOSITION_EVENTS: dict[
    ConvergenceDisposition, ConvergenceEventKind | None
] = {
    ConvergenceDisposition.NONE: None,
    ConvergenceDisposition.HANDLED: ConvergenceEventKind.HANDLED,
    ConvergenceDisposition.IGNORED: ConvergenceEventKind.IGNORED,
}


@dataclass(frozen=True, slots=True)
class ConvergenceCandidate:
    """候选投影的一行；结构几何以 `structure` 为准。"""

    id: int
    market: Market
    symbol: str
    interval: str
    state: ConvergenceState
    level: ConvergenceLevel
    structure: ConvergenceStructure
    volume: float
    favorite: bool
    breakout_stage: int
    breakout_at: int | None
    expires_at: int
    direction: ConvergenceDirection | None
    disposition: ConvergenceDisposition
    disposition_at: int | None
    archived_at: int | None
    created_at: int
    updated_at: int


@dataclass(frozen=True, slots=True)
class ConvergenceEvent:
    """事件表的一行。"""

    id: int
    candidate_id: int
    event: ConvergenceEventKind
    at: int
    stage: int | None = None


@dataclass(frozen=True, slots=True)
class UpsertResult:
    """一次 upsert 的结果：命中的候选与本次新增事件。"""

    candidate_id: int
    events: tuple[ConvergenceEventKind, ...]


class ConvergenceStore:
    """收敛候选与事件的唯一写入口。"""

    def __init__(self, path: str | Path | None) -> None:
        if path is None:
            connection = sqlite3.connect(
                ":memory:", check_same_thread=False, isolation_level=None
            )
        else:
            db_path = Path(path)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(
                db_path, check_same_thread=False, isolation_level=None
            )
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.executescript(_SCHEMA)
        # 老库补列：CREATE TABLE IF NOT EXISTS 不会给已存在的表加字段。
        _ensure_column(
            connection, "convergence_candidates", "volume", "REAL NOT NULL DEFAULT 0"
        )
        _ensure_column(
            connection,
            "convergence_candidates",
            "favorite",
            "INTEGER NOT NULL DEFAULT 0",
        )
        _ensure_column(
            connection,
            "convergence_candidates",
            "known_at",
            "INTEGER NOT NULL DEFAULT 0",
        )
        _ensure_column(
            connection,
            "convergence_candidates",
            "breakout_stage",
            "INTEGER NOT NULL DEFAULT 0",
        )
        _ensure_column(
            connection, "convergence_candidates", "breakout_at", "INTEGER"
        )
        _ensure_column(
            connection, "convergence_candidates", "archived_at", "INTEGER"
        )
        _ensure_column(connection, "convergence_events", "stage", "INTEGER")
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_convergence_candidate_identity "
            "ON convergence_candidates (market, symbol, interval, known_at) "
            "WHERE known_at > 0"
        )
        # 旧版 broken_out 是终结状态、没有等级与 known_at；新语义下它会重新进入
        # 监控列表。一次性归档这些历史行，避免升级后旧突破刷满面板。
        _archive_legacy_breakouts(connection)
        self._conn: sqlite3.Connection | None = connection
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            connection = self._conn
            self._conn = None
        if connection is not None:
            connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------ 写入

    def upsert(
        self,
        *,
        market: Market,
        symbol: str,
        interval: str,
        evaluation: ConvergenceEvaluation,
        now: int,
        volume: float = 0.0,
    ) -> UpsertResult:
        """按 `(market, symbol, interval, known_at)` 幂等写入；`volume` 为 24h 报价成交额。

        同一 `known_at` 视为同一段结构，原地更新（4 点只能升级为 6 点，不降级）；
        `known_at` 更晚才是新结构，此前所有未终结旧候选（含已处理 / 已忽略 /
        已关注 / 已归档）自动过期并另起新行；更早的旧结构直接忽略。
        旧库 `known_at = 0` 的行回退到首锚点重叠判定，原地补写 `known_at`。
        """
        structure = evaluation.structure
        with self._lock:
            latest = self._latest_locked(market, symbol, interval)
            if latest is None:
                return self._create(
                    market, symbol, interval, evaluation, now, volume
                )
            if _same_structure(latest.structure, structure):
                if latest.archived_at is not None or latest.state in TERMINAL_STATES:
                    return UpsertResult(latest.id, ())
                if _level_rank(structure.level) < _level_rank(latest.level):
                    return UpsertResult(latest.id, ())
                return UpsertResult(
                    latest.id, self._update_active(latest, evaluation, now, volume)
                )
            if structure.known_at <= latest.structure.known_at:
                return UpsertResult(latest.id, ())
            expired = self._expire_open_rows(market, symbol, interval, now)
            created = self._create(
                market, symbol, interval, evaluation, now, volume
            )
            return UpsertResult(created.candidate_id, expired + created.events)

    def apply_state(
        self,
        candidate_id: int,
        state: ConvergenceState,
        *,
        direction: ConvergenceDirection | None,
        now: int,
    ) -> tuple[ConvergenceEventKind, ...]:
        """把候选推进到新状态；已终结、已归档或状态未变时是幂等的。"""
        with self._lock:
            row = self._get_locked(candidate_id)
            if row is None or row.archived_at is not None:
                return ()
            if row.state in TERMINAL_STATES:
                return ()
            if row.state is state and (direction is None or row.direction is direction):
                return ()
            self._connection().execute(
                "UPDATE convergence_candidates SET state = ?, direction = ?, "
                "updated_at = ? WHERE id = ?",
                (state.value, None if direction is None else direction.value, now, candidate_id),
            )
            # broken_out 升级为可继续跟踪的状态：只有首次进入才写边界突破事件，
            # 后续方向翻转由 breakout 等级事件表达，避免同一状态反复刷事件。
            if state is ConvergenceState.BROKEN_OUT and row.state is ConvergenceState.BROKEN_OUT:
                return ()
            event = _STATE_EVENTS[state]
            if event is None:
                return ()
            self._event(candidate_id, event, now)
            return (event,)

    def close_candidate(
        self,
        candidate_id: int,
        state: ConvergenceState,
        *,
        direction: ConvergenceDirection | None,
        now: int,
    ) -> str | None:
        """`apply_state` 的便捷包装：返回事件名，未变更时为 None。"""
        events = self.apply_state(
            candidate_id, state, direction=direction, now=now
        )
        return None if not events else events[0].value

    def apply_breakouts(
        self,
        candidate_id: int,
        *,
        stage: int,
        direction: ConvergenceDirection,
        at: int,
        now: int,
    ) -> tuple[ConvergenceEventKind, ...]:
        """把累计突破等级推进到 `stage`；只升不降、重复调用幂等。

        `at` 是突破 bar 的开盘时间，写入候选与事件；`now` 是扫描时间。
        """
        with self._lock:
            row = self._get_locked(candidate_id)
            if row is None or row.archived_at is not None:
                return ()
            if stage <= row.breakout_stage:
                return ()
            self._connection().execute(
                "UPDATE convergence_candidates SET state = ?, direction = ?, "
                "breakout_stage = ?, breakout_at = ?, updated_at = ? WHERE id = ?",
                (
                    ConvergenceState.BROKEN_OUT.value,
                    direction.value,
                    stage,
                    at,
                    now,
                    candidate_id,
                ),
            )
            event = self._event(
                candidate_id, ConvergenceEventKind.BREAKOUT, at, stage=stage
            )
            return (event,)

    def archive_disposed(self, now: int) -> int:
        """归档已处理/已忽略的候选；返回归档数量，重复调用幂等。"""
        with self._lock:
            cursor = self._connection().execute(
                "UPDATE convergence_candidates SET archived_at = ?, updated_at = ? "
                "WHERE archived_at IS NULL AND disposition IN (?, ?)",
                (
                    now,
                    now,
                    ConvergenceDisposition.HANDLED.value,
                    ConvergenceDisposition.IGNORED.value,
                ),
            )
            return int(cursor.rowcount)

    def set_disposition(
        self,
        candidate_id: int,
        disposition: ConvergenceDisposition,
        *,
        now: int,
    ) -> bool:
        """记录人工处置；与结构状态互不影响。

        做出处置（已处理 / 忽略）时关注自动解除；撤销处置不会恢复关注。
        """
        with self._lock:
            row = self._get_locked(candidate_id)
            if row is None or row.archived_at is not None or row.disposition is disposition:
                return False
            resolved = disposition is not ConvergenceDisposition.NONE
            self._connection().execute(
                "UPDATE convergence_candidates SET disposition = ?, disposition_at = ?, "
                "favorite = CASE WHEN ? THEN 0 ELSE favorite END, updated_at = ? "
                "WHERE id = ?",
                (disposition.value, now, 1 if resolved else 0, now, candidate_id),
            )
            event = _DISPOSITION_EVENTS[disposition]
            if event is not None:
                self._event(candidate_id, event, now)
            return True

    def set_favorite(
        self, candidate_id: int, favorite: bool, *, now: int
    ) -> bool:
        """设置关注标记；与结构状态、人工处置互相独立。"""
        with self._lock:
            row = self._get_locked(candidate_id)
            if row is None or row.archived_at is not None or row.favorite == favorite:
                return False
            self._connection().execute(
                "UPDATE convergence_candidates SET favorite = ?, updated_at = ? "
                "WHERE id = ?",
                (1 if favorite else 0, now, candidate_id),
            )
            self._event(
                candidate_id,
                (
                    ConvergenceEventKind.FAVORITED
                    if favorite
                    else ConvergenceEventKind.UNFAVORITED
                ),
                now,
            )
            return True

    # ------------------------------------------------------------------ 设置

    def get_settings(self) -> ConvergenceSettings:
        """读取扫描设置；没有记录或数据损坏时回退默认值。"""
        return self.get_settings_or_none() or ConvergenceSettings()

    def get_settings_or_none(self) -> ConvergenceSettings | None:
        """读取扫描设置；没有记录或数据损坏时返回 None。"""
        with self._lock:
            row = self._fetchone_locked(
                "SELECT universe_size, intervals FROM convergence_settings WHERE id = 1"
            )
        if row is None:
            return None
        try:
            raw = json.loads(str(row["intervals"]))
            if not isinstance(raw, list):
                return None
            intervals: list[str] = []
            for item in cast(list[object], raw):
                if not isinstance(item, str):
                    return None
                intervals.append(item)
            return ConvergenceSettings(
                universe_size=int(row["universe_size"]),
                intervals=tuple(intervals),
            )
        except (TypeError, ValueError):
            return None

    def save_settings(self, settings: ConvergenceSettings, *, now: int) -> None:
        """写入单行设置；扫描进程每轮读取，无需重启。"""
        with self._lock:
            self._connection().execute(
                "INSERT INTO convergence_settings (id, universe_size, intervals, updated_at) "
                "VALUES (1, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET universe_size = excluded.universe_size, "
                "intervals = excluded.intervals, updated_at = excluded.updated_at",
                (settings.universe_size, json.dumps(list(settings.intervals)), now),
            )

    # ------------------------------------------------------------------ 读取

    def get(self, candidate_id: int) -> ConvergenceCandidate | None:
        with self._lock:
            return self._get_locked(candidate_id)

    def latest(
        self, *, market: Market, symbol: str, interval: str
    ) -> ConvergenceCandidate | None:
        with self._lock:
            return self._latest_locked(market, symbol, interval)

    def list_candidates(
        self,
        *,
        active_only: bool = True,
        states: Sequence[ConvergenceState] | None = None,
        levels: Sequence[ConvergenceLevel] | None = None,
        sort: ConvergenceSort = ConvergenceSort.VOLUME,
        limit: int = 100,
    ) -> list[ConvergenceCandidate]:
        """关注置顶 → 活跃优先 → 排序键 → 活跃按距顶点升序 / 终结按更新时间倒序。

        排序键由 `sort` 决定：`volume` 按 24h 成交额降序，`time` 按 `known_at`
        确认时间降序。`active_only` 指监控中状态（含已突破但仍在跟踪的候选），
        不含已归档行。
        """
        clauses: list[str] = ["archived_at IS NULL"]
        params: list[object] = []
        if active_only:
            clauses.append(f"state IN ({_TRACKED_PLACEHOLDERS})")
            params.extend(_TRACKED_VALUES)
        if states is not None:
            placeholders = ", ".join("?" for _ in states)
            clauses.append(f"state IN ({placeholders})")
            params.extend(state.value for state in states)
        if levels is not None:
            placeholders = ", ".join("?" for _ in levels)
            clauses.append(f"level IN ({placeholders})")
            params.extend(level.value for level in levels)
        sort_column = (
            "known_at" if sort is ConvergenceSort.TIME else "volume"
        )
        sql = "SELECT * FROM convergence_candidates WHERE " + " AND ".join(clauses)
        sql += (
            " ORDER BY favorite DESC,"
            " CASE WHEN state IN ('forming','approaching') THEN 0 ELSE 1 END,"
            f" {sort_column} DESC,"
            " CASE WHEN state IN ('forming','approaching') THEN bars_to_apex ELSE 0 END ASC,"
            " CASE WHEN state IN ('forming','approaching') THEN 0 ELSE updated_at END DESC,"
            " score DESC, id DESC LIMIT ?"
        )
        params.append(limit)
        with self._lock:
            rows = self._fetchall_locked(sql, tuple(params))
        return [_candidate_from_row(row) for row in rows]

    def counts(self) -> dict[str, int]:
        """按状态计数；已归档行不计入。"""
        with self._lock:
            rows = self._fetchall_locked(
                "SELECT state, COUNT(*) AS total FROM convergence_candidates "
                "WHERE archived_at IS NULL GROUP BY state"
            )
        return {str(row["state"]): int(row["total"]) for row in rows}

    def list_events(
        self, *, since_id: int = 0, limit: int = 200
    ) -> list[ConvergenceEvent]:
        with self._lock:
            rows = self._fetchall_locked(
                "SELECT * FROM convergence_events WHERE id > ? ORDER BY id LIMIT ?",
                (since_id, limit),
            )
        return [_event_row(row) for row in rows]

    def last_event_id(self) -> int:
        with self._lock:
            row = self._fetchone_locked(
                "SELECT MAX(id) AS value FROM convergence_events"
            )
        if row is None or row["value"] is None:
            return 0
        return int(row["value"])

    # ------------------------------------------------------------------ 内部

    def _create(
        self,
        market: Market,
        symbol: str,
        interval: str,
        evaluation: ConvergenceEvaluation,
        now: int,
        volume: float,
    ) -> UpsertResult:
        candidate_id = self._insert(
            market, symbol, interval, evaluation, now, volume
        )
        return UpsertResult(
            candidate_id,
            (self._event(candidate_id, ConvergenceEventKind.CREATED, now),),
        )

    def _expire_open_rows(
        self, market: Market, symbol: str, interval: str, now: int
    ) -> tuple[ConvergenceEventKind, ...]:
        """把同槽位所有未终结的旧候选置为过期；已处理 / 已忽略 / 已关注一并过期。"""
        rows = self._fetchall_locked(
            "SELECT id FROM convergence_candidates WHERE market = ? AND symbol = ? "
            f"AND interval = ? AND state NOT IN ({_TERMINAL_PLACEHOLDERS}) ORDER BY id",
            (market.value, symbol, interval, *_TERMINAL_VALUES),
        )
        events: list[ConvergenceEventKind] = []
        for row in rows:
            event = self._transition(
                int(row["id"]), ConvergenceState.EXPIRED, None, now
            )
            if event is not None:
                events.append(event)
        return tuple(events)

    def _insert(
        self,
        market: Market,
        symbol: str,
        interval: str,
        evaluation: ConvergenceEvaluation,
        now: int,
        volume: float,
    ) -> int:
        structure = evaluation.structure
        cursor = self._connection().execute(
            "INSERT INTO convergence_candidates ("
            "market, symbol, interval, state, level, score, volume, anchors, "
            "upper_slope, lower_slope, apex_time, known_at, breakout_stage, "
            "breakout_at, expires_at, bars_to_apex, "
            "width_start, width_end, direction, disposition, disposition_at, "
            "archived_at, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                market.value,
                symbol,
                interval,
                evaluation.state.value,
                structure.level.value,
                structure.score,
                volume,
                _encode_anchors(structure.anchors),
                structure.upper_slope,
                structure.lower_slope,
                structure.apex_time,
                structure.known_at,
                0,
                None,
                _expires_at(structure.apex_time, interval),
                structure.bars_to_apex,
                structure.width_start,
                structure.width_end,
                None
                if evaluation.direction is None
                else evaluation.direction.value,
                ConvergenceDisposition.NONE.value,
                None,
                None,
                now,
                now,
            ),
        )
        lastrowid = cursor.lastrowid
        if lastrowid is None:
            raise RuntimeError("插入候选失败：没有返回 rowid")
        return int(lastrowid)

    def _update_active(
        self,
        latest: ConvergenceCandidate,
        evaluation: ConvergenceEvaluation,
        now: int,
        volume: float,
    ) -> tuple[ConvergenceEventKind, ...]:
        structure = evaluation.structure
        state = evaluation.state
        if latest.state is ConvergenceState.BROKEN_OUT and state in ACTIVE_STATES:
            # 突破等级一旦产生，结构状态不回退到 forming / approaching。
            state = ConvergenceState.BROKEN_OUT
        if evaluation.direction is not None:
            direction = evaluation.direction
        elif state is ConvergenceState.BROKEN_OUT:
            direction = latest.direction
        else:
            direction = None

        events: list[ConvergenceEventKind] = []
        if (
            structure.level is ConvergenceLevel.CONFIRMED_6PT
            and latest.level is ConvergenceLevel.WARNING_4PT
        ):
            events.append(
                self._event(latest.id, ConvergenceEventKind.UPGRADED, now)
            )
        if state is ConvergenceState.BROKEN_OUT and latest.state is not ConvergenceState.BROKEN_OUT:
            events.append(
                self._event(latest.id, ConvergenceEventKind.BROKEN_OUT, now)
            )
        elif (
            state is ConvergenceState.APPROACHING
            and latest.state is ConvergenceState.FORMING
        ):
            events.append(
                self._event(latest.id, ConvergenceEventKind.APPROACHED, now)
            )

        self._connection().execute(
            "UPDATE convergence_candidates SET state = ?, level = ?, score = ?, "
            "volume = ?, anchors = ?, upper_slope = ?, lower_slope = ?, apex_time = ?, "
            "known_at = ?, expires_at = ?, bars_to_apex = ?, width_start = ?, width_end = ?, "
            "direction = ?, updated_at = ? WHERE id = ?",
            (
                state.value,
                structure.level.value,
                structure.score,
                volume,
                _encode_anchors(structure.anchors),
                structure.upper_slope,
                structure.lower_slope,
                structure.apex_time,
                structure.known_at,
                _expires_at(structure.apex_time, latest.interval),
                structure.bars_to_apex,
                structure.width_start,
                structure.width_end,
                None if direction is None else direction.value,
                now,
                latest.id,
            ),
        )
        return tuple(events)

    def _transition(
        self,
        candidate_id: int,
        state: ConvergenceState,
        direction: ConvergenceDirection | None,
        now: int,
    ) -> ConvergenceEventKind | None:
        self._connection().execute(
            "UPDATE convergence_candidates SET state = ?, direction = ?, updated_at = ? "
            "WHERE id = ?",
            (state.value, None if direction is None else direction.value, now, candidate_id),
        )
        event = _STATE_EVENTS[state]
        if event is None:
            return None
        return self._event(candidate_id, event, now)

    def _event(
        self,
        candidate_id: int,
        event: ConvergenceEventKind,
        now: int,
        *,
        stage: int | None = None,
    ) -> ConvergenceEventKind:
        self._connection().execute(
            "INSERT INTO convergence_events (candidate_id, event, at, stage) "
            "VALUES (?, ?, ?, ?)",
            (candidate_id, event.value, now, stage),
        )
        return event

    def _latest_locked(
        self, market: Market, symbol: str, interval: str
    ) -> ConvergenceCandidate | None:
        row = self._fetchone_locked(
            "SELECT * FROM convergence_candidates WHERE market = ? AND symbol = ? "
            "AND interval = ? ORDER BY known_at DESC, id DESC LIMIT 1",
            (market.value, symbol, interval),
        )
        return None if row is None else _candidate_from_row(row)

    def _get_locked(self, candidate_id: int) -> ConvergenceCandidate | None:
        row = self._fetchone_locked(
            "SELECT * FROM convergence_candidates WHERE id = ?", (candidate_id,)
        )
        return None if row is None else _candidate_from_row(row)

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("ConvergenceStore 已关闭")
        return self._conn

    def _fetchall_locked(
        self, sql: str, params: tuple[object, ...] = ()
    ) -> list[sqlite3.Row]:
        if self._conn is None:
            return []
        return self._conn.execute(sql, params).fetchall()

    def _fetchone_locked(
        self, sql: str, params: tuple[object, ...] = ()
    ) -> sqlite3.Row | None:
        if self._conn is None:
            return None
        return self._conn.execute(sql, params).fetchone()


def _same_structure(
    latest: ConvergenceStructure, incoming: ConvergenceStructure
) -> bool:
    """`known_at` 是结构身份；旧库 `known_at = 0` 的行按首锚点重叠兜底。"""
    if latest.known_at > 0:
        return incoming.known_at == latest.known_at
    return incoming.first_anchor_time <= latest.last_anchor_time


def _level_rank(level: ConvergenceLevel) -> int:
    return 1 if level is ConvergenceLevel.CONFIRMED_6PT else 0


def _archive_legacy_breakouts(connection: sqlite3.Connection) -> None:
    """把旧版无等级的 broken_out 行归档；新行有 known_at，不会被误伤。"""
    connection.execute(
        "UPDATE convergence_candidates SET archived_at = COALESCE(archived_at, updated_at) "
        "WHERE archived_at IS NULL AND state = ? AND breakout_stage = 0 AND known_at = 0",
        (ConvergenceState.BROKEN_OUT.value,),
    )


def _ensure_column(
    connection: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    """给老库补列；`CREATE TABLE IF NOT EXISTS` 不会修改已存在的表结构。"""
    rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    if any(str(row["name"]) == column for row in rows):
        return
    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _expires_at(apex_time: int, interval: str) -> int:
    """顶点所在 bar 的收盘时刻：再给一根的容差，避免顶点当根抖动。"""
    return next_open(interval, bar_open(interval, apex_time))


def _encode_anchors(anchors: Sequence[ConvergenceAnchor]) -> str:
    return json.dumps(
        [[anchor.time, anchor.price, int(anchor.kind)] for anchor in anchors],
        separators=(",", ":"),
    )


def _decode_anchors(raw: str) -> tuple[ConvergenceAnchor, ...]:
    rows = cast(list[list[float]], json.loads(raw))
    return tuple(
        ConvergenceAnchor(
            time=int(row[0]),
            price=float(row[1]),
            kind=PivotKind(int(row[2])),
        )
        for row in rows
    )


def _candidate_from_row(row: sqlite3.Row) -> ConvergenceCandidate:
    structure = ConvergenceStructure(
        level=ConvergenceLevel(row["level"]),
        anchors=_decode_anchors(row["anchors"]),
        upper_slope=float(row["upper_slope"]),
        lower_slope=float(row["lower_slope"]),
        apex_time=int(row["apex_time"]),
        width_start=float(row["width_start"]),
        width_end=float(row["width_end"]),
        score=float(row["score"]),
        bars_to_apex=int(row["bars_to_apex"]),
        known_at=int(row["known_at"]),
    )
    direction = row["direction"]
    return ConvergenceCandidate(
        id=int(row["id"]),
        market=Market(row["market"]),
        symbol=str(row["symbol"]),
        interval=str(row["interval"]),
        state=ConvergenceState(row["state"]),
        level=structure.level,
        structure=structure,
        volume=float(row["volume"]),
        favorite=bool(row["favorite"]),
        breakout_stage=int(row["breakout_stage"]),
        breakout_at=None
        if row["breakout_at"] is None
        else int(row["breakout_at"]),
        expires_at=int(row["expires_at"]),
        direction=None if direction is None else ConvergenceDirection(direction),
        disposition=ConvergenceDisposition(row["disposition"]),
        disposition_at=None
        if row["disposition_at"] is None
        else int(row["disposition_at"]),
        archived_at=None
        if row["archived_at"] is None
        else int(row["archived_at"]),
        created_at=int(row["created_at"]),
        updated_at=int(row["updated_at"]),
    )


def _event_row(row: sqlite3.Row) -> ConvergenceEvent:
    return ConvergenceEvent(
        id=int(row["id"]),
        candidate_id=int(row["candidate_id"]),
        event=ConvergenceEventKind(row["event"]),
        at=int(row["at"]),
        stage=None if row["stage"] is None else int(row["stage"]),
    )
