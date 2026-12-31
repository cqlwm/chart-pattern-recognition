"""常驻调度：UTC 触发时刻、启动补一轮、失败隔离、心跳与运行记录。"""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from chart_pattern_recognition.core.instruments import Instrument
from chart_pattern_recognition.evaluation import base_rate_forward
from chart_pattern_recognition.market.klines_store import KlineKey, KlineStore
from chart_pattern_recognition.pipelines import jobs
from chart_pattern_recognition.pipelines.jobs import (
    jobs_enabled,
    next_derivatives_due,
    next_forward_due,
    run_forever,
    run_once,
)


class _FakeClock:
    """可推进的秒级时钟；`wait` 推进时间但不真正睡眠。"""

    def __init__(self, start: datetime) -> None:
        self.now = int(start.timestamp())

    def __call__(self) -> int:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += int(seconds)

    def wait(self, seconds: float) -> bool:
        self.advance(seconds)
        return False


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)  # type: ignore[arg-type]


def _read_runs(path: Path) -> list[dict[str, object]]:
    lines = (path / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_next_derivatives_due_before_minute_five_stays_in_hour() -> None:
    due = next_derivatives_due(_utc(2026, 12, 7, 9, 4, 59))
    assert due == _utc(2026, 12, 7, 9, 5), f"应在本小时 :05，实际 {due}"


def test_next_derivatives_due_at_minute_five_rolls_next_hour() -> None:
    due = next_derivatives_due(_utc(2026, 12, 7, 9, 5))
    assert due == _utc(2026, 12, 7, 10, 5), f"边界应跳到下一小时，实际 {due}"


def test_next_forward_due_targets_four_hour_close() -> None:
    due = next_forward_due(_utc(2026, 12, 7, 3, 59))
    assert due == _utc(2026, 12, 7, 4, 5), f"应等 04:05，实际 {due}"


def test_next_forward_due_wraps_to_next_day_after_last_close() -> None:
    due = next_forward_due(_utc(2026, 12, 7, 20, 5))
    assert due == _utc(2026, 12, 8, 0, 5), f"应跨到次日 00:05，实际 {due}"


def test_jobs_enabled_reads_env_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CPR_TEST_JOB", "off")
    assert jobs_enabled("CPR_TEST_JOB") is False
    monkeypatch.setenv("CPR_TEST_JOB", "1")
    assert jobs_enabled("CPR_TEST_JOB") is True
    monkeypatch.delenv("CPR_TEST_JOB")
    assert jobs_enabled("CPR_TEST_JOB", default=False) is False


def test_run_once_writes_records_and_heartbeat(tmp_path: Path) -> None:
    calls: list[int] = []
    now = int(_utc(2026, 12, 7, 9, 5).timestamp())

    def derivatives(moment: int) -> str:
        calls.append(moment)
        return "4 项，32 行"

    def forward(moment: int) -> str:
        calls.append(moment)
        return "records=3"

    outcomes = run_once(
        now=now,
        jobs_dir=tmp_path,
        derivatives_fn=derivatives,
        forward_fn=forward,
    )

    assert [item.status for item in outcomes] == ["ok", "ok"], outcomes
    assert calls == [now, now], "每个启用的任务都应收到同一时刻"
    runs = _read_runs(tmp_path)
    assert [item["job"] for item in runs] == ["derivatives", "forward"]
    heartbeat = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert heartbeat["updated_at"] == now
    assert heartbeat["next_derivatives"] == int(_utc(2026, 12, 7, 10, 5).timestamp())
    assert heartbeat["next_forward"] == int(_utc(2026, 12, 7, 12, 5).timestamp())


def test_run_once_isolates_failure_and_keeps_other_job(tmp_path: Path) -> None:
    now = int(_utc(2026, 12, 7, 9, 5).timestamp())

    def derivatives(moment: int) -> str:
        raise RuntimeError("交易所超时")

    def forward(moment: int) -> str:
        return "records=3"

    outcomes = run_once(
        now=now,
        jobs_dir=tmp_path,
        derivatives_fn=derivatives,
        forward_fn=forward,
    )

    assert [item.status for item in outcomes] == ["error", "ok"], outcomes
    assert outcomes[0].error == "交易所超时"
    runs = _read_runs(tmp_path)
    assert runs[0]["status"] == "error"
    assert runs[1]["status"] == "ok"
    heartbeat = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert heartbeat["last_jobs"][0]["error"] == "交易所超时"


def test_run_once_disabled_jobs_writes_empty_heartbeat(tmp_path: Path) -> None:
    now = int(_utc(2026, 12, 7, 9, 5).timestamp())
    outcomes = run_once(
        now=now,
        jobs_dir=tmp_path,
        derivatives=False,
        forward=False,
    )
    assert outcomes == []
    heartbeat = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert heartbeat["last_jobs"] == []


def test_run_forever_runs_startup_then_hourly(tmp_path: Path) -> None:
    clock = _FakeClock(_utc(2026, 12, 7, 9, 0))
    calls: list[int] = []

    def derivatives(moment: int) -> str:
        calls.append(moment)
        return "ok"

    run_forever(
        jobs_dir=tmp_path,
        derivatives=True,
        forward=False,
        clock=clock,
        wait=clock.wait,
        max_cycles=2,
        derivatives_fn=derivatives,
    )

    assert calls == [
        int(_utc(2026, 12, 7, 9, 0).timestamp()),
        int(_utc(2026, 12, 7, 9, 5).timestamp()),
        int(_utc(2026, 12, 7, 10, 5).timestamp()),
    ], "应先补一轮，再按 :05 触发"


def test_run_forever_runs_forward_on_four_hour_close(tmp_path: Path) -> None:
    clock = _FakeClock(_utc(2026, 12, 7, 3, 0))
    calls: list[int] = []

    def forward(moment: int) -> str:
        calls.append(moment)
        return "ok"

    run_forever(
        jobs_dir=tmp_path,
        derivatives=False,
        forward=True,
        clock=clock,
        wait=clock.wait,
        max_cycles=1,
        forward_fn=forward,
    )

    assert calls == [
        int(_utc(2026, 12, 7, 3, 0).timestamp()),
        int(_utc(2026, 12, 7, 4, 5).timestamp()),
    ], f"应在 04:05 触发，实际 {calls}"


def test_run_forever_stops_on_event_and_survives_failure(tmp_path: Path) -> None:
    clock = _FakeClock(_utc(2026, 12, 7, 9, 0))
    stop = threading.Event()
    calls: list[int] = []

    def derivatives(moment: int) -> str:
        calls.append(moment)
        raise RuntimeError("boom")

    def wait(seconds: float) -> bool:
        stop.set()
        return True

    run_forever(
        jobs_dir=tmp_path,
        derivatives=True,
        forward=False,
        clock=clock,
        wait=wait,
        stop=stop,
        derivatives_fn=derivatives,
    )

    assert len(calls) == 1, "启动失败后仍应等待，而不是退出"
    runs = _read_runs(tmp_path)
    assert runs[-1]["status"] == "error"

def test_run_once_updates_base_rate_after_perp_bos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = int(_utc(2026, 12, 7, 4, 5).timestamp())
    calls: list[tuple[str, object]] = []

    def fake_perp(moment: int, *, fetch: bool = False) -> SimpleNamespace:
        calls.append(("perp", (moment, fetch)))
        return SimpleNamespace(total=3, n=2, pending=1, open=0)

    def fake_refresh_5m(moment: int) -> str:
        calls.append(("refresh_5m", moment))
        return "8 symbols"

    def fake_base_rate(
        *, now: int, intervals: Sequence[str] = ("4h",)
    ) -> tuple[base_rate_forward.ForwardUpdate, ...]:
        calls.append(("base_rate", tuple(intervals)))
        return (
            base_rate_forward.ForwardUpdate(
                hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
                interval="4h",
                status="pending",
                n=0,
                min_forward_n=100,
                added=0,
                total=0,
                data_end="2026-12-29T08:00:00+00:00",
                ledger_rows=0,
            ),
            base_rate_forward.ForwardUpdate(
                hypothesis_id="R-BASE-ATLAS-5M-001",
                interval="5m",
                status="pending",
                n=0,
                min_forward_n=50,
                added=0,
                total=0,
                data_end="2026-12-29T14:35:00+00:00",
                ledger_rows=0,
            ),
        )

    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.perp_bos_forward.update", fake_perp
    )
    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.refresh_base_rate_5m", fake_refresh_5m
    )
    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.base_rate_forward.update_active",
        fake_base_rate,
    )

    outcomes = run_once(
        now=now,
        jobs_dir=tmp_path,
        derivatives=False,
        forward=True,
    )

    assert [item.status for item in outcomes] == ["ok"]
    assert calls == [
        ("perp", (now, True)),
        ("refresh_5m", now),
        ("base_rate", ("4h", "5m")),
    ], "应依次更新 4h、刷新 5m 缓存，再同时采样 4h 与 5m 基率"
    assert "klines_5m=8 symbols" in outcomes[0].detail
    assert (
        "base_rate=R-BASE-SQUEEZE-4H-LONG-002 pending n=0/100 +0"
        in outcomes[0].detail
    )
    assert (
        "R-BASE-ATLAS-5M-001 pending n=0/50 +0" in outcomes[0].detail
    )
    runs = _read_runs(tmp_path)
    assert runs[0]["status"] == "ok"
    assert runs[0]["detail"] == outcomes[0].detail


def test_run_once_marks_forward_error_when_base_rate_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = int(_utc(2026, 12, 7, 4, 5).timestamp())

    def fake_perp(moment: int, *, fetch: bool = False) -> SimpleNamespace:
        return SimpleNamespace(total=3, n=2, pending=1, open=0)

    def fake_refresh_5m(moment: int) -> str:
        return "8 symbols"

    def fake_base_rate(
        *, now: int, intervals: Sequence[str] = ("4h",)
    ) -> tuple[base_rate_forward.ForwardUpdate, ...]:
        return (
            base_rate_forward.ForwardUpdate(
                hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
                interval="4h",
                status="error",
                n=0,
                min_forward_n=100,
                added=0,
                total=0,
                data_end=None,
                ledger_rows=0,
                note="缺 4h K 线",
            ),
        )

    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.perp_bos_forward.update", fake_perp
    )
    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.refresh_base_rate_5m", fake_refresh_5m
    )
    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.base_rate_forward.update_active",
        fake_base_rate,
    )

    outcomes = run_once(
        now=now,
        jobs_dir=tmp_path,
        derivatives=False,
        forward=True,
    )

    assert [item.status for item in outcomes] == ["error"]
    assert outcomes[0].error is not None
    assert "perp_bos 已更新（records=3）" in outcomes[0].error
    assert "klines_5m=8 symbols" in outcomes[0].error
    assert "基率前向失败" in outcomes[0].error
    assert "R-BASE-SQUEEZE-4H-LONG-002: 缺 4h K 线" in outcomes[0].error
    runs = _read_runs(tmp_path)
    assert runs[0]["status"] == "error"
    recorded_error = runs[0]["error"]
    assert isinstance(recorded_error, str)
    assert "基率前向失败" in recorded_error


def test_run_once_keeps_4h_sampling_when_5m_refresh_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = int(_utc(2026, 12, 7, 4, 5).timestamp())
    base_rate_intervals: list[tuple[str, ...]] = []

    def fake_perp(moment: int, *, fetch: bool = False) -> SimpleNamespace:
        return SimpleNamespace(total=3, n=2, pending=1, open=0)

    def fake_refresh_5m(moment: int) -> str:
        raise RuntimeError("Binance 超时")

    def fake_base_rate(
        *, now: int, intervals: Sequence[str] = ("4h",)
    ) -> tuple[base_rate_forward.ForwardUpdate, ...]:
        base_rate_intervals.append(tuple(intervals))
        assert tuple(intervals) == ("4h",)
        return (
            base_rate_forward.ForwardUpdate(
                hypothesis_id="R-BASE-SQUEEZE-4H-LONG-002",
                interval="4h",
                status="pending",
                n=0,
                min_forward_n=100,
                added=0,
                total=0,
                data_end="2026-12-29T08:00:00+00:00",
                ledger_rows=0,
            ),
        )

    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.perp_bos_forward.update", fake_perp
    )
    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.refresh_base_rate_5m", fake_refresh_5m
    )
    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.base_rate_forward.update_active",
        fake_base_rate,
    )

    outcomes = run_once(
        now=now,
        jobs_dir=tmp_path,
        derivatives=False,
        forward=True,
    )

    assert [item.status for item in outcomes] == ["error"]
    assert outcomes[0].error is not None
    error = outcomes[0].error
    assert "perp_bos 已更新（records=3）" in error
    assert "5m K 线刷新失败：Binance 超时" in error
    assert "仅完成 4h 采样" in error
    assert "R-BASE-SQUEEZE-4H-LONG-002 pending n=0/100 +0" in error
    assert base_rate_intervals == [("4h",)], "5m 刷新失败后只能跑 4h 采样"


def testrefresh_base_rate_5m_uses_existing_tail_and_targets_frozen_symbols(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = int(_utc(2026, 12, 7, 4, 5).timestamp())
    last_btc = now - 300
    key = KlineKey.from_instrument(Instrument.usdm("BTCUSDT"), "5m")
    KlineStore(cache_dir=tmp_path).write(
        key,
        pd.DataFrame(
            {
                "time": [last_btc],
                "open": [1.0],
                "high": [2.0],
                "low": [0.5],
                "close": [1.5],
                "volume": [10.0],
            }
        ),
        earliest_verified=None,
    )
    calls: list[tuple[str, str, int, int, Path]] = []

    def fake_load(
        instrument: Instrument,
        interval: str,
        start_ts: int,
        end_ts: int,
        *,
        cache_dir: Path,
    ) -> SimpleNamespace:
        calls.append((instrument.key, interval, start_ts, end_ts, cache_dir))
        return SimpleNamespace()

    monkeypatch.setattr(
        "chart_pattern_recognition.pipelines.jobs.load_ohlcv_range", fake_load
    )

    summary = jobs.refresh_base_rate_5m(
        now, cache_dir=tmp_path, symbols=("BTCUSDT", "ETHUSDT")
    )

    assert summary == "2 symbols"
    assert calls == [
        (
            "binance:usdm:BTCUSDT",
            "5m",
            last_btc,
            now,
            tmp_path,
        ),
        (
            "binance:usdm:ETHUSDT",
            "5m",
            now - 30 * 24 * 3600,
            now,
            tmp_path,
        ),
    ], "已有缓存从最后一根时间戳补起，空缓存回看 30 天"
