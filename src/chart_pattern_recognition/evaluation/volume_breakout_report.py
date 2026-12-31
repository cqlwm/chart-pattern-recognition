"""放量突破 zigzag 摆动点的同向离开率报告（诊断层，不写 evidence）。

口径见 `analysis/volume_breakout.py`：

- 事件 = 收盘价首次越过已确认 zigzag 摆动点；放量 = 突破根量 / 前 lookback 根均量。
- 同向离开率 = 突破后第 k 个同向折点价格相对突破根收盘价的方向化比例 > 0 的比例。
- 确认时离开率 = 该折点在 `confirm_index` 收盘时，价格相对突破根收盘价的方向化比例 > 0 的比例。
- 对照 = 同一批事件中未放量的突破，唯一差别是量能。
- 右截尾样本按 horizon 剔除，不计入分母。
- 输出 `.data/trade-review/VOLUME_BREAKOUT_{market}_{interval}.md/.json`，仅诊断。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.volume_breakout import (
    DEFAULT_VOLUME_BREAKOUT_SPEC,
    VolumeBreakoutEvent,
    VolumeBreakoutSpec,
    scan_volume_breakouts,
)
from ..core.instruments import Market
from ..core.zigzag import zigzag_indicator
from ..research.stats import wilson_interval
from .corpus import market_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_DEFAULT_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_REQUIRED_COLUMNS = ("high", "low", "close", "volume", "time")
_PCT_THRESHOLDS = (0.005, 0.01, 0.02, 0.03)


class Group(StrEnum):
    """样本分组：放量 / 缩量对照 / 全部。"""

    ALL = "all"
    SURGE = "surge"
    QUIET = "quiet"


@dataclass(frozen=True, slots=True)
class SymbolScan:
    """一个品种的扫描结果与数据覆盖。"""

    symbol: str
    rows: int
    start_time: int
    end_time: int
    events: tuple[VolumeBreakoutEvent, ...]
    skipped_no_volume: int
    skipped_stale: int


@dataclass(frozen=True, slots=True)
class LegSample:
    """一个事件 × 一条同向折线的已观测离开幅度（极值与确认时）。"""

    symbol: str
    event_index: int
    direction: int
    horizon: int
    excursion_pct: float
    confirm_excursion_pct: float


@dataclass(frozen=True, slots=True)
class _Stats:
    """一组离开幅度的描述性统计。"""

    n: int
    positive: int
    rate: float | None
    ci: tuple[float, float] | None
    ge_0_5: int
    ge_1: int
    ge_2: int
    ge_3: int
    median: float | None
    mean: float | None
    p25: float | None
    p75: float | None


@dataclass(frozen=True, slots=True)
class LegSummary:
    """一个方向 × horizon 的离开幅度分布（极值口径 + 确认时口径）。"""

    direction: int
    horizon: int
    n: int
    positive: int
    positive_rate: float | None
    positive_ci: tuple[float, float] | None
    ge_0_5: int
    ge_1: int
    ge_2: int
    ge_3: int
    median_pct: float | None
    mean_pct: float | None
    p25_pct: float | None
    p75_pct: float | None
    confirm_positive: int
    confirm_rate: float | None
    confirm_ci: tuple[float, float] | None
    confirm_ge_0_5: int
    confirm_ge_1: int
    confirm_ge_2: int
    confirm_ge_3: int
    confirm_median_pct: float | None
    confirm_mean_pct: float | None
    confirm_p25_pct: float | None
    confirm_p75_pct: float | None


@dataclass(frozen=True, slots=True)
class SymbolLift:
    """一个品种的放量 vs 缩量对照（极值口径 + 确认时口径）。"""

    symbol: str
    direction: int
    horizon: int
    surge_n: int
    surge_rate: float | None
    surge_confirm_rate: float | None
    quiet_n: int
    quiet_rate: float | None
    quiet_confirm_rate: float | None
    lift: float | None
    confirm_lift: float | None


@dataclass(frozen=True, slots=True)
class BreakoutReport:
    """放量组、缩量对照组与分品种 lift。"""

    surge: tuple[LegSummary, ...]
    quiet: tuple[LegSummary, ...]
    lifts: tuple[SymbolLift, ...]


def spec_hash(spec: VolumeBreakoutSpec, interval: str) -> str:
    """冻结规则指纹；任何口径改动都会改变指纹。"""
    payload = {
        "version": spec.version,
        "lookback": spec.lookback,
        "volume_multiple": spec.volume_multiple,
        "horizons": list(spec.horizons),
        "interval": interval,
        "event": "close_break_confirmed_zigzag_pivot",
        "level": "latest_unconsumed_per_side",
        "stale": "drop_if_crossed_at_confirm",
        "forward": "kth_same_direction_pivot_excursion",
        "confirm": "kth_pivot_confirm_index_close",
        "control": "non_surge_breakout",
        "censor": "unconfirmed_or_after_asof",
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return digest[:16]


def scan_symbol(
    symbol: str,
    bars: pd.DataFrame,
    *,
    spec: VolumeBreakoutSpec = DEFAULT_VOLUME_BREAKOUT_SPEC,
    as_of_index: int | None = None,
) -> SymbolScan:
    """扫描一个品种的放量突破事件。"""
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        return SymbolScan(symbol, 0, 0, 0, (), 0, 0)

    result = zigzag_indicator(bars)
    scan = scan_volume_breakouts(
        result.pivots,
        bars["close"].to_numpy(dtype=np.float64),
        bars["volume"].to_numpy(dtype=np.float64),
        spec=spec,
        as_of_index=as_of_index,
    )
    times = bars["time"].to_numpy(dtype=np.int64)
    return SymbolScan(
        symbol=symbol,
        rows=len(bars),
        start_time=int(times[0]),
        end_time=int(times[-1]),
        events=scan.events,
        skipped_no_volume=scan.skipped_no_volume,
        skipped_stale=scan.skipped_stale,
    )


def collect_leg_samples(
    scans: Sequence[SymbolScan],
    *,
    group: Group,
) -> tuple[LegSample, ...]:
    """收集某个分组的已观测同向折线样本；右截尾不计入。"""
    samples: list[LegSample] = []
    for scan in scans:
        for event in scan.events:
            if group is Group.SURGE and not event.is_volume_surge:
                continue
            if group is Group.QUIET and event.is_volume_surge:
                continue
            for leg in event.legs:
                if not leg.observed or leg.excursion_pct is None:
                    continue
                if leg.confirm_excursion_pct is None:
                    continue
                samples.append(
                    LegSample(
                        symbol=scan.symbol,
                        event_index=event.index,
                        direction=event.direction,
                        horizon=leg.horizon,
                        excursion_pct=float(leg.excursion_pct),
                        confirm_excursion_pct=float(leg.confirm_excursion_pct),
                    )
                )
    return tuple(samples)


def summarize(
    samples: Sequence[LegSample],
    *,
    horizons: Sequence[int],
) -> tuple[LegSummary, ...]:
    """按方向 × horizon 汇总离开幅度分布。"""
    rows: list[LegSummary] = []
    for direction in (1, -1):
        for horizon in horizons:
            group = [
                sample
                for sample in samples
                if sample.direction == direction and sample.horizon == horizon
            ]
            rows.append(
                _summarize(
                    direction,
                    horizon,
                    [sample.excursion_pct for sample in group],
                    [sample.confirm_excursion_pct for sample in group],
                )
            )
    return tuple(rows)


def symbol_lifts(
    scans: Sequence[SymbolScan],
    *,
    horizons: Sequence[int],
    min_symbol_n: int,
) -> tuple[SymbolLift, ...]:
    """按品种比较放量组与缩量组的同向离开率。"""
    if min_symbol_n < 1:
        raise ValueError("min_symbol_n 必须为正")
    rows: list[SymbolLift] = []
    for scan in scans:
        for direction in (1, -1):
            for horizon in horizons:
                surge = _pairs(scan, direction, horizon, group=Group.SURGE)
                quiet = _pairs(scan, direction, horizon, group=Group.QUIET)
                if len(surge) < min_symbol_n or len(quiet) < min_symbol_n:
                    continue
                surge_rate = _positive_rate([pair[0] for pair in surge])
                quiet_rate = _positive_rate([pair[0] for pair in quiet])
                surge_confirm = _positive_rate([pair[1] for pair in surge])
                quiet_confirm = _positive_rate([pair[1] for pair in quiet])
                rows.append(
                    SymbolLift(
                        symbol=scan.symbol,
                        direction=direction,
                        horizon=horizon,
                        surge_n=len(surge),
                        surge_rate=surge_rate,
                        surge_confirm_rate=surge_confirm,
                        quiet_n=len(quiet),
                        quiet_rate=quiet_rate,
                        quiet_confirm_rate=quiet_confirm,
                        lift=(
                            None
                            if surge_rate is None or quiet_rate is None
                            else surge_rate - quiet_rate
                        ),
                        confirm_lift=(
                            None
                            if surge_confirm is None or quiet_confirm is None
                            else surge_confirm - quiet_confirm
                        ),
                    )
                )
    return tuple(rows)


def render_markdown(
    report: BreakoutReport,
    *,
    market: str,
    interval: str,
    generated_at: str,
    fingerprint: str,
    spec: VolumeBreakoutSpec,
    scans: Sequence[SymbolScan] = (),
) -> str:
    """渲染可直接放进 `.data/trade-review/` 的诊断报告。"""
    market_label = "USDT 永续" if market == "usdm" else "现货"
    lines = [
        f"# 放量突破 zigzag 摆动点（{market_label} {interval}）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 规则指纹：`{fingerprint}`",
        f"- 放量定义：突破根成交量 / 前 {spec.lookback} 根均量 ≥ {spec.volume_multiple:g}×",
        f"- 同向折线：第 {', '.join(str(item) for item in spec.horizons)} 根",
        f"- 突破事件：{sum(len(scan.events) for scan in scans)}",
        "",
        "## 口径",
        "",
        "- 摆动点：AlphaTrend zigzag 的已确认折点，确认时点为 `confirm_index`。",
        "- 突破：收盘价首次严格越过某个未消费折点；向上取被穿越的最高 level，向下取最低。",
        "- 折点确认当根收盘已在另一侧的 level 视为陈旧，直接丢弃。",
        "- 起点：突破根收盘价；同向离开幅度按方向取正（向上 `(高点-起点)/起点`，向下镜像）。",
        "- 同向折线：突破根之后第 k 个同向已确认折点；不足 k 个记右截尾，不计入分母。",
        "- 极值口径：折点价格（`high` / `low`）相对起点的离开幅度，事后极值。",
        "- 确认时口径：折点 `confirm_index` 收盘价相对起点的离开幅度，即折线被确认时可实现的位置。",
        "- 对照：同一批突破事件中未放量的样本，唯一差别是量能。",
        "- 相邻事件共享折点，样本不独立；置信区间仅描述性，不作显著性结论。",
        "",
        "## 放量突破（极值离开幅度）",
        "",
        _header(),
        _separator(),
    ]
    lines.extend(_summary_rows(report.surge, confirm=False))
    lines.extend(
        [
            "",
            "## 放量突破（确认时离开幅度）",
            "",
            _header(),
            _separator(),
        ]
    )
    lines.extend(_summary_rows(report.surge, confirm=True))
    lines.extend(
        [
            "",
            "## 缩量对照（极值离开幅度）",
            "",
            _header(),
            _separator(),
        ]
    )
    lines.extend(_summary_rows(report.quiet, confirm=False))
    lines.extend(
        [
            "",
            "## 缩量对照（确认时离开幅度）",
            "",
            _header(),
            _separator(),
        ]
    )
    lines.extend(_summary_rows(report.quiet, confirm=True))

    main_horizon = 2 if 2 in spec.horizons else spec.horizons[0]
    lines.extend(
        [
            "",
            f"## 放量 − 缩量 lift（N={main_horizon}）",
            "",
            (
                "| 方向 | 放量 n | 极值率 | 确认率 | 缩量极值率 | 缩量确认率 | "
                "极值 lift | 确认 lift | 正 lift 品种（极值/确认） |"
            ),
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for direction in (1, -1):
        surge_rows = [
            row
            for row in report.surge
            if row.direction == direction and row.horizon == main_horizon
        ]
        quiet_rows = [
            row
            for row in report.quiet
            if row.direction == direction and row.horizon == main_horizon
        ]
        surge_row = surge_rows[0] if surge_rows else None
        quiet_row = quiet_rows[0] if quiet_rows else None
        lift = _rate_lift(surge_row, quiet_row, confirm=False)
        confirm_lift = _rate_lift(surge_row, quiet_row, confirm=True)
        symbols = [
            row
            for row in report.lifts
            if row.direction == direction and row.horizon == main_horizon
        ]
        positive = sum(
            1 for row in symbols if row.lift is not None and row.lift > 0.0
        )
        positive_confirm = sum(
            1
            for row in symbols
            if row.confirm_lift is not None and row.confirm_lift > 0.0
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    _direction(direction),
                    str(0 if surge_row is None else surge_row.n),
                    _pct(None if surge_row is None else surge_row.positive_rate),
                    _pct(None if surge_row is None else surge_row.confirm_rate),
                    _pct(None if quiet_row is None else quiet_row.positive_rate),
                    _pct(None if quiet_row is None else quiet_row.confirm_rate),
                    _signed(lift),
                    _signed(confirm_lift),
                    f"{positive}/{len(symbols)} · {positive_confirm}/{len(symbols)}",
                ]
            )
            + " |"
        )

    main_symbols = [
        row for row in report.lifts if row.horizon == main_horizon
    ]
    if main_symbols:
        lines.extend(
            [
                "",
                f"## 分品种（N={main_horizon}）",
                "",
                (
                    "| 品种 | 方向 | 放量 n | 放量极值率 | 放量确认率 | "
                    "缩量极值率 | 缩量确认率 | 确认 lift |"
                ),
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for row in main_symbols:
            lines.append(
                "| "
                + " | ".join(
                    [
                        row.symbol,
                        _direction(row.direction),
                        str(row.surge_n),
                        _pct(row.surge_rate),
                        _pct(row.surge_confirm_rate),
                        _pct(row.quiet_rate),
                        _pct(row.quiet_confirm_rate),
                        _signed(row.confirm_lift),
                    ]
                )
                + " |"
            )

    if scans:
        lines.extend(
            [
                "",
                "## 数据覆盖",
                "",
                "| 品种 | 根数 | 起 | 止 | 突破事件 | 无量跳过 | 陈旧 level |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for scan in scans:
            lines.append(
                "| "
                + " | ".join(
                    [
                        scan.symbol,
                        str(scan.rows),
                        _format_time(scan.start_time),
                        _format_time(scan.end_time),
                        str(len(scan.events)),
                        str(scan.skipped_no_volume),
                        str(scan.skipped_stale),
                    ]
                )
                + " |"
            )

    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- **极值离开率**：第 k 个同向折点价格（`high` / `low`）相对突破根收盘价为正的比例。",
            "- **确认时离开率**：第 k 个同向折点在 `confirm_index` 收盘时，价格相对突破根收盘价为正的比例。",
            "- **≥0.5% / ≥1% / ≥2% / ≥3%**：对应口径的离开幅度达到阈值的比例。",
            "- **lift** = 放量组同向离开率 − 缩量组同向离开率；>0 表示放量有增量信息。",
            "- 分品种 lift 需要放量与缩量样本都达到门槛；不足的品种不出现在表中。",
            "- `n < 30` 的格子只作描述；本报告仅诊断，不写 evidence、不构成策略证据。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="放量突破 zigzag 摆动点诊断")
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--interval", default="1h")
    parser.add_argument("--market", default="usdm", choices=("spot", "usdm"))
    parser.add_argument(
        "--symbols",
        default=",".join(_DEFAULT_SYMBOLS),
        help="逗号分隔的品种",
    )
    parser.add_argument("--lookback", type=int, default=20)
    parser.add_argument("--volume-multiple", type=float, default=1.5)
    parser.add_argument(
        "--horizons",
        default="1,2,3",
        help="逗号分隔的后续同向折线数（必须从 1 连续）",
    )
    parser.add_argument("--min-symbol-n", type=int, default=10)
    args = parser.parse_args(argv)

    market = Market(args.market)
    horizons = tuple(
        int(item.strip()) for item in str(args.horizons).split(",") if item.strip()
    )
    spec = VolumeBreakoutSpec(
        lookback=args.lookback,
        volume_multiple=float(args.volume_multiple),
        horizons=horizons,
    )
    symbols = [
        item.strip() for item in str(args.symbols).split(",") if item.strip()
    ]

    scans: list[SymbolScan] = []
    for symbol in symbols:
        path = market_path(symbol, args.interval, market, data_dir=args.data_dir)
        if not path.exists():
            print(f"缺少行情缓存：{path}")
            continue
        bars = pd.read_parquet(path).reset_index(drop=True)
        scans.append(scan_symbol(symbol, bars, spec=spec))

    if not scans:
        print("没有可扫描的品种")
        return 0

    report = BreakoutReport(
        surge=summarize(
            collect_leg_samples(scans, group=Group.SURGE),
            horizons=spec.horizons,
        ),
        quiet=summarize(
            collect_leg_samples(scans, group=Group.QUIET),
            horizons=spec.horizons,
        ),
        lifts=symbol_lifts(
            scans,
            horizons=spec.horizons,
            min_symbol_n=args.min_symbol_n,
        ),
    )
    fingerprint = spec_hash(spec, args.interval)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(
        report,
        market=market.value,
        interval=args.interval,
        generated_at=generated_at,
        fingerprint=fingerprint,
        spec=spec,
        scans=scans,
    )

    payload = {
        "generated_at": generated_at,
        "spec": {
            "version": spec.version,
            "lookback": spec.lookback,
            "volume_multiple": spec.volume_multiple,
            "horizons": list(spec.horizons),
        },
        "spec_hash": fingerprint,
        "market": market.value,
        "interval": args.interval,
        "symbols": symbols,
        "scans": [
            {
                "symbol": scan.symbol,
                "rows": scan.rows,
                "start_time": scan.start_time,
                "end_time": scan.end_time,
                "events": len(scan.events),
                "skipped_no_volume": scan.skipped_no_volume,
                "skipped_stale": scan.skipped_stale,
            }
            for scan in scans
        ],
        "surge": [asdict(row) for row in report.surge],
        "quiet": [asdict(row) for row in report.quiet],
        "lifts": [asdict(row) for row in report.lifts],
        "events": [
            {
                "symbol": scan.symbol,
                "index": event.index,
                "direction": event.direction,
                "close": event.close,
                "level_price": event.level_price,
                "volume_ratio": event.volume_ratio,
                "is_volume_surge": event.is_volume_surge,
                "legs": [
                    {
                        "horizon": leg.horizon,
                        "observed": leg.observed,
                        "excursion_pct": leg.excursion_pct,
                        "confirm_index": leg.confirm_index,
                        "confirm_price": leg.confirm_price,
                        "confirm_excursion_pct": leg.confirm_excursion_pct,
                    }
                    for leg in event.legs
                ],
            }
            for scan in scans
            for event in scan.events
        ],
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"VOLUME_BREAKOUT_{market.value}_{args.interval}"
    markdown_path = args.output_dir / f"{stem}.md"
    json_path = args.output_dir / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"放量突破诊断已写入 {markdown_path} 与 {json_path}")
    return 0


def _pairs(
    scan: SymbolScan,
    direction: int,
    horizon: int,
    *,
    group: Group,
) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    for event in scan.events:
        if event.direction != direction:
            continue
        if group is Group.SURGE and not event.is_volume_surge:
            continue
        if group is Group.QUIET and event.is_volume_surge:
            continue
        for leg in event.legs:
            if leg.horizon != horizon or not leg.observed:
                continue
            if leg.excursion_pct is None or leg.confirm_excursion_pct is None:
                continue
            pairs.append(
                (float(leg.excursion_pct), float(leg.confirm_excursion_pct))
            )
    return pairs


def _positive_rate(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return sum(1 for value in values if value > 0.0) / len(values)


def _stats(values: Sequence[float]) -> _Stats:
    n = len(values)
    if n == 0:
        return _Stats(
            n=0,
            positive=0,
            rate=None,
            ci=None,
            ge_0_5=0,
            ge_1=0,
            ge_2=0,
            ge_3=0,
            median=None,
            mean=None,
            p25=None,
            p75=None,
        )
    arr = np.asarray(values, dtype=np.float64)
    positive = int(np.count_nonzero(arr > 0.0))
    return _Stats(
        n=n,
        positive=positive,
        rate=positive / n,
        ci=wilson_interval(positive, n),
        ge_0_5=int(np.count_nonzero(arr >= _PCT_THRESHOLDS[0])),
        ge_1=int(np.count_nonzero(arr >= _PCT_THRESHOLDS[1])),
        ge_2=int(np.count_nonzero(arr >= _PCT_THRESHOLDS[2])),
        ge_3=int(np.count_nonzero(arr >= _PCT_THRESHOLDS[3])),
        median=float(np.median(arr)),
        mean=float(arr.mean()),
        p25=float(np.percentile(arr, 25)),
        p75=float(np.percentile(arr, 75)),
    )


def _summarize(
    direction: int,
    horizon: int,
    values: Sequence[float],
    confirm_values: Sequence[float],
) -> LegSummary:
    base = _stats(values)
    confirm = _stats(confirm_values)
    return LegSummary(
        direction=direction,
        horizon=horizon,
        n=base.n,
        positive=base.positive,
        positive_rate=base.rate,
        positive_ci=base.ci,
        ge_0_5=base.ge_0_5,
        ge_1=base.ge_1,
        ge_2=base.ge_2,
        ge_3=base.ge_3,
        median_pct=base.median,
        mean_pct=base.mean,
        p25_pct=base.p25,
        p75_pct=base.p75,
        confirm_positive=confirm.positive,
        confirm_rate=confirm.rate,
        confirm_ci=confirm.ci,
        confirm_ge_0_5=confirm.ge_0_5,
        confirm_ge_1=confirm.ge_1,
        confirm_ge_2=confirm.ge_2,
        confirm_ge_3=confirm.ge_3,
        confirm_median_pct=confirm.median,
        confirm_mean_pct=confirm.mean,
        confirm_p25_pct=confirm.p25,
        confirm_p75_pct=confirm.p75,
    )


def _rate_lift(
    surge: LegSummary | None,
    quiet: LegSummary | None,
    *,
    confirm: bool,
) -> float | None:
    if surge is None or quiet is None:
        return None
    surge_rate = surge.confirm_rate if confirm else surge.positive_rate
    quiet_rate = quiet.confirm_rate if confirm else quiet.positive_rate
    if surge_rate is None or quiet_rate is None:
        return None
    return surge_rate - quiet_rate


def _header() -> str:
    return (
        "| 方向 | N | n | 同向离开率 | 95% CI | ≥0.5% | ≥1% | ≥2% | ≥3% | "
        "中位数 | 均值 | P25 | P75 |"
    )


def _separator() -> str:
    return "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"


def _summary_rows(
    rows: Sequence[LegSummary],
    *,
    confirm: bool,
) -> list[str]:
    if not rows:
        return ["| — | — | 0 | — | — | — | — | — | — | — | — | — | — |"]
    cells: list[str] = []
    for row in rows:
        if confirm:
            rate = row.confirm_rate
            ci = row.confirm_ci
            ge_0_5 = row.confirm_ge_0_5
            ge_1 = row.confirm_ge_1
            ge_2 = row.confirm_ge_2
            ge_3 = row.confirm_ge_3
            median = row.confirm_median_pct
            mean = row.confirm_mean_pct
            p25 = row.confirm_p25_pct
            p75 = row.confirm_p75_pct
        else:
            rate = row.positive_rate
            ci = row.positive_ci
            ge_0_5 = row.ge_0_5
            ge_1 = row.ge_1
            ge_2 = row.ge_2
            ge_3 = row.ge_3
            median = row.median_pct
            mean = row.mean_pct
            p25 = row.p25_pct
            p75 = row.p75_pct
        cells.append(
            "| "
            + " | ".join(
                [
                    _direction(row.direction),
                    str(row.horizon),
                    str(row.n),
                    _pct(rate),
                    _ci(ci),
                    _threshold_cell(ge_0_5, row.n),
                    _threshold_cell(ge_1, row.n),
                    _threshold_cell(ge_2, row.n),
                    _threshold_cell(ge_3, row.n),
                    _pct(median),
                    _pct(mean),
                    _pct(p25),
                    _pct(p75),
                ]
            )
            + " |"
        )
    return cells


def _direction(direction: int) -> str:
    return "向上突破" if direction > 0 else "向下突破"


def _threshold_cell(count: int, total: int) -> str:
    if total == 0:
        return "0"
    return f"{count} ({count / total:.0%})"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.2%}"


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.1%}"


def _ci(value: tuple[float, float] | None) -> str:
    return "—" if value is None else f"{value[0]:.1%}–{value[1]:.1%}"


def _format_time(value: int) -> str:
    if value <= 0:
        return "—"
    return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d %H:%M")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    raise SystemExit(main())
