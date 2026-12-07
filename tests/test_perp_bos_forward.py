"""4h BOS 空头前向 paper 台账的单元测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from chart_pattern_recognition.analysis.structure_events import StructureEventKind
from chart_pattern_recognition.evaluation import perp_bos_forward as fw
from chart_pattern_recognition.evaluation.smc_ob_v2 import FundingSeries


def _frame(
    rows: list[tuple[float, float, float, float]],
    *,
    start: int | None = None,
) -> pd.DataFrame:
    base = fw.REGISTERED_AT if start is None else start
    times = [base + i * fw.BAR_SECONDS for i in range(len(rows))]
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


def _record(**overrides: Any) -> fw.Record:
    values: dict[str, Any] = {
        "key": "T:1:-1",
        "symbol": "T",
        "signal_time": fw.REGISTERED_AT,
        "direction": -1,
        "entry": 100.0,
        "atr": 1.0,
        "stop": 101.0,
        "target": 98.0,
        "status": "open",
    }
    values.update(overrides)
    return fw.Record(**values)


def test_spec_is_frozen() -> None:
    spec = fw.Spec()

    assert spec.version == "perp-bos-short-forward-v1"
    assert spec.interval == "4h"
    assert spec.stop_atr == 1.0
    assert spec.target_atr == 2.0
    assert spec.horizon_bars == 60
    assert spec.registered_at == 1_796_623_200


def test_spec_hash_is_stable_and_parameter_sensitive() -> None:
    assert fw.spec_hash() == "162388c84f89876e"
    assert fw.spec_hash(fw.Spec(target_atr=3.0)) != fw.spec_hash()


def test_scan_signals_only_short_bos_after_freeze() -> None:
    frame = _frame(
        [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 100.0, 100.0, 100.0),
        ],
        start=fw.REGISTERED_AT - fw.BAR_SECONDS,
    )
    signals = [
        fw.SignalPoint(0, -1, StructureEventKind.BOS, 100.0),
        fw.SignalPoint(1, -1, StructureEventKind.BOS, 100.0),
        fw.SignalPoint(1, 1, StructureEventKind.BOS, 100.0),
        fw.SignalPoint(1, -1, StructureEventKind.CHOCH, 100.0),
    ]

    records = fw.scan_signals(
        frame, signals, atr=np.ones(2), symbol="T", spec=fw.Spec()
    )

    assert len(records) == 1
    assert records[0].signal_time == int(frame["time"].iloc[1])
    assert records[0].direction == -1
    assert records[0].stop == pytest.approx(101.0)
    assert records[0].target == pytest.approx(98.0)


def test_resolve_hits_stop_and_keeps_funding_pending() -> None:
    frame = _frame(
        [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 102.0, 99.0, 100.0),
        ]
    )
    record = _record(signal_time=int(frame["time"].iloc[0]))

    closed = fw.resolve_record(record, frame)

    assert closed.status == "stop"
    assert closed.gross_r == pytest.approx(-1.0)
    assert closed.fee_r == pytest.approx(0.14)
    assert closed.funding_status == "pending"
    assert closed.net_r is None


def test_resolve_hits_target() -> None:
    frame = _frame(
        [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 100.5, 97.0, 98.0),
        ]
    )
    record = _record(signal_time=int(frame["time"].iloc[0]))

    closed = fw.resolve_record(record, frame)

    assert closed.status == "target"
    assert closed.gross_r == pytest.approx(2.0)
    assert closed.fee_r == pytest.approx(0.14)


def test_resolve_times_out_at_horizon() -> None:
    rows = [(100.0, 100.0, 100.0, 100.0)] + [
        (100.0, 100.5, 99.5, 100.0) for _ in range(61)
    ]
    frame = _frame(rows)
    record = _record(signal_time=int(frame["time"].iloc[0]))

    closed = fw.resolve_record(record, frame)

    assert closed.status == "timeout"
    assert closed.bars == 60


def test_resolve_settles_funding_when_covered() -> None:
    frame = _frame(
        [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 102.0, 99.0, 100.0),
        ]
    )
    entry_time = int(frame["time"].iloc[0]) + fw.BAR_SECONDS
    exit_time = int(frame["time"].iloc[1]) + fw.BAR_SECONDS
    funding = FundingSeries(
        symbol="T",
        times=np.asarray(
            [entry_time - 8 * fw.BAR_SECONDS, entry_time + 1, exit_time, exit_time + 1],
            dtype=np.int64,
        ),
        rates=np.asarray([0.0, 0.001, 0.001, 0.0], dtype=np.float64),
    )
    record = _record(signal_time=int(frame["time"].iloc[0]))

    closed = fw.resolve_record(record, frame, funding=funding)

    assert closed.status == "stop"
    assert closed.funding_status == "settled"
    assert closed.funding_r == pytest.approx(-0.2)
    assert closed.net_r == pytest.approx(-0.94)


def test_ledger_roundtrip_and_idempotent_write(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    record = _record()

    fw.write_ledger({"T:1:-1": record}, path)
    first = fw.load_ledger(path)
    fw.write_ledger(first, path)
    second = fw.load_ledger(path)

    assert first == second
    assert len(path.read_text().strip().splitlines()) == 1


def test_resolve_keeps_net_none_when_funding_incomplete() -> None:
    frame = _frame(
        [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 102.0, 99.0, 100.0),
        ]
    )
    entry_time = int(frame["time"].iloc[0]) + fw.BAR_SECONDS
    funding = FundingSeries(
        symbol="T",
        times=np.asarray([entry_time + 1], dtype=np.int64),
        rates=np.asarray([0.001], dtype=np.float64),
    )
    record = _record(signal_time=int(frame["time"].iloc[0]))

    closed = fw.resolve_record(record, frame, funding=funding)

    assert closed.status == "stop"
    assert closed.funding_status == "pending"
    assert closed.funding_r is None
    assert closed.net_r is None


def test_update_ledger_ignores_unclosed_signal_bar() -> None:
    rows = [(100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i) for i in range(12)]
    frame = _frame(rows)
    signal = fw.SignalPoint(11, -1, StructureEventKind.BOS, 100.0)
    now = int(frame["time"].iloc[10]) + fw.BAR_SECONDS

    records = fw.update_ledger(
        {},
        {"T": frame},
        {"T": [signal]},
        now=now,
        spec=fw.Spec(),
    )

    assert records == {}


def test_update_ledger_does_not_rewrite_settled_record() -> None:
    frame = _frame(
        [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 102.0, 99.0, 100.0),
        ]
    )
    settled = _record(
        status="target",
        exit_time=int(frame["time"].iloc[1]) + fw.BAR_SECONDS,
        exit_price=98.0,
        bars=1,
        gross_r=2.0,
        fee_r=0.14,
        funding_r=0.0,
        funding_status="settled",
        net_r=1.86,
    )

    updated = fw.update_ledger(
        {settled.key: settled},
        {"T": frame},
        {"T": []},
        now=int(frame["time"].iloc[-1]) + fw.BAR_SECONDS,
        spec=fw.Spec(),
    )

    assert updated[settled.key] == settled


def test_load_ledger_skips_broken_lines(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_text("{broken json\n")

    assert fw.load_ledger(path) == {}


def test_update_ledger_is_idempotent() -> None:
    rows = [(100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i) for i in range(12)]
    frame = _frame(rows)
    signal = fw.SignalPoint(10, -1, StructureEventKind.BOS, 100.0)
    now = int(frame["time"].iloc[10]) + fw.BAR_SECONDS
    records = fw.update_ledger(
        {},
        {"T": frame},
        {"T": [signal]},
        now=now,
        spec=fw.Spec(),
    )
    again = fw.update_ledger(
        records,
        {"T": frame},
        {"T": [signal]},
        now=now,
        spec=fw.Spec(),
    )

    assert len(again) == 1
    assert again[next(iter(again))].status == "open"


def test_summary_only_counts_settled_records() -> None:
    settled = _record(
        key="A",
        status="target",
        gross_r=2.0,
        fee_r=0.14,
        funding_r=0.0,
        net_r=1.86,
        funding_status="settled",
    )
    pending = _record(key="B", status="stop", gross_r=-1.0, fee_r=0.14)

    summary = fw.summarize([settled, pending])

    assert summary.n == 1
    assert summary.mean == pytest.approx(1.86)


def test_render_markdown_contains_forward_status() -> None:
    settled = _record(
        key="A",
        status="target",
        gross_r=2.0,
        fee_r=0.14,
        funding_r=0.0,
        net_r=1.86,
        funding_status="settled",
        exit_time=fw.REGISTERED_AT + 2 * fw.BAR_SECONDS,
        exit_price=98.0,
        bars=2,
    )
    report = fw.render_markdown(
        [settled],
        fw.summarize([settled]),
        fw.Spec(),
        generated_at="2026-12-07T06:00:00+00:00",
    )

    assert "4h BOS 空头前向 paper 台账" in report
    assert "162388c84f89876e" in report
    assert "已结算" in report
    assert "不是 edge" in report
