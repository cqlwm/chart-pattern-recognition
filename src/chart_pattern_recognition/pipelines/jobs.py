"""常驻任务调度：衍生品 1h 采集 + 前向 paper / 基率前向 4h 更新。

设计约束：

- 由 `start.sh --services` 选择启动（默认 `all` 含 `jobs`）；不需要时显式从服务列表剔除。
- 单进程顺序执行，避免两个任务同时写 `.data`。
- 启动时各跑一次，补上停机缺口；之后按 UTC 对齐：
  - 衍生品：每小时第 5 分钟；
  - 前向：00/04/08/12/16/20 点第 5 分钟，先刷新 4h K 线，再更新
    perp BOS paper 与基率 4h 预注册前向样本；随后补齐 5m 缓存并更新
    基率 5m 预注册前向样本。
- 单任务失败只记录，不杀进程；下一周期重试。
- 运行记录追加到 `.data/jobs/runs.jsonl`，心跳写 `.data/jobs/heartbeat.json`。
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
import types
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..core.instruments import Instrument
from ..derivatives.client import build_client
from ..derivatives.collect import collect_all
from ..derivatives.store import DerivativeStore
from ..market.klines_store import DEFAULT_CACHE_DIR as DEFAULT_KLINE_CACHE_DIR
from ..market.klines_store import KlineKey, KlineStore
from ..market.quotes import load_ohlcv_range
from ..research import base_rate_forward, perp_bos_forward

__all__ = [
    "DEFAULT_JOBS_DIR",
    "FORWARD_HOURS",
    "JobOutcome",
    "jobs_enabled",
    "next_derivatives_due",
    "next_forward_due",
    "refresh_base_rate_5m",
    "run_forever",
    "run_once",
]

DEFAULT_JOBS_DIR = Path(".data/jobs")
DERIVATIVES_MINUTE = 5
FORWARD_MINUTE = 5
FORWARD_HOURS = (0, 4, 8, 12, 16, 20)
DERIVATIVES_PERIOD = "1h"
BASE_RATE_5M_INTERVAL = "5m"
_BASE_RATE_5M_LOOKBACK_SECONDS = 30 * 24 * 3600

JobFn = Callable[[int], str]
Clock = Callable[[], int]
Wait = Callable[[float], bool]


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """一次任务执行结果；`error` 非空表示失败。"""

    job: str
    status: str
    started_at: int
    finished_at: int
    detail: str
    error: str | None


def jobs_enabled(name: str, *, default: bool = True) -> bool:
    """读环境变量开关；`0/false/no/off` 关闭。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("", "0", "false", "no", "off")


def next_derivatives_due(now: datetime) -> datetime:
    """下一个每小时 :05（UTC）。"""
    moment = _as_utc(now)
    candidate = moment.replace(minute=DERIVATIVES_MINUTE, second=0, microsecond=0)
    if candidate <= moment:
        candidate += timedelta(hours=1)
    return candidate


def next_forward_due(now: datetime) -> datetime:
    """下一个 4h 收盘后的 :05（UTC）。"""
    moment = _as_utc(now)
    for hour in FORWARD_HOURS:
        candidate = moment.replace(
            hour=hour, minute=FORWARD_MINUTE, second=0, microsecond=0
        )
        if candidate > moment:
            return candidate
    tomorrow = moment + timedelta(days=1)
    return tomorrow.replace(
        hour=FORWARD_HOURS[0], minute=FORWARD_MINUTE, second=0, microsecond=0
    )


def run_once(
    *,
    now: int,
    jobs_dir: Path = DEFAULT_JOBS_DIR,
    derivatives: bool = True,
    forward: bool = True,
    clock: Clock | None = None,
    derivatives_fn: JobFn | None = None,
    forward_fn: JobFn | None = None,
) -> list[JobOutcome]:
    """按当前时刻执行一轮启用的任务；失败隔离。"""
    tick = clock if clock is not None else _wall_clock
    outcomes: list[JobOutcome] = []
    if derivatives:
        outcomes.append(
            _run_job(
                "derivatives",
                derivatives_fn if derivatives_fn is not None else _collect_derivatives,
                now=now,
                clock=tick,
                jobs_dir=jobs_dir,
            )
        )
    if forward:
        outcomes.append(
            _run_job(
                "forward",
                forward_fn if forward_fn is not None else _update_forward,
                now=now,
                clock=tick,
                jobs_dir=jobs_dir,
            )
        )
    _write_heartbeat(outcomes, now=now, jobs_dir=jobs_dir)
    return outcomes


def run_forever(
    *,
    jobs_dir: Path = DEFAULT_JOBS_DIR,
    derivatives: bool = True,
    forward: bool = True,
    clock: Clock | None = None,
    wait: Wait | None = None,
    stop: threading.Event | None = None,
    max_cycles: int | None = None,
    derivatives_fn: JobFn | None = None,
    forward_fn: JobFn | None = None,
) -> None:
    """常驻循环；启动先跑一轮，之后按 UTC 触发。"""
    tick = clock if clock is not None else _wall_clock
    event = stop if stop is not None else threading.Event()
    sleeper: Wait = wait if wait is not None else event.wait
    derivatives_job = (
        derivatives_fn if derivatives_fn is not None else _collect_derivatives
    )
    forward_job = forward_fn if forward_fn is not None else _update_forward

    startup = tick()
    startup_outcomes: list[JobOutcome] = []
    if derivatives:
        startup_outcomes.append(
            _run_job(
                "derivatives",
                derivatives_job,
                now=startup,
                clock=tick,
                jobs_dir=jobs_dir,
            )
        )
    if forward:
        startup_outcomes.append(
            _run_job(
                "forward",
                forward_job,
                now=startup,
                clock=tick,
                jobs_dir=jobs_dir,
            )
        )
    _write_heartbeat(startup_outcomes, now=startup, jobs_dir=jobs_dir)

    moment = _as_utc_from_epoch(tick())
    next_d = next_derivatives_due(moment) if derivatives else None
    next_f = next_forward_due(moment) if forward else None
    cycles = 0
    while not event.is_set():
        if max_cycles is not None and cycles >= max_cycles:
            return
        targets = [item for item in (next_d, next_f) if item is not None]
        if not targets:
            return
        target = min(targets)
        remaining = float(target.timestamp()) - float(tick())
        if remaining > 0.0:
            sleeper(remaining)
        if event.is_set():
            return
        now = tick()
        moment = _as_utc_from_epoch(now)
        outcomes: list[JobOutcome] = []
        if next_d is not None and now >= int(next_d.timestamp()):
            outcomes.append(
                _run_job(
                    "derivatives",
                    derivatives_job,
                    now=now,
                    clock=tick,
                    jobs_dir=jobs_dir,
                )
            )
            next_d = next_derivatives_due(moment)
        if next_f is not None and now >= int(next_f.timestamp()):
            outcomes.append(
                _run_job(
                    "forward",
                    forward_job,
                    now=now,
                    clock=tick,
                    jobs_dir=jobs_dir,
                )
            )
            next_f = next_forward_due(moment)
        if outcomes:
            _write_heartbeat(outcomes, now=now, jobs_dir=jobs_dir)
        cycles += 1


def main(*, once: bool = False) -> int:
    """`cpr jobs` 入口；返回 0 表示本轮无失败。"""
    jobs_dir = Path(os.environ.get("CPR_JOBS_DIR", str(DEFAULT_JOBS_DIR)))
    derivatives = jobs_enabled("CPR_JOBS_DERIVATIVES")
    forward = jobs_enabled("CPR_JOBS_FORWARD")
    if once:
        outcomes = run_once(
            now=_wall_clock(),
            jobs_dir=jobs_dir,
            derivatives=derivatives,
            forward=forward,
        )
        for outcome in outcomes:
            status = outcome.error if outcome.error is not None else outcome.detail
            print(f"{outcome.job:<12} {outcome.status:<5} {status}")
        return 0 if all(item.error is None for item in outcomes) else 1

    stop = threading.Event()
    _install_stop_handlers(stop)
    print(
        f"jobs: derivatives={'on' if derivatives else 'off'} "
        f"forward={'on' if forward else 'off'} dir={jobs_dir}"
    )
    run_forever(
        jobs_dir=jobs_dir,
        derivatives=derivatives,
        forward=forward,
        stop=stop,
    )
    return 0


def _install_stop_handlers(stop: threading.Event) -> None:
    """SIGTERM/SIGINT 只置位停止事件，让当前任务跑完再退出。"""

    def _handle(signum: int, frame: types.FrameType | None) -> None:
        del signum, frame
        stop.set()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)


def _run_job(
    name: str,
    fn: JobFn,
    *,
    now: int,
    clock: Clock,
    jobs_dir: Path,
) -> JobOutcome:
    started = now
    try:
        detail = fn(now)
        outcome = JobOutcome(
            job=name,
            status="ok",
            started_at=started,
            finished_at=clock(),
            detail=detail,
            error=None,
        )
    except Exception as exc:  # noqa: BLE001 - 单任务失败必须隔离
        outcome = JobOutcome(
            job=name,
            status="error",
            started_at=started,
            finished_at=clock(),
            detail="",
            error=str(exc) or type(exc).__name__,
        )
    _append_run(outcome, jobs_dir)
    print(
        f"jobs: {outcome.job} {outcome.status} "
        f"{outcome.error if outcome.error is not None else outcome.detail}"
    )
    return outcome


def _collect_derivatives(now: int) -> str:
    store = DerivativeStore()
    client = build_client()
    try:
        results = collect_all(
            store=store,
            client=client,
            period=DERIVATIVES_PERIOD,
            now=_as_utc_from_epoch(now),
        )
    finally:
        client.close()
    failed = [item for item in results if item.error is not None]
    if failed:
        first = failed[0]
        raise RuntimeError(
            f"{len(failed)}/{len(results)} 项失败："
            f"{first.metric.value} {first.symbol}: {first.error}"
        )
    rows = sum(item.fetched_rows for item in results)
    return f"{len(results)} 项，{rows} 行"


def _update_forward(now: int) -> str:
    summary = perp_bos_forward.update(now, fetch=True)
    try:
        refreshed_5m = refresh_base_rate_5m(now)
    except Exception as exc:  # 5m 失败仍需完成已就绪的 4h 采样
        updates_4h = base_rate_forward.update_active(
            now=now, intervals=("4h",)
        )
        detail_4h = _format_base_rate_updates(updates_4h)
        raise RuntimeError(
            f"perp_bos 已更新（records={summary.total}）；"
            f"5m K 线刷新失败：{exc}；仅完成 4h 采样："
            f"base_rate={detail_4h}"
        ) from exc
    updates = base_rate_forward.update_active(
        now=now, intervals=("4h", BASE_RATE_5M_INTERVAL)
    )
    failed = [item for item in updates if item.status == "error"]
    if failed:
        reasons = "; ".join(
            f"{item.hypothesis_id}: {item.note}" for item in failed
        )
        raise RuntimeError(
            f"perp_bos 已更新（records={summary.total}）；"
            f"klines_5m={refreshed_5m}；基率前向失败：{reasons}"
        )
    return (
        f"records={summary.total} settled={summary.n} "
        f"pending={summary.pending} open={summary.open}; "
        f"klines_5m={refreshed_5m}; "
        f"base_rate={_format_base_rate_updates(updates)}"
    )


def refresh_base_rate_5m(
    now: int,
    *,
    cache_dir: Path = DEFAULT_KLINE_CACHE_DIR,
    symbols: Sequence[str] | None = None,
) -> str:
    """补齐冻结品种的 5m 已收盘缓存，供基率 5m 前向采样本地只读使用。"""
    wanted = (
        tuple(symbols)
        if symbols is not None
        else tuple(base_rate_forward.FROZEN_SYMBOLS)
    )
    store = KlineStore(cache_dir=cache_dir)
    for symbol in wanted:
        instrument = Instrument.usdm(symbol)
        key = KlineKey.from_instrument(instrument, BASE_RATE_5M_INTERVAL)
        stored = store.read(key)
        if stored.frame.empty:
            start = max(0, now - _BASE_RATE_5M_LOOKBACK_SECONDS)
        else:
            start = int(stored.frame["time"].max())
        load_ohlcv_range(
            instrument,
            BASE_RATE_5M_INTERVAL,
            start,
            now,
            cache_dir=cache_dir,
        )
    return f"{len(wanted)} symbols"


def _format_base_rate_updates(
    updates: Sequence[base_rate_forward.ForwardUpdate],
) -> str:
    if not updates:
        return "none"
    parts: list[str] = []
    for item in updates:
        if item.status == "skipped":
            parts.append(f"{item.hypothesis_id} skipped")
        elif item.status == "error":
            parts.append(f"{item.hypothesis_id} error")
        else:
            parts.append(
                f"{item.hypothesis_id} {item.status} "
                f"n={item.n}/{item.min_forward_n} +{item.added}"
            )
    return ", ".join(parts)


def _append_run(outcome: JobOutcome, jobs_dir: Path) -> None:
    jobs_dir.mkdir(parents=True, exist_ok=True)
    path = jobs_dir / "runs.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(asdict(outcome), ensure_ascii=False, sort_keys=True) + "\n"
        )


def _write_heartbeat(
    outcomes: list[JobOutcome],
    *,
    now: int,
    jobs_dir: Path,
) -> None:
    jobs_dir.mkdir(parents=True, exist_ok=True)
    moment = _as_utc_from_epoch(now)
    payload = {
        "updated_at": now,
        "pid": os.getpid(),
        "last_jobs": [
            {
                "job": item.job,
                "status": item.status,
                "error": item.error,
                "detail": item.detail,
            }
            for item in outcomes
        ],
        "next_derivatives": int(next_derivatives_due(moment).timestamp()),
        "next_forward": int(next_forward_due(moment).timestamp()),
    }
    path = jobs_dir / "heartbeat.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _as_utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        raise ValueError("时间必须带时区")
    return now.astimezone(UTC)


def _as_utc_from_epoch(value: int) -> datetime:
    return datetime.fromtimestamp(value, tz=UTC)


def _wall_clock() -> int:
    return int(time.time())


if __name__ == "__main__":
    raise SystemExit(main(once="--once" in sys.argv))
