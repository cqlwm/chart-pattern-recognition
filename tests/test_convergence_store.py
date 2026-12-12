"""收敛候选存储：幂等 upsert、事件追加与人工处置。

存储层的核心约束：
- 同一 (market, symbol, interval) 的同一段结构只占一行，随扫描原地更新；
- 首锚点晚于旧结构末锚点才算新一段结构；
- 人工处置与结构状态是两个正交字段，互不覆盖。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceDisposition,
    ConvergenceEvaluation,
    ConvergenceEventKind,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.analysis.convergence_store import (
    ConvergenceStore,
)
from chart_pattern_recognition.instruments import Market
from chart_pattern_recognition.zigzag import PivotKind


def _structure(
    *,
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
    first: int = 1_000,
    last: int = 2_000,
    apex: int = 5_000,
    bars_to_apex: int = 12,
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
    )


def _evaluation(
    *,
    state: ConvergenceState = ConvergenceState.FORMING,
    level: ConvergenceLevel = ConvergenceLevel.CONFIRMED_6PT,
    first: int = 1_000,
    last: int = 2_000,
    bars_to_apex: int = 12,
) -> ConvergenceEvaluation:
    structure = _structure(
        level=level, first=first, last=last, bars_to_apex=bars_to_apex
    )
    return ConvergenceEvaluation(
        state=state,
        structure=structure,
        direction=None,
        upper_price=105.0,
        lower_price=95.0,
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


def test_new_disjoint_structure_invalidates_active_one(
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
    old_row = store.get(old.candidate_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.INVALIDATED
    new_row = store.get(new.candidate_id)
    assert new_row is not None
    assert new_row.state is ConvergenceState.FORMING


def test_terminal_candidate_is_not_reopened_by_overlapping_scan(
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


def test_new_structure_after_terminal_creates_new_row(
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
    assert fresh.events == (ConvergenceEventKind.CREATED,)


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


def test_sweep_expired_marks_all_overdue(store: ConvergenceStore) -> None:
    overdue = _structure(apex=1_000)
    evaluation = ConvergenceEvaluation(
        state=ConvergenceState.FORMING,
        structure=overdue,
        direction=None,
        upper_price=105.0,
        lower_price=95.0,
    )
    created = store.upsert(
        market=Market.USDM,
        symbol="ETHUSDT",
        interval="1h",
        evaluation=evaluation,
        now=1_100,
    )

    swept = store.sweep_expired(now=10_000)

    assert swept == [created.candidate_id]
    candidate = store.get(created.candidate_id)
    assert candidate is not None
    assert candidate.state is ConvergenceState.EXPIRED
    assert store.sweep_expired(now=10_100) == []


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
