"""子命令编排：解析后的参数 → loader → view → render。

命令层不计算指标/形态；只决定窗口、调用视图与渲染，然后写 stdout。
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, cast

import numpy as np
from pandas import DataFrame

from ..core.atr import atr_series
from ..core.instruments import Instrument, Market
from ..core.patterns import DEFAULT_PATTERN_SPEC, detect_patterns
from ..core.zigzag import zigzag_indicator
from .errors import CliError, ExitCode
from .loader import (
    DataRequest,
    DataWindow,
    cache_inventory,
    load_window,
    resolve_instrument,
    validate_interval,
)
from .render import (
    CandleChart,
    format_table,
    market_label,
    pattern_guides,
    render_analysis,
    render_cache,
    render_chart,
    render_patterns,
    require_rows,
)
from .timeparse import (
    TimeRange,
    as_of_index,
    format_iso,
    format_time,
    resolve_episode,
    resolve_range,
)
from .triangle import (
    FillMode,
    TargetMode,
    TriangleRule,
    TriangleSpec,
    TriangleSummary,
    TriangleTrade,
    build_signals,
    dedupe_by_position,
    select_triangles,
    simulate,
    summarize,
    summary_to_dict,
)
from .view import AnalysisView, build_view, to_dict


@dataclass(frozen=True, slots=True)
class CommandContext:
    """全局选项。"""

    now: int
    tz: str
    offline: bool
    market: Market | None
    cache_dir: Path
    json: bool
    width: int
    height: int
    engine: str
    colorless: bool


def make_context(args: Any) -> CommandContext:
    market = None if args.market is None else Market(args.market)
    color_mode = str(args.color)
    colorless = color_mode == "never" or (
        color_mode == "auto" and not sys.stdout.isatty()
    )
    return CommandContext(
        now=int(time.time()),
        tz=str(args.tz),
        offline=bool(args.offline),
        market=market,
        cache_dir=Path(args.cache_dir),
        json=bool(args.json),
        width=int(args.width),
        height=int(args.height),
        engine=str(args.engine),
        colorless=colorless,
    )


def run_trader(args: Any, context: CommandContext) -> int:
    """启动交易运行时（独立进程，交易账本唯一写者）。"""
    del context
    from ..trading.feed import QuotesFeed
    from ..trading.ledger import TradingLedger
    from ..trading.runtime import TradingRuntime

    db_path = cast(Path, args.db)
    poll = cast(float, args.poll)
    ledger = TradingLedger(db_path)
    runtime = TradingRuntime(ledger, feed=QuotesFeed(), poll_seconds=poll)
    print(f"cpr trader: runtime started (db={db_path})", file=sys.stderr)
    try:
        runtime.run_forever()
    except KeyboardInterrupt:
        print("cpr trader: stopped", file=sys.stderr)
    finally:
        ledger.close()
    return int(ExitCode.OK)


def run_jobs(args: Any, context: CommandContext) -> int:
    """服务器常驻任务：衍生品 1h 采集 + 前向 paper 4h 更新。"""
    del context
    from ..pipelines.jobs import main as jobs_main

    return jobs_main(once=bool(args.once))


def run_scan(args: Any, context: CommandContext) -> int:
    """区间收敛扫描：`--once` 跑一轮，否则常驻 tick。"""
    from ..analysis.convergence_settings import ConvergenceSettings
    from ..analysis.convergence_store import ConvergenceStore
    from ..pipelines.convergence_jobs import (
        DEFAULT_HEARTBEAT_PATH,
        ConvergenceScanner,
        ScanSpec,
    )

    db_path = cast(Path, args.db)
    store = ConvergenceStore(db_path)
    try:
        stored = store.get_settings_or_none()
        base = stored if stored is not None else ConvergenceSettings()
        raw_universe = cast(int | None, args.universe)
        raw_intervals = cast(str | None, args.intervals)
        try:
            intervals = (
                base.intervals
                if raw_intervals is None
                else tuple(
                    item.strip()
                    for item in raw_intervals.split(",")
                    if item.strip()
                )
            )
            settings = ConvergenceSettings(
                universe_size=(
                    base.universe_size if raw_universe is None else raw_universe
                ),
                intervals=intervals,
            )
            if stored is None or settings != stored:
                store.save_settings(settings, now=context.now)
            spec = ScanSpec(
                intervals=settings.intervals,
                universe_size=settings.universe_size,
                history_bars=cast(int, args.history),
                batch_size=cast(int, args.batch),
                poll_seconds=cast(float, args.poll),
                requests_per_second=cast(float, args.rate),
            )
        except ValueError as exc:
            raise CliError(str(exc), ExitCode.USAGE) from exc

        scanner = ConvergenceScanner(
            store, spec=spec, heartbeat_path=DEFAULT_HEARTBEAT_PATH
        )
        if bool(args.once):
            report = scanner.tick(context.now)
            if context.json:
                print(
                    json.dumps(
                        {
                            "command": "scan",
                            "ok": True,
                            "data": asdict(report),
                        },
                        ensure_ascii=False,
                    )
                )
            else:
                print(
                    f"scan {format_time(report.at, context.tz)}: "
                    f"universe={report.universe} due={report.due} "
                    f"scanned={report.scanned} created={report.created} "
                    f"updated={report.updated} broken_out={report.broken_out} "
                    f"breakouts={report.breakouts} expired={report.expired} "
                    f"invalidated={report.invalidated} failed={report.failed}"
                )
                if report.error is not None:
                    print(f"error: {report.error}", file=sys.stderr)
        else:
            print(
                f"cpr scan: universe={spec.universe_size} "
                f"intervals={'/'.join(spec.intervals)} db={db_path}",
                file=sys.stderr,
            )
            scanner.run_forever()
    except KeyboardInterrupt:
        print("cpr scan: stopped", file=sys.stderr)
    finally:
        store.close()
    return int(ExitCode.OK)


def run_pull(args: Any, context: CommandContext) -> int:
    """从服务器只读接口增量拉取数据到本地（只增不删）。"""
    del context
    from ..derivatives.contracts import DEFAULT_METRICS, MAJOR_SYMBOLS, Metric
    from ..derivatives.store import DerivativeStore
    from ..pipelines.pull import (
        PullError,
        Watermarks,
        build_client,
        pull_derivatives,
        pull_forward,
        resolve_server,
    )
    from .timeparse import parse_utc

    try:
        base, secret = resolve_server(
            server=cast(str | None, args.server),
            token=cast(str | None, args.token),
        )
        watermarks = Watermarks.load(cast(Path, args.watermark))
        command = cast(str, args.pull_command)
        with build_client(base, secret) as client:
            if command == "derivatives":
                raw_metrics = cast(list[str] | None, args.metric)
                metrics = (
                    [Metric(value) for value in raw_metrics]
                    if raw_metrics
                    else list(DEFAULT_METRICS)
                )
                raw_symbols = cast(list[str] | None, args.symbol)
                symbols = (
                    [item.strip().upper() for item in raw_symbols]
                    if raw_symbols
                    else MAJOR_SYMBOLS
                )
                since_text = cast(str | None, args.since)
                until_text = cast(str | None, args.until)
                rows = pull_derivatives(
                    client,
                    store=DerivativeStore(cast(Path, args.data_dir)),
                    symbols=symbols,
                    metrics=metrics,
                    period=cast(str, args.period),
                    start=parse_utc(since_text) if since_text else None,
                    until=parse_utc(until_text) if until_text else None,
                    watermarks=watermarks,
                    page_limit=cast(int, args.page_limit),
                )
                print(f"pull derivatives: {rows} 行 -> {cast(Path, args.data_dir)}")
            else:
                ledger = cast(Path, args.ledger)
                rows = pull_forward(
                    client,
                    ledger_path=ledger,
                    watermarks=watermarks,
                    page_limit=cast(int, args.page_limit),
                )
                print(f"pull forward: {rows} 条 -> {ledger}")
    except PullError as exc:
        raise CliError(str(exc), ExitCode.ERROR) from exc
    return int(ExitCode.OK)


def run_study_triangle(args: Any, context: CommandContext) -> int:
    """对称三角形跌破统计：多品种、缓存优先、只读。"""
    spec = TriangleSpec(
        rule=TriangleRule(args.rule),
        target=TargetMode(args.target),
        fill=FillMode(args.fill),
        min_rr=float(args.min_rr),
        max_hold_bars=int(args.hold_bars),
    )
    instruments = [
        resolve_instrument(symbol, context.market) for symbol in args.symbols
    ]
    interval = validate_interval(args.interval)
    warnings: list[str] = []
    per_symbol: list[
        tuple[Instrument, TriangleSummary | None, list[TriangleTrade]]
    ] = []
    all_trades: list[TriangleTrade] = []

    for instrument in instruments:
        symbol = instrument.symbol
        label = instrument.display_alias
        try:
            if args.start is not None or args.end is not None:
                window = resolve_range(
                    start=args.start,
                    end=args.end,
                    last=None,
                    now=context.now,
                    interval=interval,
                )
            else:
                window = resolve_range(
                    start=None,
                    end=None,
                    last=int(args.last),
                    now=context.now,
                    interval=interval,
                )
            data = load_window(
                DataRequest(
                    instrument=instrument,
                    interval=interval,
                    window=window,
                    offline=context.offline,
                    cache_dir=context.cache_dir,
                )
            )
            if len(data.frame) < 30:
                raise CliError(
                    f"{label} 行情仅 {len(data.frame)} 根，至少 30 根",
                    ExitCode.WARMUP,
                )
            result = zigzag_indicator(data.frame)
            atr = atr_series(
                result.df["high"],
                result.df["low"],
                result.df["close"],
                period=8,
            )
            pattern_spec = replace(DEFAULT_PATTERN_SPEC, max_patterns=100_000)
            patterns = detect_patterns(
                result.pivots,
                atr,
                result.df["close"].to_numpy(dtype=np.float64),
                settled_index=len(result.df) - 1,
                spec=pattern_spec,
            )
            triangles = select_triangles(patterns)
            signals = build_signals(symbol, data.frame, triangles, atr, spec)
            trades = dedupe_by_position(
                [simulate(signal, data.frame, spec) for signal in signals]
            )
            summary = summarize(trades, spec) if trades else None
            per_symbol.append((instrument, summary, trades))
            all_trades.extend(trades)
        except CliError as exc:
            warnings.append(f"{label}: {exc.message}")

    overall = summarize(all_trades, spec) if all_trades else None
    if context.json:
        _print_json(
            "study.triangle",
            {
                "spec": {
                    "rule": spec.rule.value,
                    "target": spec.target.value,
                    "fill": spec.fill.value,
                    "min_rr": spec.min_rr,
                    "min_risk_atr": spec.min_risk_atr,
                    "max_hold_bars": spec.max_hold_bars,
                    "fee": spec.fee,
                    "slippage": spec.slippage,
                },
                "symbols": [
                    {
                        "market": instrument.market.value,
                        "symbol": instrument.symbol,
                        "alias": instrument.display_alias,
                        "n": 0 if summary is None else summary.n,
                        "summary": None if summary is None else summary_to_dict(summary),
                    }
                    for instrument, summary, _ in per_symbol
                ],
                "overall": None if overall is None else summary_to_dict(overall),
            },
            warnings=warnings,
        )
        return int(ExitCode.OK)

    print(
        f"study triangle · rule={spec.rule.value} · target={spec.target.value} · "
        f"fill={spec.fill.value} · min_rr={spec.min_rr:g} · "
        f"cost={spec.round_trip_cost:.2%}"
    )
    print(
        _triangle_table(
            [
                (instrument.display_alias, summary)
                for instrument, summary, _ in per_symbol
            ]
        )
    )
    if overall is not None:
        print()
        print("overall")
        print(_triangle_table([("ALL", overall)]))
    else:
        print("（无样本）")
    _print_warnings(warnings)
    return int(ExitCode.OK)


def _triangle_table(rows: list[tuple[str, TriangleSummary | None]]) -> str:
    body: list[list[str]] = []
    for symbol, summary in rows:
        if summary is None:
            body.append([symbol, "0", "-", "-", "-", "-", "-", "-", "-", "-"])
            continue
        body.append(
            [
                symbol,
                str(summary.n),
                f"{summary.win_rate:.1%}",
                f"{summary.target_rate:.1%}",
                "-" if not np.isfinite(summary.payoff) else f"{summary.payoff:.2f}",
                (
                    "-"
                    if not np.isfinite(summary.profit_factor)
                    else f"{summary.profit_factor:.2f}"
                ),
                f"{summary.mean_r:+.2f}",
                (
                    "-"
                    if not np.isfinite(summary.ci_low) or not np.isfinite(summary.ci_high)
                    else f"[{summary.ci_low:+.2f},{summary.ci_high:+.2f}]"
                ),
                f"{summary.risk_pct:.2%}",
                f"{summary.cost_r:.2f}",
            ]
        )
    return format_table(
        ["symbol", "n", "win", "target", "payoff", "PF", "meanR", "CI95", "risk%", "costR"],
        body,
        aligns=["left", "right", "right", "right", "right", "right", "right", "right", "right", "right"],
    )


def run_data_status(args: Any, context: CommandContext) -> int:
    instrument = (
        None if args.symbol is None else resolve_instrument(args.symbol, context.market)
    )
    entries = cache_inventory(
        cache_dir=context.cache_dir,
        instrument=instrument,
        interval=args.interval,
    )
    if context.json:
        _print_json(
            "data.status",
            {
                "cache_dir": str(context.cache_dir),
                "entries": [
                    {
                        "market": entry.market.value,
                        "symbol": entry.symbol,
                        "interval": entry.interval,
                        "bars": entry.bars,
                        "first_time": entry.first_time,
                        "first_time_utc": (
                            format_iso(entry.first_time)
                            if entry.first_time is not None
                            else None
                        ),
                        "last_time": entry.last_time,
                        "last_time_utc": (
                            format_iso(entry.last_time)
                            if entry.last_time is not None
                            else None
                        ),
                        "gaps": entry.gaps,
                        "missing_bars": entry.missing_bars,
                        "file_bytes": entry.file_bytes,
                        "earliest_verified": entry.earliest_verified,
                    }
                    for entry in entries
                ],
            },
        )
        return int(ExitCode.OK)
    print(f"缓存目录 {context.cache_dir}")
    print(render_cache(entries, tz=context.tz))
    return int(ExitCode.OK)


def run_data_fetch(args: Any, context: CommandContext) -> int:
    instrument = _instrument(args, context)
    interval = validate_interval(args.interval)
    window = _resolve_range(args, context, interval)
    result = load_window(
        DataRequest(
            instrument=instrument,
            interval=interval,
            window=window,
            offline=False,
            cache_dir=context.cache_dir,
        )
    )
    _print_data_window(result, context, command="data.fetch")
    return int(ExitCode.OK)


def run_data_show(args: Any, context: CommandContext) -> int:
    instrument = _instrument(args, context)
    interval = validate_interval(args.interval)
    window = _resolve_range(args, context, interval)
    result = load_window(
        DataRequest(
            instrument=instrument,
            interval=interval,
            window=window,
            offline=context.offline,
            cache_dir=context.cache_dir,
        )
    )
    frame = result.frame
    limit = int(args.limit)
    if limit > 0:
        frame = frame.tail(limit).reset_index(drop=True)
    if context.json:
        _print_json(
            "data.show",
            {
                "symbol": result.symbol,
                "interval": result.interval,
                "market": result.market.value,
                "source": result.source,
                "rows": _bar_dicts(frame),
            },
        )
        return int(ExitCode.OK)
    print(
        f"{result.symbol} {result.interval} · {market_label(result.market)} · "
        f"{len(frame)} bars"
    )
    print(_bars_table(frame, context.tz))
    return int(ExitCode.OK)


def run_analyze(args: Any, context: CommandContext) -> int:
    interval = validate_interval(args.interval)
    window, view, display = _build_analysis(args, context, interval)
    del window
    require_rows(display, minimum=20)
    if context.json:
        _print_json("analyze", _analysis_payload(view))
        return int(ExitCode.OK)
    warnings: list[str] = []
    print(
        render_analysis(
            view,
            chart=CandleChart(width=context.width, height=context.height, tz=context.tz),
            max_patterns=int(args.pattern_limit),
            show_chart=not bool(args.no_chart),
            engine=context.engine,
            colorless=context.colorless,
            warnings=warnings,
        )
    )
    _print_warnings(warnings)
    return int(ExitCode.OK)


def run_chart(args: Any, context: CommandContext) -> int:
    interval = validate_interval(args.interval)
    window, view, display = _build_analysis(args, context, interval)
    chart = CandleChart(
        width=context.width,
        height=context.height,
        volume=not bool(args.no_volume),
        tz=context.tz,
    )
    levels = [(level.price, level.kind.value[:4]) for level in view.snapshot.levels[:5]]
    if context.json:
        _print_json(
            "chart",
            {
                "symbol": window.symbol,
                "interval": interval,
                "market": window.market.value,
                "bars": len(display),
                "as_of_index": view.as_of_index,
                "as_of_time": view.snapshot.as_of_time,
                "as_of_time_utc": (
                    format_iso(int(view.snapshot.as_of_time))
                    if view.snapshot.as_of_time is not None
                    else None
                ),
                "levels": [
                    {"price": price, "label": label} for price, label in levels
                ],
            },
        )
        return int(ExitCode.OK)
    print(
        f"{window.symbol} {interval} · {format_time(int(display['time'].iloc[0]), context.tz)} → "
        f"{format_time(int(display['time'].iloc[-1]), context.tz)} {context.tz} · "
        f"{len(display)} bars"
    )
    text, warning = render_chart(
        display,
        engine=context.engine,
        symbol=window.symbol,
        interval=window.interval,
        pivots=view.inputs.pivots,
        levels=levels,
        guides=pattern_guides(view),
        as_of_index=view.as_of_index,
        chart=chart,
        colorless=context.colorless,
    )
    print(text)
    _print_warnings([warning] if warning is not None else [])
    return int(ExitCode.OK)


def run_patterns(args: Any, context: CommandContext) -> int:
    interval = validate_interval(args.interval)
    window, view, _ = _build_analysis(args, context, interval)
    patterns = list(view.patterns)
    kind = args.kind
    status = args.status
    if kind is not None:
        patterns = [pattern for pattern in patterns if pattern.kind.value == kind]
    if status is not None:
        patterns = [pattern for pattern in patterns if pattern.status.value == status]
    patterns.sort(key=lambda pattern: pattern.start_index)
    limit = int(args.limit)
    if limit > 0:
        patterns = patterns[-limit:]
    if context.json:
        _print_json(
            "patterns",
            {
                "symbol": window.symbol,
                "interval": window.interval,
                "market": window.market.value,
                "count": len(patterns),
                "patterns": [
                    item
                    for item in to_dict(view)["patterns"]
                    if item["id"] in {pattern.id for pattern in patterns}
                ],
            },
        )
        return int(ExitCode.OK)
    print(f"{window.symbol} {window.interval} · 形态 {len(patterns)}")
    print(render_patterns(view, patterns, tz=context.tz))
    return int(ExitCode.OK)


def run_episode(args: Any, context: CommandContext) -> int:
    instrument = _instrument(args, context)
    interval = validate_interval(args.interval)
    episode = resolve_episode(
        at=args.at,
        before=int(args.before),
        after=int(args.after),
        interval=interval,
    )
    window = load_window(
        DataRequest(
            instrument=instrument,
            interval=interval,
            window=TimeRange(episode.start, episode.end, episode.interval),
            offline=context.offline,
            cache_dir=context.cache_dir,
        )
    )
    as_index = as_of_index(
        list(window.frame["time"].to_numpy(dtype="int64")),
        episode.as_of,
    )
    analysis_frame = window.frame.iloc[: as_index + 1].reset_index(drop=True)
    analysis_window = DataWindow(
        symbol=window.symbol,
        interval=window.interval,
        market=window.market,
        frame=analysis_frame,
        requested_start=window.requested_start,
        requested_end=episode.as_of,
        source=window.source,
    )
    view = build_view(analysis_window, as_of_index=len(analysis_frame) - 1)
    require_rows(window.frame, minimum=20)
    if context.json:
        payload = _analysis_payload(view)
        payload["episode"] = {
            "at": episode.as_of,
            "at_utc": format_iso(episode.as_of),
            "before_bars": episode.before,
            "after_bars": episode.after,
            "context_bars": len(window.frame),
            "context_end_time": int(window.frame["time"].iloc[-1]),
            "context_end_time_utc": format_iso(int(window.frame["time"].iloc[-1])),
        }
        _print_json("episode", payload)
        return int(ExitCode.OK)

    print(
        render_analysis(
            view,
            chart=CandleChart(width=context.width, height=context.height, tz=context.tz),
            max_patterns=int(args.pattern_limit),
            show_chart=False,
        )
    )
    print()
    print(f"回放窗口（▲ = as_of {format_time(episode.as_of, context.tz)}）")
    levels = [(level.price, level.kind.value[:4]) for level in view.snapshot.levels[:5]]
    text, warning = render_chart(
        window.frame,
        engine=context.engine,
        symbol=window.symbol,
        interval=window.interval,
        pivots=view.inputs.pivots,
        levels=levels,
        guides=pattern_guides(view),
        as_of_index=as_index,
        chart=CandleChart(
            width=context.width,
            height=context.height,
            volume=not bool(args.no_volume),
            tz=context.tz,
        ),
        colorless=context.colorless,
    )
    print(text)
    _print_warnings([warning] if warning is not None else [])
    return int(ExitCode.OK)


def _build_analysis(
    args: Any,
    context: CommandContext,
    interval: str,
) -> tuple[DataWindow, AnalysisView, DataFrame]:
    """按 `--at` 或普通区间加载，并返回展示用完整窗口。

    `--at` 的语义是“该根 K 线收盘时可知”；加载窗口到该根为止，分析只用这些数据。
    """
    if args.at is not None:
        requested = _resolve_range(args, context, interval, end_override=args.at)
    else:
        requested = _resolve_range(args, context, interval)
    window = load_window(
        DataRequest(
            instrument=_instrument(args, context),
            interval=interval,
            window=requested,
            offline=context.offline,
            cache_dir=context.cache_dir,
        )
    )
    as_index = len(window.frame) - 1
    view = build_view(window, as_of_index=as_index)
    return window, view, window.frame


def _instrument(args: Any, context: CommandContext) -> Instrument:
    """命令层统一的 symbol + `--market` 解析入口。"""
    return resolve_instrument(str(args.symbol), context.market)


def _resolve_range(
    args: Any,
    context: CommandContext,
    interval: str,
    *,
    end_override: str | None = None,
) -> TimeRange:
    start = args.start
    end = end_override if end_override is not None else args.end
    # `data` 子命令没有 --at；getattr 兼容 analyze/chart/patterns 专有参数
    at = getattr(args, "at", None)
    last = None if at is not None or end_override is not None else args.last
    return resolve_range(
        start=start,
        end=end,
        last=last,
        now=context.now,
        interval=interval,
    )


def _bars_table(frame: DataFrame, tz: str) -> str:
    rows: list[list[str]] = []
    for _, bar in frame.iterrows():
        rows.append(
            [
                format_time(int(cast(int, bar["time"])), tz),
                f"{float(bar['open']):.4f}",
                f"{float(bar['high']):.4f}",
                f"{float(bar['low']):.4f}",
                f"{float(bar['close']):.4f}",
                f"{float(bar['volume']):.2f}",
            ]
        )
    return format_table(
        ["time", "open", "high", "low", "close", "volume"],
        rows if rows else [["无数据", "", "", "", "", ""]],
        aligns=["left", "right", "right", "right", "right", "right"],
    )


def _bar_dicts(frame: DataFrame) -> list[dict[str, float | int]]:
    rows: list[dict[str, float | int]] = []
    for _, bar in frame.iterrows():
        rows.append(
            {
                "time": int(cast(int, bar["time"])),
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
                "volume": float(bar["volume"]),
            }
        )
    return rows


def _analysis_payload(view: AnalysisView) -> dict[str, Any]:
    payload = to_dict(view)
    payload["chart_spec"] = {
        "as_of_index": view.as_of_index,
        "as_of_time": view.snapshot.as_of_time,
    }
    return payload


def _print_data_window(result: DataWindow, context: CommandContext, *, command: str) -> None:
    if context.json:
        _print_json(
            command,
            {
                "symbol": result.symbol,
                "interval": result.interval,
                "market": result.market.value,
                "source": result.source,
                "bars": len(result.frame),
                "first_time": int(result.frame["time"].iloc[0]),
                "first_time_utc": format_iso(int(result.frame["time"].iloc[0])),
                "last_time": int(result.frame["time"].iloc[-1]),
                "last_time_utc": format_iso(int(result.frame["time"].iloc[-1])),
                "requested_start": result.requested_start,
                "requested_end": result.requested_end,
            },
        )
        return
    print(
        f"{result.symbol} {result.interval} · {market_label(result.market)} · "
        f"{result.source} · {len(result.frame)} bars"
    )
    print(
        f"{format_time(int(result.frame['time'].iloc[0]), context.tz)} → "
        f"{format_time(int(result.frame['time'].iloc[-1]), context.tz)} {context.tz}"
    )
    print(f"requested [{result.requested_start}, {result.requested_end}]")


def _print_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)


def _print_json(command: str, data: dict[str, Any], warnings: list[str] | None = None) -> None:
    payload = {
        "command": command,
        "ok": True,
        "data": data,
        "warnings": warnings or [],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
