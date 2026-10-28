"""L4.5e 决策日志测试：稳定 ID、快照哈希与 JSONL 往返。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.decision_log import (
    DecisionAction,
    DecisionRecord,
    JsonlDecisionLog,
    build_decision_record,
    record_to_dict,
)
from chart_pattern_recognition.analysis.snapshot import (
    MarketSnapshot,
    SnapshotSpec,
    snapshot_from_frame,
    snapshot_hash,
)


def _spec() -> SnapshotSpec:
    return SnapshotSpec(
        version="snapshot-test",
        pivot_lookback=6,
        level_lookback=4,
        pattern_lookback=4,
        epsilon_atr=0.1,
        min_history_bars=5,
        vol_window=20,
    )


def _frame() -> pd.DataFrame:
    n = 40
    close = 100.0 + np.arange(n, dtype=np.float64) + np.sin(
        np.arange(n, dtype=np.float64)
    )
    return pd.DataFrame(
        {
            "time": np.arange(n, dtype=np.int64) * 3600,
            "open": close,
            "high": close + 2.0,
            "low": close - 2.0,
            "close": close,
            "volume": np.full(n, 10.0),
        }
    )


def _snapshot() -> MarketSnapshot:
    return snapshot_from_frame(
        _frame(),
        "BTCUSDT",
        "1h",
        as_of_index=20,
        spec=_spec(),
    )


def _record(snapshot: MarketSnapshot) -> DecisionRecord:
    return build_decision_record(
        snapshot,
        DecisionAction.NO_TRADE,
        "no setup passed the evidence gate",
        created_at="2026-10-28T00:00:00+00:00",
    )


def test_record_carries_snapshot_identity() -> None:
    snapshot = _snapshot()
    record = _record(snapshot)

    assert record.symbol == "BTCUSDT"
    assert record.interval == "1h"
    assert record.as_of_index == 20
    assert record.as_of_time == 20 * 3600
    assert record.snapshot_version == snapshot.version
    assert record.snapshot_hash == snapshot_hash(snapshot)
    assert len(record.decision_id) == 16
    assert record.evidence_refs == ()
    assert record.created_at == "2026-10-28T00:00:00+00:00"


def test_decision_id_is_stable_and_action_sensitive() -> None:
    snapshot = _snapshot()
    first = _record(snapshot)
    second = _record(snapshot)
    trade = build_decision_record(
        snapshot,
        DecisionAction.TRADE,
        "setup triggered",
        created_at="2026-10-28T00:00:00+00:00",
    )

    assert first.decision_id == second.decision_id
    assert first.decision_id != trade.decision_id


def test_record_to_dict_uses_plain_values() -> None:
    payload = record_to_dict(_record(_snapshot()))

    assert payload["action"] == "no_trade"
    assert payload["evidence_refs"] == []
    json.dumps(payload, allow_nan=False)


def test_jsonl_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "decisions.jsonl"
    log = JsonlDecisionLog(path)
    record = _record(_snapshot())

    log.append(record)
    loaded = log.read_all()

    assert loaded == [record]
    assert path.read_text(encoding="utf-8").count("\n") == 1


def test_jsonl_is_append_only_and_keeps_duplicates(tmp_path: Path) -> None:
    path = tmp_path / "decisions.jsonl"
    log = JsonlDecisionLog(path)
    record = _record(_snapshot())

    log.append(record)
    log.append(record)

    assert log.read_all() == [record, record]


def test_missing_log_returns_empty(tmp_path: Path) -> None:
    assert JsonlDecisionLog(tmp_path / "missing.jsonl").read_all() == []


def test_bad_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "decisions.jsonl"
    path.write_text("not json\n", encoding="utf-8")

    with pytest.raises(ValueError, match="line 1"):
        JsonlDecisionLog(path).read_all()
