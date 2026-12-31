"""收敛扫描调度：按 bar 收盘对齐、批次上限、失败隔离与状态推进。

调度层不重复几何判定：`detect` 可注入，测试只验证“哪些对到期、写了几行、
状态怎么流转”；几何口径由 `test_convergence.py` 覆盖。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pandas import DataFrame

from chart_pattern_recognition.analysis.convergence import (
    ConvergenceAnchor,
    ConvergenceDirection,
    ConvergenceDisposition,
    ConvergenceEvaluation,
    ConvergenceLevel,
    ConvergenceState,
    ConvergenceStructure,
)
from chart_pattern_recognition.analysis.convergence_settings import (
    ConvergenceSettings,
)
from chart_pattern_recognition.analysis.convergence_store import (
    ConvergenceStore,
)
from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.core.zigzag import PivotKind
from chart_pattern_recognition.derivatives.liquidity_screen import (
    ScreenedContract,
)
from chart_pattern_recognition.derivatives.universe import (
    ContractInfo,
    ContractStatus,
    ContractType,
    UnderlyingType,
)
from chart_pattern_recognition.market.binance import (
    BinanceError,
    OhlcvResult,
    RateLimitSnapshot,
)
from chart_pattern_recognition.pipelines.convergence_jobs import (
    AdaptiveLimiter,
    ConvergenceScanner,
    DetectFn,
    Detection,
    FetchFn,
    ScanSpec,
    UniverseEntry,
    UniverseFn,
    entries_from_screen,
)

_NOW = 1_700_000_000
_STEP = 3_600


def _frame() -> DataFrame:
    return DataFrame(
        {
            "time": [_NOW - 3 * _STEP, _NOW - 2 * _STEP, _NOW - _STEP],
            "open": [100.0, 100.0, 100.0],
            "high": [101.0, 101.0, 101.0],
            "low": [99.0, 99.0, 99.0],
            "close": [100.0, 100.0, 100.0],
            "volume": [1.0, 1.0, 1.0],
        }
    )


def _structure(
    *,
    first: int = _NOW - 20 * _STEP,
    last: int = _NOW - 5 * _STEP,
    apex: int = _NOW + 20 * _STEP,
    known_at: int | None = None,
) -> ConvergenceStructure:
    return ConvergenceStructure(
        level=ConvergenceLevel.CONFIRMED_6PT,
        anchors=(
            ConvergenceAnchor(time=first, price=110.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=first + 100, price=90.0, kind=PivotKind.LOW),
            ConvergenceAnchor(time=last - 100, price=106.0, kind=PivotKind.HIGH),
            ConvergenceAnchor(time=last, price=96.0, kind=PivotKind.LOW),
        ),
        upper_slope=-0.0001,
        lower_slope=0.0001,
        apex_time=apex,
        width_start=20.0,
        width_end=10.0,
        score=0.8,
        bars_to_apex=12,
        known_at=last + 100 if known_at is None else known_at,
    )


def _evaluation(
    *,
    first: int = _NOW - 20 * _STEP,
    last: int = _NOW - 5 * _STEP,
    apex: int = _NOW + 20 * _STEP,
) -> ConvergenceEvaluation:
    structure = _structure(first=first, last=last, apex=apex)
    return ConvergenceEvaluation(
        state=ConvergenceState.FORMING,
        structure=structure,
        direction=None,
        upper_price=102.4,
        lower_price=97.6,
    )


def _no_structure(_: DataFrame, __: str, ___: int) -> Detection:
    return Detection(close=100.0, evaluation=None)


class _Recorder:
    """记录 fetch 调用，并返回固定帧。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(
        self, instrument: Instrument, interval: str, limit: int
    ) -> OhlcvResult:
        del limit
        self.calls.append((instrument.symbol, interval))
        return OhlcvResult(instrument, _frame())


def _entry(symbol: str, volume: float = 1e9) -> UniverseEntry:
    return UniverseEntry(
        instrument=Instrument.usdm(symbol), quote_volume=volume
    )


def _universe() -> list[UniverseEntry]:
    return [_entry("AAAUSDT"), _entry("BBBUSDT")]


def _empty_universe() -> list[UniverseEntry]:
    return []


def _scanner(
    store: ConvergenceStore,
    *,
    fetch: FetchFn | None = None,
    detect: DetectFn | None = None,
    universe: UniverseFn | None = None,
    batch_size: int = 10,
    heartbeat_path: Path | None = None,
) -> ConvergenceScanner:
    spec = ScanSpec(
        intervals=("1h",),
        universe_size=2,
        history_bars=60,
        batch_size=batch_size,
        requests_per_second=1000.0,
    )
    return ConvergenceScanner(
        store,
        spec=spec,
        fetch=fetch if fetch is not None else _Recorder(),
        detect=detect if detect is not None else _no_structure,
        universe=universe if universe is not None else _universe,
        heartbeat_path=heartbeat_path,
    )


def test_tick_scans_only_when_a_bar_closes() -> None:
    store = ConvergenceStore(None)
    recorder = _Recorder()
    scanner = _scanner(store, fetch=recorder)

    first = scanner.tick(_NOW)
    assert first.scanned == 2
    assert len(recorder.calls) == 2

    second = scanner.tick(_NOW)
    assert second.scanned == 0, "同一根 bar 内不应重复扫描"
    assert len(recorder.calls) == 2

    third = scanner.tick(_NOW + _STEP)
    assert third.scanned == 2
    assert len(recorder.calls) == 4


def test_max_pairs_caps_pairs_per_tick() -> None:
    store = ConvergenceStore(None)
    scanner = _scanner(store)

    report = scanner.tick(_NOW, max_pairs=1)

    assert report.due == 2
    assert report.scanned == 1


def test_tick_scans_all_due_by_default() -> None:
    store = ConvergenceStore(None)
    scanner = _scanner(store)

    report = scanner.tick(_NOW)

    assert report.scanned == 2


def test_fetch_failure_is_isolated() -> None:
    store = ConvergenceStore(None)

    def fetch(instrument: Instrument, interval: str, limit: int) -> OhlcvResult:
        del interval, limit
        if instrument.symbol == "BADUSDT":
            raise BinanceError("boom")
        return OhlcvResult(instrument, _frame())

    scanner = ConvergenceScanner(
        store,
        spec=ScanSpec(
            intervals=("1h",),
            universe_size=2,
            history_bars=60,
            requests_per_second=1000.0,
        ),
        fetch=fetch,
        detect=_no_structure,
        universe=lambda: [_entry("AAAUSDT"), _entry("BADUSDT")],
    )

    report = scanner.tick(_NOW)

    assert report.scanned == 1
    assert report.failed == 1
    assert report.sample_error == "boom", "失败原因必须回传给状态栏"


def test_rate_limit_aborts_remaining_batch() -> None:
    store = ConvergenceStore(None)
    calls: list[str] = []

    def fetch(instrument: Instrument, interval: str, limit: int) -> OhlcvResult:
        del interval, limit
        calls.append(instrument.symbol)
        raise BinanceError("Binance 返回 HTTP 418")

    scanner = ConvergenceScanner(
        store,
        spec=ScanSpec(
            intervals=("1h",),
            universe_size=3,
            history_bars=60,
            max_workers=1,
            requests_per_second=1000.0,
        ),
        fetch=fetch,
        detect=_no_structure,
        universe=lambda: [
            _entry("AAAUSDT"),
            _entry("BBBUSDT"),
            _entry("CCCUSDT"),
        ],
    )

    report = scanner.tick(_NOW)

    assert report.rate_limited is True
    assert report.error is not None
    assert report.scanned == 0
    assert len(calls) < 3, "被限流后应停止提交剩余对，避免延长封禁"


def test_failed_pair_retries_on_next_bar() -> None:
    store = ConvergenceStore(None)
    attempts: list[int] = []

    def fetch(instrument: Instrument, interval: str, limit: int) -> OhlcvResult:
        del instrument, interval, limit
        attempts.append(1)
        raise BinanceError("boom")

    scanner = ConvergenceScanner(
        store,
        spec=ScanSpec(
            intervals=("1h",),
            universe_size=1,
            history_bars=60,
            requests_per_second=1000.0,
        ),
        fetch=fetch,
        detect=_no_structure,
        universe=lambda: [_entry("AAAUSDT")],
    )

    scanner.tick(_NOW)
    assert len(attempts) == 1
    scanner.tick(_NOW + _STEP)
    assert len(attempts) == 2


def test_universe_failure_does_not_raise() -> None:
    store = ConvergenceStore(None)

    def broken_universe() -> list[UniverseEntry]:
        raise BinanceError("universe down")

    scanner = ConvergenceScanner(
        store,
        spec=ScanSpec(
            intervals=("1h",),
            universe_size=2,
            history_bars=60,
            requests_per_second=1000.0,
        ),
        fetch=_Recorder(),
        detect=_no_structure,
        universe=broken_universe,
    )

    report = scanner.tick(_NOW)

    assert report.scanned == 0
    assert report.error is not None


def test_tick_creates_candidate_from_detection() -> None:
    store = ConvergenceStore(None)

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return Detection(close=100.0, evaluation=_evaluation())

    scanner = _scanner(store, detect=detect)

    report = scanner.tick(_NOW)

    assert report.created == 2
    assert len(store.list_candidates(active_only=True)) == 2


def _frame_with_closes(
    closes: list[float], *, start: int, step: int = _STEP
) -> DataFrame:
    times = [start + index * step for index in range(len(closes))]
    return DataFrame(
        {
            "time": times,
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "volume": [1.0 for _ in closes],
        }
    )


def test_old_broken_out_structure_is_not_created_from_scratch() -> None:
    store = ConvergenceStore(None)
    structure = _structure(known_at=_NOW - 100 * _STEP)
    frame = _frame_with_closes(
        [90.0, 90.0, 90.0] + [100.0] * 7, start=_NOW - 10 * _STEP
    )

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return Detection(
            close=90.0,
            evaluation=ConvergenceEvaluation(
                state=ConvergenceState.BROKEN_OUT,
                structure=structure,
                direction=ConvergenceDirection.DOWN,
                upper_price=102.0,
                lower_price=98.0,
            ),
        )

    def fetch(
        instrument: Instrument, interval: str, limit: int
    ) -> OhlcvResult:
        del interval, limit
        return OhlcvResult(instrument, frame)

    scanner = _scanner(
        store,
        fetch=fetch,
        detect=detect,
        universe=lambda: [_entry("AAAUSDT")],
    )

    report = scanner.tick(_NOW)

    assert report.created == 0, "很久以前的突破不应在建首轮补建"
    assert store.list_candidates(active_only=False) == []


def test_recent_broken_out_structure_is_created_with_backfill() -> None:
    store = ConvergenceStore(None)
    structure = _structure(known_at=_NOW - 100 * _STEP)
    frame = _frame_with_closes([90.0, 100.0, 100.0], start=_NOW - 3 * _STEP)

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return Detection(
            close=90.0,
            evaluation=ConvergenceEvaluation(
                state=ConvergenceState.BROKEN_OUT,
                structure=structure,
                direction=ConvergenceDirection.DOWN,
                upper_price=102.0,
                lower_price=98.0,
            ),
        )

    def fetch(
        instrument: Instrument, interval: str, limit: int
    ) -> OhlcvResult:
        del interval, limit
        return OhlcvResult(instrument, frame)

    scanner = _scanner(
        store,
        fetch=fetch,
        detect=detect,
        universe=lambda: [_entry("AAAUSDT")],
    )

    report = scanner.tick(_NOW)

    assert report.created == 1
    assert report.breakouts == 1
    candidate = store.list_candidates(active_only=True)[0]
    assert candidate.breakout_stage == 1
    assert candidate.breakout_at == _NOW - 3 * _STEP
    assert candidate.direction is ConvergenceDirection.DOWN


def test_archived_slot_allows_overlapping_structure_with_newer_known_at() -> None:
    store = ConvergenceStore(None)
    old = store.upsert(
        market=Market.USDM,
        symbol="AAAUSDT",
        interval="1h",
        evaluation=_evaluation(),
        now=_NOW - 10 * _STEP,
    )
    store.set_disposition(
        old.candidate_id, ConvergenceDisposition.HANDLED, now=_NOW - 9 * _STEP
    )
    store.archive_disposed(now=_NOW - 8 * _STEP)
    structure = _structure(
        first=_NOW - 15 * _STEP,
        last=_NOW - 3 * _STEP,
    )
    frame = _frame_with_closes([100.0, 100.0, 90.0], start=_NOW - 4 * _STEP)

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return Detection(
            close=90.0,
            evaluation=ConvergenceEvaluation(
                state=ConvergenceState.BROKEN_OUT,
                structure=structure,
                direction=ConvergenceDirection.DOWN,
                upper_price=102.0,
                lower_price=98.0,
            ),
        )

    def fetch(
        instrument: Instrument, interval: str, limit: int
    ) -> OhlcvResult:
        del interval, limit
        return OhlcvResult(instrument, frame)

    scanner = _scanner(
        store,
        fetch=fetch,
        detect=detect,
        universe=lambda: [_entry("AAAUSDT")],
    )

    report = scanner.tick(_NOW)

    assert report.created == 1, "known_at 更晚的重叠结构应重新进入监控"
    rows = store.list_candidates(active_only=True)
    assert len(rows) == 1
    assert rows[0].id != old.candidate_id
    assert rows[0].structure.known_at == structure.known_at
    old_row = store.get(old.candidate_id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED
    assert old_row.archived_at is not None


def test_tick_does_not_expire_candidates() -> None:
    store = ConvergenceStore(None)
    store.upsert(
        market=Market.USDM,
        symbol="OLDUSDT",
        interval="1h",
        evaluation=_evaluation(apex=_NOW - 10 * _STEP),
        now=_NOW - 10 * _STEP,
    )

    scanner = _scanner(store, universe=_empty_universe)
    report = scanner.tick(_NOW)

    assert report.expired == 0
    candidate = store.list_candidates(active_only=False)[0]
    assert candidate.state is ConvergenceState.FORMING


def test_tick_reloads_server_settings() -> None:
    store = ConvergenceStore(None)
    recorder = _Recorder()
    universe_calls: list[int] = []
    entries = [_entry("AAAUSDT"), _entry("BBBUSDT")]

    def universe() -> list[UniverseEntry]:
        universe_calls.append(1)
        return entries

    scanner = _scanner(store, fetch=recorder, universe=universe)
    first = scanner.tick(_NOW)
    assert first.scanned == 2
    assert len(universe_calls) == 1

    store.save_settings(
        ConvergenceSettings(universe_size=1, intervals=("1h", "4h")),
        now=_NOW + 1,
    )
    entries[:] = [_entry("AAAUSDT")]
    second = scanner.tick(_NOW + _STEP)

    assert len(universe_calls) == 2, "标的池变化应立即刷新宇宙"
    assert second.universe == 1
    assert second.scanned == 2, "新周期应自动补扫"
    assert {interval for _, interval in recorder.calls[-2:]} == {"1h", "4h"}


def test_scan_spec_defaults_to_100_symbols() -> None:
    assert ScanSpec().universe_size == 100


def test_tick_persists_universe_volume() -> None:
    store = ConvergenceStore(None)

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return Detection(close=100.0, evaluation=_evaluation())

    scanner = _scanner(
        store,
        detect=detect,
        universe=lambda: [_entry("AAAUSDT", 7.5e8)],
    )

    scanner.tick(_NOW)

    candidates = store.list_candidates(active_only=True)
    assert len(candidates) == 1
    assert candidates[0].volume == pytest.approx(7.5e8)


def test_missing_structure_invalidates_active_candidate() -> None:
    store = ConvergenceStore(None)

    detections: list[Detection] = [
        Detection(close=100.0, evaluation=_evaluation()),
        Detection(close=100.0, evaluation=None),
    ]

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return detections.pop(0)

    scanner = _scanner(
        store, detect=detect, universe=lambda: [_entry("AAAUSDT")]
    )

    scanner.tick(_NOW)
    report = scanner.tick(_NOW + _STEP)

    assert report.invalidated == 1
    candidates = store.list_candidates(active_only=False)
    assert len(candidates) == 1
    assert candidates[0].state is ConvergenceState.INVALIDATED


def test_new_structure_expires_previous_candidate() -> None:
    store = ConvergenceStore(None)
    detections: list[Detection] = [
        Detection(close=100.0, evaluation=_evaluation()),
        Detection(
            close=100.0,
            evaluation=_evaluation(first=_NOW - 2 * _STEP, last=_NOW - _STEP),
        ),
    ]

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return detections.pop(0)

    scanner = _scanner(
        store, detect=detect, universe=lambda: [_entry("AAAUSDT")]
    )

    scanner.tick(_NOW)
    old = store.latest(market=Market.USDM, symbol="AAAUSDT", interval="1h")
    assert old is not None

    report = scanner.tick(_NOW + _STEP)

    assert report.expired == 1
    assert report.created == 1
    old_row = store.get(old.id)
    assert old_row is not None
    assert old_row.state is ConvergenceState.EXPIRED
    latest = store.latest(market=Market.USDM, symbol="AAAUSDT", interval="1h")
    assert latest is not None
    assert latest.id != old.id
    assert latest.state is ConvergenceState.FORMING


def test_breakout_marks_candidate_broken_out() -> None:
    store = ConvergenceStore(None)

    detections: list[Detection] = [
        Detection(close=100.0, evaluation=_evaluation()),
        Detection(close=120.0, evaluation=None),
    ]

    def detect(_: DataFrame, __: str, ___: int) -> Detection:
        return detections.pop(0)

    scanner = _scanner(
        store, detect=detect, universe=lambda: [_entry("AAAUSDT")]
    )

    scanner.tick(_NOW)
    report = scanner.tick(_NOW + _STEP)

    assert report.broken_out == 1
    candidates = store.list_candidates(active_only=False)
    assert len(candidates) == 1
    assert candidates[0].state is ConvergenceState.BROKEN_OUT
    assert candidates[0].direction is ConvergenceDirection.UP


def test_tick_writes_heartbeat(tmp_path: Path) -> None:
    store = ConvergenceStore(None)
    heartbeat = tmp_path / "heartbeat.json"
    scanner = _scanner(store, heartbeat_path=heartbeat)

    scanner.tick(_NOW)

    payload = json.loads(heartbeat.read_text(encoding="utf-8"))
    assert payload["at"] == _NOW
    assert payload["scanned"] == 2


def test_scan_spec_rejects_empty_intervals() -> None:
    with pytest.raises(ValueError):
        ScanSpec(intervals=())


def test_scan_spec_rejects_non_positive_rate() -> None:
    with pytest.raises(ValueError):
        ScanSpec(requests_per_second=0.0)


def _screened(symbol: str, volume: float) -> ScreenedContract:
    return ScreenedContract(
        contract=ContractInfo(
            symbol=symbol,
            base_asset=symbol.removesuffix("USDT"),
            quote_asset="USDT",
            margin_asset="USDT",
            underlying_type=UnderlyingType.COIN,
            underlying_sub_type="",
            contract_type=ContractType.PERPETUAL,
            status=ContractStatus.TRADING,
            onboard_ms=None,
            delivery_ms=None,
            tick_size=None,
            step_size=None,
            min_notional=None,
        ),
        quote_volume=volume,
        spread_bp=5.0,
    )


def test_entries_from_screen_skips_invalid_symbols() -> None:
    """交易所目录里出现非 ASCII 交易对时，不能打断整个宇宙拉取。"""
    entries = entries_from_screen(
        [
            _screened("BTCUSDT", 3.0),
            _screened("牛来USDT", 2.0),
            _screened("ETHUSDT", 1.0),
        ]
    )

    assert [item.instrument.symbol for item in entries] == ["BTCUSDT", "ETHUSDT"]


def test_entries_from_screen_preserves_input_order() -> None:
    """排序由筛选层负责，转换层只做身份解析，不重排。"""
    entries = entries_from_screen(
        [_screened("BBBUSDT", 5.0), _screened("AAAUSDT", 1.0)]
    )

    assert [item.instrument.symbol for item in entries] == ["BBBUSDT", "AAAUSDT"]


def test_entries_from_screen_keeps_quote_volume() -> None:
    entries = entries_from_screen([_screened("AAAUSDT", 2_500_000.0)])

    assert entries[0].quote_volume == 2_500_000.0


def test_limiter_starts_at_three_per_second() -> None:
    limiter = AdaptiveLimiter(8.0)

    assert limiter.rate == pytest.approx(3.0)


def test_limiter_drops_to_one_near_the_cap() -> None:
    limiter = AdaptiveLimiter(8.0)

    limiter.note(RateLimitSnapshot(used_weight_1m=2000, retry_after=None))

    assert limiter.rate == pytest.approx(1.0)


def test_limiter_caps_at_medium_weight() -> None:
    limiter = AdaptiveLimiter(8.0)

    limiter.note(RateLimitSnapshot(used_weight_1m=1300, retry_after=None))

    assert limiter.rate <= 2.0


def test_limiter_ramps_up_when_weight_is_low() -> None:
    limiter = AdaptiveLimiter(8.0)

    for _ in range(100):
        limiter.note(RateLimitSnapshot(used_weight_1m=100, retry_after=None))

    assert limiter.rate == pytest.approx(8.0), "低权重时应加速到上限"


def test_limiter_pauses_on_retry_after() -> None:
    limiter = AdaptiveLimiter(8.0)

    limiter.note(RateLimitSnapshot(used_weight_1m=None, retry_after=30))

    assert limiter.paused_for() > 25.0
    assert limiter.rate == pytest.approx(1.0)


def test_limiter_rejects_non_positive_max_rate() -> None:
    with pytest.raises(ValueError):
        AdaptiveLimiter(0.0)
