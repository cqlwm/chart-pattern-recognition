"""对称三角形 paper 前向台账：信号过滤、结算与幂等。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from chart_pattern_recognition.core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
)
from chart_pattern_recognition.evaluation.convergence_forward import (
    ForwardRecord,
    load_ledger,
    resolve,
    to_signals,
    write_ledger,
)

_BAR_SECONDS = 4 * 3600


def _match(
    kind: PatternKind = PatternKind.SYMMETRIC_TRIANGLE,
    direction: PatternDirection = PatternDirection.BULLISH,
    *,
    status: PatternStatus = PatternStatus.CONFIRMED,
    confirmed_at_index: int | None = 10,
) -> PatternMatch:
    return PatternMatch(
        id=f"{kind.value}-0-8",
        kind=kind,
        direction=direction,
        status=status,
        forming_reason=None,
        score=0.8,
        start_index=0,
        end_index=8,
        confirmed_at_index=confirmed_at_index,
        points=(),
        guides=(),
    )


def _bars(count: int = 90) -> pd.DataFrame:
    values = np.full(count, 100.0)
    return pd.DataFrame(
        {
            "time": np.arange(count, dtype=np.int64) * _BAR_SECONDS,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values,
            "volume": np.full(count, 10.0),
        }
    )


def _close_atr(count: int = 90) -> tuple[np.ndarray, np.ndarray]:
    return np.full(count, 100.0), np.full(count, 2.0)


def test_to_signals_filters_before_freeze() -> None:
    close, atr = _close_atr()
    times = np.arange(len(close), dtype=np.int64) * _BAR_SECONDS
    freeze = int(times[11])

    signals = to_signals(
        "BTCUSDT",
        [_match()],
        close,
        atr,
        times,
        start_time=freeze,
    )

    assert signals == [], "确认根时间早于冻结时间不得计入前向"


def test_to_signals_emits_after_freeze() -> None:
    close, atr = _close_atr()
    times = np.arange(len(close), dtype=np.int64) * _BAR_SECONDS
    freeze = int(times[9])

    signals = to_signals(
        "BTCUSDT",
        [_match()],
        close,
        atr,
        times,
        start_time=freeze,
    )

    assert len(signals) == 1
    signal = signals[0]
    assert signal.direction == 1
    assert signal.confirm_time == int(times[10])
    assert signal.key == f"BTCUSDT:{int(times[10])}"
    assert signal.entry == 100.0
    assert signal.stop == 98.0
    assert signal.target == 106.0
    assert signal.status == "open"


def test_to_signals_skips_non_convergence_and_forming() -> None:
    close, atr = _close_atr()
    times = np.arange(len(close), dtype=np.int64) * _BAR_SECONDS

    signals = to_signals(
        "BTCUSDT",
        [
            _match(kind=PatternKind.DOUBLE_TOP),
            _match(status=PatternStatus.FORMING, confirmed_at_index=None),
            _match(direction=PatternDirection.NEUTRAL),
        ],
        close,
        atr,
        times,
        start_time=0,
    )

    assert signals == []


def test_resolve_target() -> None:
    bars = _bars()
    record = _record(direction=1)
    bars.loc[12, ["high", "low", "close"]] = [107.0, 99.0, 106.0]

    resolved = resolve(record, bars)

    assert resolved.status == "target"
    assert resolved.exit_price == 106.0
    assert resolved.bars == 2
    assert resolved.net_r is not None and resolved.net_r < 3.0


def test_resolve_stop() -> None:
    bars = _bars()
    record = _record(direction=-1)
    bars.loc[12, ["open", "high", "low", "close"]] = [101.0, 103.0, 95.0, 100.0]

    resolved = resolve(record, bars)

    assert resolved.status == "stop"
    assert resolved.exit_price == 102.0
    assert resolved.net_r is not None and resolved.net_r < -1.0


def test_resolve_same_bar_stop_wins() -> None:
    bars = _bars()
    record = _record(direction=1)
    bars.loc[12, ["high", "low", "close"]] = [107.0, 97.0, 100.0]

    resolved = resolve(record, bars)

    assert resolved.status == "stop", "同根触及止损与目标时止损优先"


def test_resolve_timeout() -> None:
    bars = _bars(100)
    record = _record(direction=1)

    resolved = resolve(record, bars, max_hold_bars=10)

    assert resolved.status == "timeout"
    assert resolved.exit_price == 100.0
    assert resolved.bars == 10


def test_resolve_keeps_open_when_data_missing() -> None:
    bars = _bars(11)
    record = _record(direction=1)

    resolved = resolve(record, bars)

    assert resolved.status == "open"


def test_ledger_roundtrip(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    record = _record(direction=1)
    write_ledger({record.key: record}, ledger)

    loaded = load_ledger(ledger)

    assert list(loaded) == [record.key]
    assert loaded[record.key].entry == record.entry
    assert loaded[record.key].status == "open"


def test_ledger_ignores_bad_lines(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("{bad json}\n", encoding="utf-8")

    assert load_ledger(ledger) == {}


def _record(direction: int) -> ForwardRecord:
    entry = 100.0
    return ForwardRecord(
        key="BTCUSDT:144000",
        symbol="BTCUSDT",
        confirm_time=144000,
        direction=direction,
        entry=entry,
        atr=2.0,
        stop=entry - direction * 2.0,
        target=entry + direction * 6.0,
        status="open",
        exit_time=None,
        exit_price=None,
        bars=0,
        net_r=None,
        recorded_at=0,
    )
