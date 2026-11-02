"""边界动量账本的规则冻结、方向与幂等测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from chart_pattern_recognition.evaluation import boundary_momentum as bm


def _frame(rows: list[tuple[float, float, float, float]], start: int | None = None) -> pd.DataFrame:
    base = bm.PREREGISTERED_AT if start is None else start
    times = [base + i * 3600 for i in range(len(rows))]
    return pd.DataFrame(
        {
            "time": times,
            "open": [r[0] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[3] for r in rows],
            "volume": [1.0] * len(rows),
        }
    )


def test_spec_is_frozen() -> None:
    spec = bm.Spec()
    assert spec.version == "boundary-momentum-v1"
    assert spec.stop_atr == 4.0
    assert spec.target_atr == 8.0
    assert spec.horizon_bars == 200
    assert spec.registered_at == 1_793_577_600


def test_spec_rejects_target_not_above_stop() -> None:
    with pytest.raises(ValueError):
        bm.Spec(stop_atr=4.0, target_atr=4.0)


def test_spec_hash_is_stable_and_parameter_sensitive() -> None:
    assert bm.spec_hash() == bm.spec_hash()
    other = bm.Spec(target_atr=9.0)
    assert bm.spec_hash(other) != bm.spec_hash()


def test_resolve_hits_stop() -> None:
    frame = _frame([(100.0, 100.0, 100.0, 100.0), (100.0, 110.0, 99.0, 100.0)])
    record = bm.Record(
        key="T:1",
        symbol="T",
        confirm_time=int(frame["time"].iloc[0]),
        direction=-1,
        entry=100.0,
        atr=1.0,
        stop=104.0,
        target=92.0,
        status="open",
    )
    closed = bm.resolve_record(record, frame)
    assert closed.status == "stop"
    assert closed.net_r is not None and closed.net_r <= -1.0


def test_resolve_hits_target() -> None:
    frame = _frame([(100.0, 100.0, 100.0, 100.0), (100.0, 101.0, 90.0, 92.0)])
    record = bm.Record(
        key="T:1",
        symbol="T",
        confirm_time=int(frame["time"].iloc[0]),
        direction=-1,
        entry=100.0,
        atr=1.0,
        stop=104.0,
        target=92.0,
        status="open",
    )
    closed = bm.resolve_record(record, frame)
    assert closed.status == "target"
    assert closed.net_r is not None and closed.net_r > 1.9


def test_resolve_keeps_open_without_enough_bars() -> None:
    frame = _frame([(100.0, 100.0, 100.0, 100.0), (100.0, 100.5, 99.5, 100.0)])
    record = bm.Record(
        key="T:1",
        symbol="T",
        confirm_time=int(frame["time"].iloc[0]),
        direction=-1,
        entry=100.0,
        atr=1.0,
        stop=104.0,
        target=92.0,
        status="open",
    )
    assert bm.resolve_record(record, frame).status == "open"


def test_ledger_roundtrip_and_idempotent_write(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    record = bm.Record(
        key="T:1",
        symbol="T",
        confirm_time=bm.PREREGISTERED_AT,
        direction=-1,
        entry=100.0,
        atr=1.0,
        stop=104.0,
        target=92.0,
        status="open",
    )
    bm.write_ledger({"T:1": record}, path)
    first = bm.load_ledger(path)
    bm.write_ledger(first, path)
    second = bm.load_ledger(path)
    assert first == second
    assert len(path.read_text().strip().splitlines()) == 1


def test_load_ledger_skips_broken_lines(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_text("{broken json\n")
    assert bm.load_ledger(path) == {}


def test_ledger_line_preserves_barriers(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    record = bm.Record(
        key="T:1",
        symbol="T",
        confirm_time=bm.PREREGISTERED_AT,
        direction=1,
        entry=100.0,
        atr=1.0,
        stop=96.0,
        target=108.0,
        status="open",
    )
    bm.write_ledger({"T:1": record}, path)
    payload = json.loads(path.read_text().strip())
    assert payload["stop"] == 96.0
    assert payload["target"] == 108.0
