"""区间收敛后台扫描：按 bar 收盘对齐的 tick 调度。

设计要点：

- 不是「跑很久的一次性命令」，而是「每隔几秒醒一次、只处理到期对」的调度器。
  单轮崩溃不丢状态：候选与事件都在 SQLite，重启后从 `latest` 继续。
- 到期条件 = 该 ``(symbol, interval)`` 最后一根已收盘 bar 比上次处理的新。
  因此 400 品种的 1h 增量每根 bar 只处理一次，与轮询频率无关。
- `fetch` / `detect` / `universe` 均可注入，测试不触网。
- 单对失败只计数，不中断整轮；失败对在下一根 bar 重试。
- 心跳写 `.data/convergence/heartbeat.json`，供前端显示扫描状态。

本模块只做调度与落库，不重复几何判定（见 `analysis/convergence.py`），
也不产生交易信号。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from pandas import DataFrame

from .analysis.convergence import (
    DEFAULT_CONVERGENCE_SPEC,
    TERMINAL_STATES,
    TRACKED_STATES,
    ConvergenceEvaluation,
    ConvergenceEventKind,
    ConvergenceSpec,
    ConvergenceState,
    evaluate_convergence,
    structure_state,
    track_breakouts,
)
from .analysis.convergence_settings import DEFAULT_SCAN_INTERVALS
from .analysis.convergence_store import ConvergenceCandidate, ConvergenceStore
from .atr import atr_series
from .derivatives.liquidity_screen import (
    PRODUCTION_SCREEN_SPEC,
    ScreenedContract,
    ScreenSpec,
    screen_universe,
    select_by_quota,
)
from .derivatives.universe import UniverseError, fetch_book_tickers, fetch_snapshot
from .instruments import Instrument, InstrumentError, Market
from .intervals import (
    bar_close,
    bar_open,
    bars_between,
    shift_open,
    validate_interval,
)
from .market.binance import (
    BinanceError,
    OhlcvResult,
    RateLimitSnapshot,
    set_rate_limit_observer,
    shared_client,
)
from .zigzag import zigzag_indicator

__all__ = [
    "DEFAULT_HEARTBEAT_PATH",
    "DEFAULT_SCAN_SPEC",
    "AdaptiveLimiter",
    "ConvergenceScanner",
    "DetectFn",
    "Detection",
    "FetchFn",
    "ScanSpec",
    "TickReport",
    "UniverseEntry",
    "UniverseFn",
    "detect_frame",
    "entries_from_screen",
    "fetch_screened_usdm",
    "settled_index",
]

DEFAULT_HEARTBEAT_PATH = Path(".data/convergence/heartbeat.json")
_RATE_LIMIT_BACKOFF_SECONDS = 120.0
#: 首次发现结构时，只有首个突破发生在最近这么多根内才补建候选，
#: 避免冷启动/停机重启把很久以前的突破一次性刷满面板。
_MAX_FIRST_SEEN_BREAKOUT_BARS = 3

# 权重阈值：币安 U 本位上限 2400/分钟，留出同 IP 其他进程的余量。
_WEIGHT_WARN = 800
_WEIGHT_HIGH = 1_200
_WEIGHT_CRITICAL = 1_800
_INITIAL_RATE = 3.0
_RATE_STEP = 0.1

FetchFn = Callable[[Instrument, str, int], OhlcvResult]
DetectFn = Callable[[DataFrame, str, int], "Detection | None"]
UniverseFn = Callable[[], Sequence["UniverseEntry"]]
ClockFn = Callable[[], int]


@dataclass(frozen=True, slots=True)
class UniverseEntry:
    """一个可扫描标的：行情身份 + 24h 报价成交额，后者用于候选排序。"""

    instrument: Instrument
    quote_volume: float


@dataclass(frozen=True, slots=True)
class Detection:
    """一帧的检测结果：决策根收盘价 + 结构（可能为空）。"""

    close: float
    evaluation: ConvergenceEvaluation | None


@dataclass(frozen=True, slots=True)
class ScanSpec:
    """扫描调度参数；周期按优先级排列，先处理大周期。"""

    intervals: tuple[str, ...] = DEFAULT_SCAN_INTERVALS
    universe_size: int = 100
    history_bars: int = 500
    batch_size: int = 40
    max_workers: int = 4
    #: 自适应限流的**上限**速率；实际速率从 3/s 起步，按响应头
    #: `X-MBX-USED-WEIGHT-1M` 动态升降。冷启动每对约 6 权重，6/s 上限
    #: ≈ 2160 权重/分钟，仍在币安 U 本位 2400/分钟以内（同 IP 可能有其他进程）。
    #: 实测无节流的 14/s 会立刻触发 418 封禁。
    requests_per_second: float = 6.0
    poll_seconds: float = 15.0
    universe_ttl_seconds: int = 3_600
    convergence: ConvergenceSpec = DEFAULT_CONVERGENCE_SPEC

    def __post_init__(self) -> None:
        if not self.intervals:
            raise ValueError("intervals 不能为空")
        for interval in self.intervals:
            validate_interval(interval)
        if self.universe_size < 1:
            raise ValueError("universe_size 必须 >= 1")
        if self.history_bars < 50:
            raise ValueError("history_bars 必须 >= 50")
        if self.batch_size < 1:
            raise ValueError("batch_size 必须 >= 1")
        if self.max_workers < 1:
            raise ValueError("max_workers 必须 >= 1")
        if self.requests_per_second <= 0.0:
            raise ValueError("requests_per_second 必须为正")
        if self.poll_seconds <= 0.0:
            raise ValueError("poll_seconds 必须为正")


DEFAULT_SCAN_SPEC = ScanSpec()


@dataclass(frozen=True, slots=True)
class TickReport:
    """一轮扫描的结果；`error` 非空表示整轮级失败（如宇宙拉取失败）。"""

    at: int
    universe: int
    due: int
    scanned: int
    created: int
    updated: int
    broken_out: int
    breakouts: int
    expired: int
    invalidated: int
    failed: int
    error: str | None = None
    sample_error: str | None = None
    rate_limited: bool = False
    rate: float = 0.0


@dataclass(frozen=True, slots=True)
class _Fetched:
    result: OhlcvResult | None
    error: str | None


def settled_index(
    times: NDArray[np.int64], interval: str, now: int
) -> int | None:
    """最后一根已收盘 K 线的下标；一根都没收盘时返回 None。"""
    for index in range(len(times) - 1, -1, -1):
        if bar_close(interval, int(times[index])) <= now:
            return index
    return None


def detect_frame(
    frame: DataFrame, interval: str, now: int
) -> Detection | None:
    """默认检测：截到决策根 → ATR + Zigzag → 收敛判定。"""
    if frame.empty or "time" not in frame.columns:
        return None
    times = frame["time"].to_numpy(dtype=np.int64)
    index = settled_index(times, interval, now)
    if index is None:
        return None
    window = frame.iloc[: index + 1].reset_index(drop=True)
    high = window["high"].to_numpy(dtype=np.float64)
    low = window["low"].to_numpy(dtype=np.float64)
    close = window["close"].to_numpy(dtype=np.float64)
    try:
        atr = atr_series(high, low, close)
        zigzag = zigzag_indicator(window)
    except (KeyError, ValueError):
        return None
    evaluation = evaluate_convergence(
        zigzag.pivots,
        close,
        atr,
        times[: index + 1],
        interval=interval,
        settled_index=index,
    )
    return Detection(close=float(close[index]), evaluation=evaluation)


def entries_from_screen(
    selected: Sequence[ScreenedContract],
) -> list[UniverseEntry]:
    """把筛选结果转成可扫描条目，非法 symbol 逐个跳过。

    交易所目录里存在非 ASCII 交易对（如 `牛来USDT`），`Instrument` 会拒绝；
    这里跳过而不是让一个脏 symbol 打断整轮扫描。
    """
    entries: list[UniverseEntry] = []
    for item in selected:
        try:
            instrument = Instrument.usdm(item.contract.symbol)
        except InstrumentError:
            continue
        entries.append(
            UniverseEntry(
                instrument=instrument, quote_volume=item.quote_volume
            )
        )
    return entries


def fetch_screened_usdm(
    size: int,
    *,
    spec: ScreenSpec = PRODUCTION_SCREEN_SPEC,
) -> list[UniverseEntry]:
    """按四层漏斗取 USDT 永续；`size` 是返回条数上限。

    漏斗定义见 `derivatives/liquidity_screen.py`：可交易性 → 流动性下限 →
    容量上限（含成交额前 20）→ 竞争密度（点差带）。通过者再按成交额分档配额
    抽样，避免“按成交额取前 N”把最贵、机构最密集的品种又捡回来。
    """
    client = shared_client()
    try:
        snapshot = fetch_snapshot(client)
        books = fetch_book_tickers(client)
    except UniverseError as exc:
        raise BinanceError(f"宇宙快照失败：{exc}") from exc
    now_ms = int(datetime.fromisoformat(snapshot.fetched_at).timestamp() * 1000)
    result = screen_universe(
        snapshot.contracts,
        snapshot.tickers,
        books,
        spec=replace(spec, max_results=len(snapshot.contracts)),
        now_ms=now_ms,
    )
    return entries_from_screen(select_by_quota(result.passed, limit=size))


class ConvergenceScanner:
    """收敛扫描调度器；一个实例对应一个 store。"""

    def __init__(
        self,
        store: ConvergenceStore,
        *,
        spec: ScanSpec = DEFAULT_SCAN_SPEC,
        fetch: FetchFn | None = None,
        detect: DetectFn | None = None,
        universe: UniverseFn | None = None,
        clock: ClockFn | None = None,
        heartbeat_path: Path | None = None,
    ) -> None:
        self._store = store
        self._spec = spec
        self._fetch: FetchFn = fetch if fetch is not None else _default_fetch
        self._detect: DetectFn = detect if detect is not None else detect_frame
        self._universe: UniverseFn = (
            universe if universe is not None else _universe_loader(spec.universe_size)
        )
        self._clock: ClockFn = clock if clock is not None else _wall_clock
        self._heartbeat_path = heartbeat_path
        self._last_seen: dict[tuple[str, str], int] = {}
        self._symbols: list[UniverseEntry] = []
        self._universe_at = -1
        self._settings = store.get_settings_or_none()
        if self._settings is not None:
            self._spec = replace(
                self._spec,
                universe_size=self._settings.universe_size,
                intervals=self._settings.intervals,
            )
        self._limiter = AdaptiveLimiter(spec.requests_per_second)

    def tick(self, now: int, *, max_pairs: int | None = None) -> TickReport:
        """执行一轮：只处理最后一根已收盘 bar 比上次新的 (symbol, interval)。

        本轮内注册限流观察者，结束后立刻注销，避免污染同进程的其他行情调用。
        """
        set_rate_limit_observer(self._limiter.note)
        try:
            return self._run_tick(now, max_pairs=max_pairs)
        finally:
            set_rate_limit_observer(None)

    def _run_tick(self, now: int, *, max_pairs: int | None) -> TickReport:
        self._reload_settings()
        try:
            symbols = self._symbols_at(now)
        except Exception as exc:  # noqa: BLE001 - 整轮级失败不能杀调度
            return self._finish(
                _report(now, universe=0, error=str(exc))
            )

        due = self._due_pairs(symbols, now)
        batch = due if max_pairs is None else due[:max_pairs]
        counts = {
            "created": 0,
            "updated": 0,
            "broken_out": 0,
            "breakouts": 0,
            "expired": 0,
            "invalidated": 0,
            "failed": 0,
        }
        fetched, rate_limited = self._fetch_batch(batch)
        scanned = 0
        sample_error: str | None = None
        for (entry, interval, closed_open), outcome in zip(
            batch[: len(fetched)], fetched, strict=True
        ):
            self._last_seen[(entry.instrument.symbol, interval)] = closed_open
            if outcome.result is None:
                counts["failed"] += 1
                if sample_error is None:
                    sample_error = outcome.error
                continue
            scanned += 1
            try:
                self._handle(entry, interval, outcome.result, now, counts)
            except Exception as exc:  # noqa: BLE001 - 单对失败不拖垮整轮
                counts["failed"] += 1
                if sample_error is None:
                    sample_error = str(exc)

        return self._finish(
            _report(
                now,
                universe=len(symbols),
                due=len(due),
                scanned=scanned,
                counts=counts,
                error=(
                    "币安限流（418/429）：本轮已中止，降低 --rate 或等待解封"
                    if rate_limited
                    else None
                ),
                sample_error=sample_error,
                rate_limited=rate_limited,
                rate=self._limiter.rate,
            )
        )

    def run_forever(
        self,
        *,
        stop: Callable[[], bool] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        """常驻循环；每轮只处理 `batch_size` 对，剩余留给下一轮。"""
        should_stop = stop if stop is not None else _never_stop
        sleep = sleeper if sleeper is not None else time.sleep
        while not should_stop():
            now = self._clock()
            try:
                report = self.tick(now, max_pairs=self._spec.batch_size)
            except Exception as exc:  # noqa: BLE001 - 下一轮重试
                report = self._finish(_report(now, universe=0, error=str(exc)))
            sleep(self._spec.poll_seconds)
            if report.rate_limited:
                # 封禁期间继续请求只会延长封禁，直接退避两分钟。
                sleep(_RATE_LIMIT_BACKOFF_SECONDS)

    # ------------------------------------------------------------------ 内部

    def _symbols_at(self, now: int) -> list[UniverseEntry]:
        fresh = (
            self._symbols
            and now - self._universe_at < self._spec.universe_ttl_seconds
        )
        if fresh:
            return self._symbols
        symbols = list(self._universe())
        self._symbols = symbols
        self._universe_at = now
        return symbols

    def _due_pairs(
        self, symbols: Sequence[UniverseEntry], now: int
    ) -> list[tuple[UniverseEntry, str, int]]:
        pairs: list[tuple[UniverseEntry, str, int]] = []
        for interval in self._spec.intervals:
            current = bar_open(interval, now)
            closed_open = shift_open(interval, current, -1)
            if closed_open < 0:
                continue
            for entry in symbols:
                key = (entry.instrument.symbol, interval)
                if self._last_seen.get(key, -1) >= closed_open:
                    continue
                pairs.append((entry, interval, closed_open))
        return pairs

    def _fetch_batch(
        self, pairs: Sequence[tuple[UniverseEntry, str, int]]
    ) -> tuple[list[_Fetched], bool]:
        """分批并发拉取；一旦出现 418/429 立即停止提交后续批次。

        返回 `(结果, 是否被限流)`。结果可能短于输入：被限流时剩余对留给下一轮。
        """
        if not pairs:
            return [], False
        results: list[_Fetched] = []
        chunk = max(1, self._spec.max_workers * 2)
        for start in range(0, len(pairs), chunk):
            block = pairs[start : start + chunk]
            limited = False
            with ThreadPoolExecutor(max_workers=self._spec.max_workers) as pool:
                futures: list[Future[OhlcvResult]] = []
                for entry, interval, _ in block:
                    self._limiter.wait()
                    futures.append(
                        pool.submit(
                            self._fetch,
                            entry.instrument,
                            interval,
                            self._spec.history_bars,
                        )
                    )
                for future in futures:
                    try:
                        results.append(
                            _Fetched(result=future.result(), error=None)
                        )
                    except Exception as exc:  # noqa: BLE001 - 单对失败
                        message = str(exc)
                        results.append(_Fetched(result=None, error=message))
                        if _is_rate_limit(message):
                            limited = True
            if limited:
                return results, True
        return results, False

    def _reload_settings(self) -> None:
        """每轮读取服务端设置；变化时更新调度参数并清理缓存。"""
        settings = self._store.get_settings_or_none()
        if settings is None or settings == self._settings:
            return
        previous = self._settings
        self._settings = settings
        self._spec = replace(
            self._spec,
            universe_size=settings.universe_size,
            intervals=settings.intervals,
        )
        if previous is None or previous.universe_size != settings.universe_size:
            # 标的池变化会改变宇宙与槽位集合；清空进度，重新按新池补扫一遍。
            self._symbols = []
            self._universe_at = -1
            self._last_seen.clear()
            return
        if previous.intervals != settings.intervals:
            for key in list(self._last_seen):
                if key[1] not in settings.intervals:
                    del self._last_seen[key]

    def _handle(
        self,
        entry: UniverseEntry,
        interval: str,
        result: OhlcvResult,
        now: int,
        counts: dict[str, int],
    ) -> None:
        detection = self._detect(result.frame, interval, now)
        if detection is None:
            return
        settled = self._settled_index(result.frame, interval, now)
        if settled is None:
            return
        evaluation = detection.evaluation
        market = entry.instrument.market
        symbol = entry.instrument.symbol
        if evaluation is not None:
            if not self._allow_first_seen(
                evaluation, result.frame, interval, market, symbol, settled
            ):
                return
            upsert = self._store.upsert(
                market=market,
                symbol=symbol,
                interval=interval,
                evaluation=evaluation,
                now=now,
                volume=entry.quote_volume,
            )
            if ConvergenceEventKind.CREATED in upsert.events:
                counts["created"] += 1
            else:
                counts["updated"] += 1
            for event in upsert.events:
                if event is ConvergenceEventKind.BROKEN_OUT:
                    counts["broken_out"] += 1
                elif event is ConvergenceEventKind.INVALIDATED:
                    counts["invalidated"] += 1
                elif event is ConvergenceEventKind.EXPIRED:
                    counts["expired"] += 1
            latest = self._store.latest(
                market=market, symbol=symbol, interval=interval
            )
            self._track_breakouts(latest, result.frame, interval, now, settled, counts)
            return

        latest = self._store.latest(
            market=market, symbol=symbol, interval=interval
        )
        if (
            latest is None
            or latest.archived_at is not None
            or latest.state in TERMINAL_STATES
        ):
            return
        if now >= latest.structure.apex_time:
            # 顶点已过：不再用交叉后的边界续判，也不因检测不到而失效。
            self._track_breakouts(latest, result.frame, interval, now, settled, counts)
            return
        outcome = structure_state(
            latest.structure, close=detection.close, now=now
        )
        if outcome is None:
            if latest.state is ConvergenceState.BROKEN_OUT:
                self._track_breakouts(
                    latest, result.frame, interval, now, settled, counts
                )
                return
            self._store.apply_state(
                latest.id,
                ConvergenceState.INVALIDATED,
                direction=None,
                now=now,
            )
            counts["invalidated"] += 1
            return
        events = self._store.apply_state(
            latest.id, outcome.state, direction=outcome.direction, now=now
        )
        if ConvergenceEventKind.BROKEN_OUT in events:
            counts["broken_out"] += 1
        self._track_breakouts(latest, result.frame, interval, now, settled, counts)

    def _allow_first_seen(
        self,
        evaluation: ConvergenceEvaluation,
        frame: DataFrame,
        interval: str,
        market: Market,
        symbol: str,
        settled: int,
    ) -> bool:
        """首次发现即已突破时，只补建最近发生的突破，避免冷启动刷屏。"""
        if evaluation.state is not ConvergenceState.BROKEN_OUT:
            return True
        existing = self._store.latest(
            market=market, symbol=symbol, interval=interval
        )
        if existing is not None:
            if existing.archived_at is None:
                return True
            # 已归档的同一段结构不复活；更晚的新结构仍可重新进入监控。
            return (
                evaluation.structure.first_anchor_time
                > existing.structure.last_anchor_time
            )
        if "time" not in frame.columns or "close" not in frame.columns:
            return False
        events = track_breakouts(
            evaluation.structure,
            frame["close"].to_numpy(dtype=np.float64),
            frame["time"].to_numpy(dtype=np.int64),
            settled_index=settled,
        )
        if not events:
            return False
        settled_time = int(frame["time"].to_numpy(dtype=np.int64)[settled])
        age = bars_between(interval, events[0].time, settled_time) - 1
        return age <= _MAX_FIRST_SEEN_BREAKOUT_BARS

    def _track_breakouts(
        self,
        latest: ConvergenceCandidate | None,
        frame: DataFrame,
        interval: str,
        now: int,
        settled: int,
        counts: dict[str, int],
    ) -> None:
        """把折点突破等级推进到当前帧能算出的最高等级。"""
        if latest is None:
            return
        if latest.archived_at is not None or latest.state not in TRACKED_STATES:
            return
        if "time" not in frame.columns or "close" not in frame.columns:
            return
        events = track_breakouts(
            latest.structure,
            frame["close"].to_numpy(dtype=np.float64),
            frame["time"].to_numpy(dtype=np.int64),
            settled_index=settled,
        )
        if not events:
            return
        highest = events[-1]
        applied = self._store.apply_breakouts(
            latest.id,
            stage=highest.stage,
            direction=highest.direction,
            at=highest.time,
            now=now,
        )
        if ConvergenceEventKind.BREAKOUT in applied:
            counts["breakouts"] += 1

    @staticmethod
    def _settled_index(frame: DataFrame, interval: str, now: int) -> int | None:
        if "time" not in frame.columns:
            return None
        return settled_index(
            frame["time"].to_numpy(dtype=np.int64), interval, now
        )

    def _finish(self, report: TickReport) -> TickReport:
        if self._heartbeat_path is not None:
            self._heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
            self._heartbeat_path.write_text(
                json.dumps(asdict(report), ensure_ascii=False),
                encoding="utf-8",
            )
        return report


def _report(
    now: int,
    *,
    universe: int,
    due: int = 0,
    scanned: int = 0,
    counts: dict[str, int] | None = None,
    error: str | None = None,
    sample_error: str | None = None,
    rate_limited: bool = False,
    rate: float = 0.0,
) -> TickReport:
    values = counts if counts is not None else {}
    return TickReport(
        at=now,
        universe=universe,
        due=due,
        scanned=scanned,
        created=values.get("created", 0),
        updated=values.get("updated", 0),
        broken_out=values.get("broken_out", 0),
        breakouts=values.get("breakouts", 0),
        expired=values.get("expired", 0),
        invalidated=values.get("invalidated", 0),
        failed=values.get("failed", 0),
        error=error,
        sample_error=sample_error,
        rate_limited=rate_limited,
        rate=rate,
    )


def _default_fetch(
    instrument: Instrument, interval: str, limit: int
) -> OhlcvResult:
    from .market.quotes import load_ohlcv

    return load_ohlcv(instrument, interval, limit)


def _universe_loader(size: int) -> UniverseFn:
    def load() -> list[UniverseEntry]:
        return fetch_screened_usdm(size)

    return load


def _is_rate_limit(message: str) -> bool:
    """币安限流：418 是封 IP，429 是超出权重。"""
    return "HTTP 418" in message or "HTTP 429" in message


class AdaptiveLimiter:
    """根据币安返回的已用权重自适应调整放行速率。

    - 权重 > 1800：降到 1 对/秒；
    - > 1200：不超过 2；
    - > 800：不超过 3；
    - 低于 800：每次响应加 0.1，上限 `max_rate`；
    - 收到 `retry-after`（429/418）：整体暂停对应秒数并降到 1。

    冷启动从 3 对/秒开始，避免一上来就把权重打满。
    """

    def __init__(self, max_rate: float) -> None:
        if max_rate <= 0.0:
            raise ValueError("max_rate 必须为正")
        self._max_rate = max_rate
        self._rate = min(_INITIAL_RATE, max_rate)
        self._lock = threading.Lock()
        self._next = 0.0
        self._paused_until = 0.0

    @property
    def rate(self) -> float:
        with self._lock:
            return self._rate

    def paused_for(self) -> float:
        """剩余暂停秒数；未暂停为 0。"""
        with self._lock:
            return max(0.0, self._paused_until - time.monotonic())

    def note(self, snapshot: RateLimitSnapshot) -> None:
        with self._lock:
            retry_after = snapshot.retry_after
            if retry_after is not None and retry_after > 0:
                self._paused_until = max(
                    self._paused_until,
                    time.monotonic() + float(retry_after),
                )
                self._rate = 1.0
                return
            weight = snapshot.used_weight_1m
            if weight is None:
                return
            if weight > _WEIGHT_CRITICAL:
                self._rate = 1.0
            elif weight > _WEIGHT_HIGH:
                self._rate = min(self._rate, 2.0)
            elif weight > _WEIGHT_WARN:
                self._rate = min(self._rate, 3.0)
            else:
                self._rate = min(self._max_rate, self._rate + _RATE_STEP)

    def wait(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                if self._paused_until > now:
                    delay = self._paused_until - now
                else:
                    delay = max(0.0, self._next - now)
                    if delay <= 0.0:
                        self._next = now + 1.0 / self._rate
                        return
            time.sleep(delay)


def _wall_clock() -> int:
    return int(time.time())


def _never_stop() -> bool:
    return False
