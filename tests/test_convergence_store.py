"""收敛候选存储：幂等 upsert、事件追加与人工处置。

存储层的核心约束：
- 同一 (market, symbol, interval, known_at) 的同一段结构只占一行，随扫描原地更新；
- known_at 更晚才是新一段结构，更早的旧结构忽略；
- 人工处置与结构状态是两个正交字段，互不覆盖。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from chart_pattern_recognition.analysis.convergence import (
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
from chart_pattern_recognition.analysis.convergence_store import (
    ConvergenceStore,
)
from chart_pattern_recognition.core.instruments import Market
from chart_pattern_recognition.core.zigzag import PivotKind


def _structure(
    *,
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
    first: int = 1_000,
    last: int = 2_000,
    apex: int = 5_000,
    bars_to_apex: int = 12,
    known_at: int | None = None,
) -> ConvergenceStructure:
    anchors = (
        ConvergenceAnchor(time=first, price=110.0, kind=PivotKind.HIGH),
        ConvergenceAnchor(time=first + 100, price=90.0, kind=PivotKind.LOW),
        ConvergenceAnchor(time=last - 100, price=106.0, kind=PivotKind.HIGH),
        ConvergenceAnchor(time=last, price=96.0, kind=PivotKind.LOW),
    )
    return ConvergenceStructure(
        level=level,
        anchors=anchors,
        upper_slope=-0.001,
        lower_slope=0.001,
        apex_time=apex,
        width_start=20.0,
        width_end=10.0,
        score=0.8,
        bars_to_apex=bars_to_apex,
        known_at=last + 100 if known_at is None else known_at,
    )


def _evaluation(
    *,
    state: ConvergenceState = ConvergenceState.FORMING,
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
    first: int = 1_000,
    last: int = 2_000,
    bars_to_apex: int = 12,
    known_at: int | None = None,
) -> ConvergenceEvaluation:
    structure = _structure(
        level=level,
        first=first,
        last=last,
        bars_to_apex=bars_to_apex,
        known_at=known_at,
    )
    return ConvergenceEvaluation(
        state=state,
        structure=structure,
        direction=None,
        upper_price=105.0,
        lower_price=95.0,
    )


def _raw_insert_candidate(
    connection: sqlite3.Connection,
    *,
    symbol: str,
    interval: str,
    known_at: int,
) -> None:
    connection.execute(
        "INSERT INTO convergence_candidates ("
        "market, symbol, interval, state, level, score, anchors, "
        "upper_slope, lower_slope, apex_time, known_at, expires_at, "
        "bars_to_apex, width_start, width_end, created_at, updated_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            Market.USDM.value,
            symbol,
            interval,
            ConvergenceState.FORMING.value,
            ConvergenceLevel.WARNING_4PT.value,
            0.5,
            "[]",
            -0.001,
            0.001,
            5_000,
            known_at,
            6_000,
            12,
            20.0,
            10.0,
            1_000,
            1_000,
        ),
    )


@pytest.fixture
def store() -> ConvergenceStore:
    return ConvergenceStore(None)


def test_upsert_creates_candidate_and_event(store: ConvergenceStore) -> None:
    result = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )

    assert result.events == (ConvergenceEventKind.CREATED,)
    candidate = store.get(result.candidate_id)
    assert candidate is not None
    assert candidate.symbol == "ETHUSDT"
    assert candidate.state is ConvergenceState.FORMING
    assert candidate.disposition is ConvergenceDisposition.NONE


def test_upsert_same_structure_updates_in_place(store: ConvergenceStore) -> None:
    first = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(bars_to_apex=20),
        now=1_100,
    )
    second = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(bars_to_apex=12),
        now=1_200,
    )

    assert second.candidate_id == first.candidate_id
    assert second.events == ()
    candidates = store.list_candidates(active_only=True)
    assert len(candidates) == 1
    assert candidates[0].structure.bars_to_apex == 12
    assert candidates[0].updated_at == 1_200


def test_level_upgrade_emits_upgraded_event(store: ConvergenceStore) -> None:
    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(level=ConvergenceLevel.WARNING_4PT),
        now=1_100,
    )
    upgraded = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(level=ConvergenceLevel.CONFIRMED_6PT),
        now=1_200,
    )

    assert upgraded.events == (ConvergenceEventKind.UPGRADED,)
    candidate = store.get(upgraded.candidate_id)
    assert candidate is not None
    assert candidate.level is ConvergenceLevel.CONFIRMED_6PT


def test_approaching_transition_emits_event(store: ConvergenceStore) -> None:
    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(state=ConvergenceState.FORMING),
        now=1_100,
    )
    approaching = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(state=ConvergenceState.APPROACHING),
        now=1_200,
    )

    assert approaching.events == (ConvergenceEventKind.APPROACHED,)
    candidate = store.get(approaching.candidate_id)
    assert candidate is not None
    assert candidate.state is ConvergenceState.APPROACHING


def test_new_disjoint_structure_expires_active_one(
    store: ConvergenceStore,
) -> None:
    old = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )
    new = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )

    assert new.candidate_id != old.candidate_id
    assert new.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    old_row = store.get(old.candidate_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED
    new_row = store.get(new.candidate_id)
    assert new_row is not None
    assert new_row.state is ConvergenceState.FORMING


def test_broken_out_candidate_is_not_reopened_by_overlapping_scan(
    store: ConvergenceStore,
) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )
    store.apply_state(
        created.candidate_id,
        ConvergenceState.BROKEN_OUT,
        direction=ConvergenceDirection.UP,
        now=1_200,
    )

    again = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_300,
    )

    assert again.candidate_id == created.candidate_id
    assert again.events == ()
    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.state is ConvergenceState.BROKEN_OUT
    assert candidate.direction is ConvergenceDirection.UP


def test_new_structure_after_broken_out_creates_new_row(
    store: ConvergenceStore,
) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )
    store.apply_state(
        created.candidate_id,
        ConvergenceState.BROKEN_OUT,
        direction=ConvergenceDirection.UP,
        now=1_200,
    )

    fresh = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_300,
    )

    assert fresh.candidate_id != created.candidate_id
    assert fresh.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    old_row = store.get(created.candidate_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED


def test_apply_state_is_idempotent(store: ConvergenceStore) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )

    first = store.apply_state(
        created.candidate_id,
        ConvergenceState.EXPIRED,
        direction=None,
        now=1_200,
    )
    second = store.apply_state(
        created.candidate_id,
        ConvergenceState.EXPIRED,
        direction=None,
        now=1_300,
    )

    assert first == (ConvergenceEventKind.EXPIRED,)
    assert second == ()


def test_overdue_candidate_is_not_auto_expired(store: ConvergenceStore) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(bars_to_apex=-3),
        now=10_000,
    )

    candidate = store.get(created.candidate_id)

    assert candidate is not None
    assert candidate.state is ConvergenceState.FORMING
    assert candidate.structure.bars_to_apex == -3


def test_apply_breakouts_updates_stage_and_event(store: ConvergenceStore) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )

    first = store.apply_breakouts(
        created.candidate_id,
        stage=1,
        direction=ConvergenceDirection.DOWN,
        at=1_500,
        now=1_600,
    )
    second = store.apply_breakouts(
        created.candidate_id,
        stage=2,
        direction=ConvergenceDirection.UP,
        at=1_700,
        now=1_800,
    )
    downgrade = store.apply_breakouts(
        created.candidate_id,
        stage=1,
        direction=ConvergenceDirection.UP,
        at=1_900,
        now=2_000,
    )

    assert first == (ConvergenceEventKind.BREAKOUT,)
    assert second == (ConvergenceEventKind.BREAKOUT,)
    assert downgrade == (), "突破等级只升不降"
    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.state is ConvergenceState.BROKEN_OUT
    assert candidate.breakout_stage == 2
    assert candidate.breakout_at == 1_700
    assert candidate.direction is ConvergenceDirection.UP
    events = [event for event in store.list_events() if event.event is ConvergenceEventKind.BREAKOUT]
    assert [event.stage for event in events] == [1, 2]
    assert [event.at for event in events] == [1_500, 1_700]


def test_breakout_stage_survives_later_forming_scan(
    store: ConvergenceStore,
) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )
    store.apply_breakouts(
        created.candidate_id,
        stage=1,
        direction=ConvergenceDirection.DOWN,
        at=1_500,
        now=1_600,
    )

    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(state=ConvergenceState.FORMING),
        now=1_700,
    )

    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.state is ConvergenceState.BROKEN_OUT, "突破后不回退"
    assert candidate.breakout_stage == 1
    assert candidate.breakout_at == 1_500
    assert candidate.direction is ConvergenceDirection.DOWN


def test_archive_disposed_excludes_candidates_from_list_and_counts(
    store: ConvergenceStore,
) -> None:
    handled = _insert(store, "AAAUSDT")
    ignored = _insert(store, "BBBUSDT")
    _insert(store, "CCCUSDT")
    store.set_disposition(handled, ConvergenceDisposition.HANDLED, now=1_200)
    store.set_disposition(ignored, ConvergenceDisposition.IGNORED, now=1_200)

    archived = store.archive_disposed(now=1_300)

    assert archived == 2
    assert store.archive_disposed(now=1_400) == 0, "重复清理必须幂等"
    assert [row.symbol for row in store.list_candidates(active_only=False)] == [
        "CCCUSDT"
    ]
    assert store.counts() == {"forming": 1}
    assert store.latest(market=Market.USDM, symbol="AAAUSDT", interval="1h") is not None


def test_archived_candidate_is_not_reopened_by_scan(store: ConvergenceStore) -> None:
    candidate_id = _insert(store, "AAAUSDT")
    store.set_disposition(
        candidate_id, ConvergenceDisposition.HANDLED, now=1_200
    )
    store.archive_disposed(now=1_300)

    again = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_400,
    )

    assert again.candidate_id == candidate_id
    assert again.events == ()
    assert store.list_candidates(active_only=False) == []


def test_new_structure_after_archived_creates_new_candidate(
    store: ConvergenceStore,
) -> None:
    candidate_id = _insert(store, "AAAUSDT")
    store.set_disposition(
        candidate_id, ConvergenceDisposition.HANDLED, now=1_200
    )
    store.archive_disposed(now=1_300)

    fresh = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_400,
    )

    assert fresh.candidate_id != candidate_id
    assert fresh.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    old_row = store.get(candidate_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED, "已处理并归档的旧候选也要自动过期"
    assert old_row.archived_at is not None
    assert old_row.disposition is ConvergenceDisposition.HANDLED
    assert len(store.list_candidates(active_only=True)) == 1


def test_new_structure_expires_handled_candidate_and_keeps_disposition(
    store: ConvergenceStore,
) -> None:
    old_id = _insert(store)
    store.set_disposition(
        old_id, ConvergenceDisposition.HANDLED, now=1_150
    )

    fresh = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )

    assert fresh.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    old_row = store.get(old_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED
    assert old_row.disposition is ConvergenceDisposition.HANDLED, "人工处置列不被过期覆盖"


def test_new_structure_expires_favorited_candidate(
    store: ConvergenceStore,
) -> None:
    old_id = _insert(store)
    store.set_favorite(old_id, True, now=1_150)

    fresh = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )

    assert fresh.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    old_row = store.get(old_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED
    assert old_row.favorite is True, "关注标记保持，直到用户处置"


def test_new_structure_only_expires_same_symbol_and_interval(
    store: ConvergenceStore,
) -> None:
    eth_5m = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="5m",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )
    eth_1h = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )
    btc_5m = store.upsert(
        market=Market.USDM,
        symbol="BTCUSDT",
        interval="5m",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )

    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="5m",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )

    old_eth_5m = store.get(eth_5m.candidate_id)
    assert old_eth_5m is not None
    assert old_eth_5m.state is ConvergenceState.EXPIRED
    eth_1h_row = store.get(eth_1h.candidate_id)
    assert eth_1h_row is not None
    assert eth_1h_row.state is ConvergenceState.FORMING, "不同周期互不影响"
    btc_5m_row = store.get(btc_5m.candidate_id)
    assert btc_5m_row is not None
    assert btc_5m_row.state is ConvergenceState.FORMING, "不同 symbol 互不影响"


def test_new_structure_expires_all_open_rows_in_slot(
    store: ConvergenceStore,
) -> None:
    archived_id = _insert(store, "AAAUSDT")
    store.set_disposition(
        archived_id, ConvergenceDisposition.IGNORED, now=1_150
    )
    store.archive_disposed(now=1_160)
    active = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )

    third = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(first=5_000, last=6_000),
        now=1_300,
    )

    assert third.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    archived_row = store.get(archived_id)
    assert archived_row is not None
    assert archived_row.state is ConvergenceState.EXPIRED
    active_row = store.get(active.candidate_id)
    assert active_row is not None
    assert active_row.state is ConvergenceState.EXPIRED


def test_overlapping_structure_with_later_known_at_creates_new_row(
    store: ConvergenceStore,
) -> None:
    old = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )
    fresh = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_500, last=3_000),
        now=1_200,
    )

    assert fresh.candidate_id != old.candidate_id, "known_at 更新即视为新结构"
    assert fresh.events == (
        ConvergenceEventKind.EXPIRED,
        ConvergenceEventKind.CREATED,
    )
    old_row = store.get(old.candidate_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED
    fresh_row = store.get(fresh.candidate_id)
    assert fresh_row is not None
    assert fresh_row.structure.known_at == 3_100


def test_older_structure_with_earlier_known_at_is_ignored(
    store: ConvergenceStore,
) -> None:
    current = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )
    stale = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_300,
    )

    assert stale.candidate_id == current.candidate_id
    assert stale.events == ()
    rows = store.list_candidates(active_only=False)
    assert [row.id for row in rows] == [current.candidate_id]
    assert rows[0].structure.known_at == 4_100, "旧结构不得覆盖最新结构"


def test_same_known_at_lower_level_does_not_downgrade(
    store: ConvergenceStore,
) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(level=ConvergenceLevel.CONFIRMED_6PT),
        now=1_100,
    )
    downgraded = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(level=ConvergenceLevel.WARNING_4PT),
        now=1_200,
    )

    assert downgraded.candidate_id == created.candidate_id
    assert downgraded.events == ()
    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.level is ConvergenceLevel.CONFIRMED_6PT


def test_legacy_known_at_zero_row_updates_in_place_when_overlapping(
    tmp_path: Path,
) -> None:
    path = tmp_path / "convergence.db"
    first = ConvergenceStore(path)
    created = first.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )
    first.close()
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE convergence_candidates SET known_at = 0 WHERE id = ?",
        (created.candidate_id,),
    )
    connection.commit()
    connection.close()

    second = ConvergenceStore(path)
    try:
        updated = second.upsert(
            market=Market.USDM,
            symbol="ETHUSDT",
            interval="1h",
            evaluation=_evaluation(bars_to_apex=6),
            now=1_200,
        )
        candidate = second.get(updated.candidate_id)
    finally:
        second.close()

    assert updated.candidate_id == created.candidate_id
    assert updated.events == ()
    assert candidate is not None
    assert candidate.structure.known_at == 2_100, "旧行原地补写 known_at"


def test_unique_index_enforces_known_at_identity(tmp_path: Path) -> None:
    path = tmp_path / "convergence.db"
    store = ConvergenceStore(path)
    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )
    store.close()
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            _raw_insert_candidate(
                connection,
                symbol="ETHUSDT",
                interval="1h",
                known_at=2_100,
            )
        _raw_insert_candidate(
            connection, symbol="ETHUSDT", interval="1h", known_at=0
        )
        _raw_insert_candidate(
            connection, symbol="ETHUSDT", interval="1h", known_at=0
        )
    finally:
        connection.close()


def test_archived_candidate_rejects_breakouts(store: ConvergenceStore) -> None:
    candidate_id = _insert(store, "AAAUSDT")
    store.set_disposition(
        candidate_id, ConvergenceDisposition.IGNORED, now=1_200
    )
    store.archive_disposed(now=1_300)

    events = store.apply_breakouts(
        candidate_id,
        stage=1,
        direction=ConvergenceDirection.UP,
        at=1_400,
        now=1_500,
    )

    assert events == ()
    candidate = store.get(candidate_id)
    assert candidate is not None
    assert candidate.breakout_stage == 0


def test_settings_use_defaults_when_missing(store: ConvergenceStore) -> None:
    settings = store.get_settings()

    assert settings.universe_size == 100
    assert settings.intervals == ("1d", "4h", "1h", "30m", "15m")


def test_settings_persist_and_normalize(store: ConvergenceStore) -> None:
    from chart_pattern_recognition.analysis.convergence_settings import (
        ConvergenceSettings,
    )

    store.save_settings(
        ConvergenceSettings(universe_size=50, intervals=("15m", "1d")),
        now=1_500,
    )

    settings = store.get_settings()
    assert settings.universe_size == 50
    assert settings.intervals == ("1d", "15m")


def test_legacy_broken_out_rows_are_archived_on_open(tmp_path: Path) -> None:
    path = tmp_path / "convergence.db"
    first = ConvergenceStore(path)
    candidate_id = _insert(first, "AAAUSDT")
    first.close()
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE convergence_candidates SET state = 'broken_out', "
        "known_at = 0, breakout_stage = 0 WHERE id = ?",
        (candidate_id,),
    )
    connection.commit()
    connection.close()

    second = ConvergenceStore(path)
    try:
        assert second.list_candidates(active_only=False) == []
        legacy = second.get(candidate_id)
    finally:
        second.close()

    assert legacy is not None
    assert legacy.archived_at is not None


def test_disposition_survives_later_scan(store: ConvergenceStore) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )

    assert store.set_disposition(
        created.candidate_id, ConvergenceDisposition.HANDLED, now=1_150
    )
    store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(bars_to_apex=6),
        now=1_200,
    )

    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.disposition is ConvergenceDisposition.HANDLED
    assert candidate.disposition_at == 1_150


def test_ignored_candidate_keeps_structure_state(store: ConvergenceStore) -> None:
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )

    store.set_disposition(
        created.candidate_id, ConvergenceDisposition.IGNORED, now=1_150
    )

    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.state is ConvergenceState.FORMING
    assert candidate.disposition is ConvergenceDisposition.IGNORED


def test_set_disposition_rejects_unknown_candidate(
    store: ConvergenceStore,
) -> None:
    assert (
        store.set_disposition(999, ConvergenceDisposition.HANDLED, now=1_100)
        is False
    )


def test_list_events_since_id(store: ConvergenceStore) -> None:
    first = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )
    store.apply_state(
        first.candidate_id,
        ConvergenceState.APPROACHING,
        direction=None,
        now=1_200,
    )

    events = store.list_events(since_id=0)
    assert [event.event for event in events] == [
        ConvergenceEventKind.CREATED,
        ConvergenceEventKind.APPROACHED,
    ]

    tail = store.list_events(since_id=events[0].id)
    assert [event.event for event in tail] == [ConvergenceEventKind.APPROACHED]


def test_upsert_persists_quote_volume(store: ConvergenceStore) -> None:
    result = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
        volume=123_456_789.0,
    )

    candidate = store.get(result.candidate_id)

    assert candidate is not None
    assert candidate.volume == pytest.approx(123_456_789.0)


def test_list_candidates_orders_by_volume(store: ConvergenceStore) -> None:
    store.upsert(
        market=Market.USDM,
        symbol="LOWUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
        volume=1e7,
    )
    store.upsert(
        market=Market.USDM,
        symbol="HIGHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
        volume=9e8,
    )

    candidates = store.list_candidates(active_only=True)

    assert [candidate.symbol for candidate in candidates] == [
        "HIGHUSDT",
        "LOWUSDT",
    ]


def test_list_candidates_orders_by_known_at(
    store: ConvergenceStore,
) -> None:
    store.upsert(
        market=Market.USDM,
        symbol="OLDERUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000, known_at=2_100),
        now=1_300,
        volume=9e8,
    )
    store.upsert(
        market=Market.USDM,
        symbol="NEWERUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000, known_at=4_100),
        now=1_200,
        volume=1e7,
    )

    candidates = store.list_candidates(
        active_only=True, sort=ConvergenceSort.TIME
    )

    assert [candidate.symbol for candidate in candidates] == [
        "NEWERUSDT",
        "OLDERUSDT",
    ], "按 known_at 确认时间倒序，成交额与落库时间不影响顺序"


def test_list_candidates_time_sort_keeps_favorite_and_active_first(
    store: ConvergenceStore,
) -> None:
    starred = store.upsert(
        market=Market.USDM,
        symbol="STARUSDT",
        interval="1h",
        evaluation=_evaluation(known_at=1_000),
        now=1_100,
    ).candidate_id
    active = store.upsert(
        market=Market.USDM,
        symbol="ACTIVEUSDT",
        interval="1h",
        evaluation=_evaluation(known_at=3_000),
        now=1_200,
    ).candidate_id
    broken = store.upsert(
        market=Market.USDM,
        symbol="BROKENUSDT",
        interval="1h",
        evaluation=_evaluation(known_at=2_000),
        now=1_300,
    ).candidate_id
    store.set_favorite(starred, True, now=1_350)
    store.apply_state(
        broken,
        ConvergenceState.BROKEN_OUT,
        direction=ConvergenceDirection.UP,
        now=1_350,
    )

    candidates = store.list_candidates(
        active_only=True, sort=ConvergenceSort.TIME
    )

    assert [candidate.id for candidate in candidates] == [
        starred,
        active,
        broken,
    ], "关注置顶、活跃优先，再按发现时间倒序"


def _insert(
    store: ConvergenceStore,
    symbol: str = "AAAUSDT",
    *,
    volume: float = 0.0,
) -> int:
    return store.upsert(
        market=Market.USDM,
        symbol=symbol,
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
        volume=volume,
    ).candidate_id


def test_set_favorite_persists_and_emits_event(store: ConvergenceStore) -> None:
    candidate_id = _insert(store)

    changed = store.set_favorite(candidate_id, True, now=1_150)

    assert changed is True
    candidate = store.get(candidate_id)
    assert candidate is not None
    assert candidate.favorite is True
    events = store.list_events(since_id=0, limit=10)
    assert events[-1].event is ConvergenceEventKind.FAVORITED


def test_set_favorite_is_idempotent(store: ConvergenceStore) -> None:
    candidate_id = _insert(store)
    store.set_favorite(candidate_id, True, now=1_150)

    changed = store.set_favorite(candidate_id, True, now=1_160)

    assert changed is False
    assert len(store.list_events(since_id=0, limit=10)) == 2, "重复关注不应产生新事件"


def test_set_favorite_unknown_candidate_returns_false(
    store: ConvergenceStore,
) -> None:
    assert store.set_favorite(999, True, now=1_100) is False


def test_list_candidates_puts_favorite_first(store: ConvergenceStore) -> None:
    low_id = _insert(store, "LOWUSDT", volume=1e7)
    _insert(store, "HIGHUSDT", volume=9e8)
    store.set_favorite(low_id, True, now=1_200)

    candidates = store.list_candidates(active_only=True)

    assert [candidate.symbol for candidate in candidates] == [
        "LOWUSDT",
        "HIGHUSDT",
    ], "关注优先于成交额"


def test_handling_candidate_clears_favorite(store: ConvergenceStore) -> None:
    candidate_id = _insert(store)
    store.set_favorite(candidate_id, True, now=1_150)

    store.set_disposition(
        candidate_id, ConvergenceDisposition.HANDLED, now=1_200
    )

    candidate = store.get(candidate_id)
    assert candidate is not None
    assert candidate.favorite is False, "点已处理后关注应自动消失"
    assert candidate.disposition is ConvergenceDisposition.HANDLED


def test_ignoring_candidate_clears_favorite(store: ConvergenceStore) -> None:
    candidate_id = _insert(store)
    store.set_favorite(candidate_id, True, now=1_150)

    store.set_disposition(
        candidate_id, ConvergenceDisposition.IGNORED, now=1_200
    )

    candidate = store.get(candidate_id)
    assert candidate is not None
    assert candidate.favorite is False


def test_undoing_disposition_does_not_restore_favorite(
    store: ConvergenceStore,
) -> None:
    candidate_id = _insert(store)
    store.set_favorite(candidate_id, True, now=1_150)
    store.set_disposition(
        candidate_id, ConvergenceDisposition.HANDLED, now=1_200
    )

    store.set_disposition(
        candidate_id, ConvergenceDisposition.NONE, now=1_300
    )

    candidate = store.get(candidate_id)
    assert candidate is not None
    assert candidate.favorite is False, "撤销处置不应恢复关注"


def test_list_candidates_orders_by_urgency(store: ConvergenceStore) -> None:
    store.upsert(
        market=Market.USDM,
        symbol="FARUSDT",
        interval="1h",
        evaluation=_evaluation(bars_to_apex=40),
        now=1_100,
    )
    store.upsert(
        market=Market.USDM,
        symbol="NEARUSDT",
        interval="4h",
        evaluation=_evaluation(bars_to_apex=3),
        now=1_100,
    )

    candidates = store.list_candidates(active_only=True)

    assert [candidate.symbol for candidate in candidates] == [
        "NEARUSDT",
        "FARUSDT",
    ]


def test_store_persists_across_reopen(tmp_path: Path) -> None:
    path = tmp_path / "convergence.db"
    first = ConvergenceStore(path)
    created = first.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=1_100,
    )
    first.close()

    second = ConvergenceStore(path)
    candidate = second.get(created.candidate_id)
    second.close()

    assert candidate is not None
    assert candidate.symbol == "ETHUSDT"


def test_latest_returns_none_for_unknown_slot(store: ConvergenceStore) -> None:
    assert (
        store.latest(market=Market.USDM, symbol="NOPEUSDT", interval="1h") is None
    )


def test_latest_returns_most_recent_row_in_slot(store: ConvergenceStore) -> None:
    old = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=1_000, last=2_000),
        now=1_100,
    )
    store.apply_state(
        old.candidate_id,
        ConvergenceState.BROKEN_OUT,
        direction=ConvergenceDirection.UP,
        now=1_150,
    )
    fresh = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=_evaluation(first=3_000, last=4_000),
        now=1_200,
    )

    latest = store.latest(market=Market.USDM, symbol="ETHUSDT", interval="1h")

    assert latest is not None
    assert latest.id == fresh.candidate_id
