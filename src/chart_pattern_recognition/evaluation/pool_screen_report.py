"""标的池筛选报告：跑一次四层漏斗，输出池子画像与拒绝原因。

回答一个问题：**新漏斗筛出来的池子，和旧的成交额 Top N 差多少，值不值得用？**

只输出流动性事实：入选名单、拒绝原因分布、成交额分档、点差分布、容量估算、
与旧口径的重叠度。不做收益、不生成信号、不进台账。

口径见 `.memory/43-universe-census.md` 第八点五节。
产物：`.data/trade-review/POOL_SCREEN.md/.json`
快照：`.data/universe/pools/<UTC>/`
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import numpy as np

from ..core.instruments import Instrument, InstrumentError
from ..derivatives.liquidity_screen import (
    PRODUCTION_SCREEN_SPEC,
    RejectReason,
    ScreenedContract,
    ScreenSpec,
    market_top_n,
    screen_universe,
    select_by_quota,
)
from ..derivatives.universe import (
    BookTicker,
    ContractInfo,
    Ticker24h,
    UniverseError,
    UniverseSnapshot,
    fetch_book_tickers,
    fetch_snapshot,
    parse_book_tickers,
    parse_exchange_info,
    parse_tickers,
)

__all__ = [
    "CountBucket",
    "GateStep",
    "PoolReport",
    "build_report",
    "load_pool_snapshot",
    "main",
    "render_markdown",
    "save_pool_snapshot",
    "write_report",
]

SCHEMA = "pool-screen-v1"
DEFAULT_POOL_DIR = Path(".data/universe/pools")
DEFAULT_OUTPUT_DIR = Path(".data/trade-review")
OUTPUT_STEM = "POOL_SCREEN"
LEGACY_SIZE = 100
#: 持仓根数与每日 4h 根数之比：容量 = 24h 成交额 × 该系数 × 参与率。
_HOLD_BARS = 72
_BARS_PER_DAY = 6
_CAPACITY_FACTOR = _HOLD_BARS / _BARS_PER_DAY
_PARTICIPATION = (0.001, 0.005, 0.01)
_VOLUME_EDGES: tuple[tuple[str, float], ...] = (
    ("< $2M", 2_000_000.0),
    ("$2–10M", 10_000_000.0),
    ("$10–50M", 50_000_000.0),
)
_VOLUME_TAIL = "≥ $50M"

_GATE_LABELS: Mapping[RejectReason, str] = {
    RejectReason.NOT_TRADING: "非 TRADING",
    RejectReason.NOT_PERPETUAL: "非永续",
    RejectReason.NOT_COIN: "非 COIN 类别",
    RejectReason.NOT_USDT: "非 USDT 计价",
    RejectReason.TOO_YOUNG: "上市不足",
    RejectReason.VOLUME_TOO_LOW: "成交额低于下限",
    RejectReason.VOLUME_TOO_HIGH: "成交额高于上限",
    RejectReason.IN_TOP_N: "落在成交额头部",
    RejectReason.NO_QUOTE: "无有效盘口",
    RejectReason.SPREAD_TOO_NARROW: "点差过窄",
    RejectReason.SPREAD_TOO_WIDE: "点差过宽",
    RejectReason.HISTORY_TOO_SHORT: "本地历史不足",
    RejectReason.TRADE_SIZE_ANOMALY: "单笔金额异常",
}


@dataclass(frozen=True, slots=True)
class GateStep:
    """一道闸门在漏斗里的位置：砍掉多少、还剩多少。"""

    reason: RejectReason
    label: str
    rejected: int
    remaining: int


@dataclass(frozen=True, slots=True)
class CountBucket:
    """一个分档的计数。"""

    label: str
    count: int


@dataclass(frozen=True, slots=True)
class PoolReport:
    """一次筛选的完整画像；所有字段都是事实，不含收益。"""

    fetched_at: str
    now_ms: int
    spec: ScreenSpec
    traded_universe: int
    selected: tuple[ScreenedContract, ...]
    passed: tuple[ScreenedContract, ...]
    rejected: tuple[tuple[str, RejectReason], ...]
    funnel: tuple[GateStep, ...]
    volume_buckets: tuple[CountBucket, ...]
    selected_buckets: tuple[CountBucket, ...]
    spread_p10: float | None
    spread_p50: float | None
    spread_p90: float | None
    capacity_low: float | None
    capacity_mid: float | None
    capacity_high: float | None
    legacy_symbols: tuple[str, ...]
    overlap: int
    unscannable: tuple[str, ...]


def build_report(
    contracts: Sequence[ContractInfo],
    tickers: Sequence[Ticker24h],
    quotes: Sequence[BookTicker],
    *,
    spec: ScreenSpec = PRODUCTION_SCREEN_SPEC,
    now_ms: int,
    fetched_at: str,
    legacy_size: int = LEGACY_SIZE,
) -> PoolReport:
    """跑一次漏斗并汇总成报告；同输入永远同输出。"""
    result = screen_universe(
        contracts, tickers, quotes, spec=spec, now_ms=now_ms
    )
    volumes = {ticker.symbol: ticker.quote_volume for ticker in tickers}
    tradable = {
        contract.symbol
        for contract in contracts
        if contract.is_trading
        and contract.quote_asset == "USDT"
        and contract.contract_type.value == "PERPETUAL"
    }
    legacy = market_top_n(contracts, volumes, legacy_size)
    legacy_symbols = tuple(
        sorted(legacy, key=lambda symbol: (-volumes.get(symbol, 0.0), symbol))
    )
    passed = result.passed
    passed_symbols = {item.contract.symbol for item in passed}
    selected = select_by_quota(passed, limit=spec.max_results)

    spreads = [item.spread_bp for item in passed]
    median_volume = (
        float(np.median([item.quote_volume for item in passed]))
        if passed
        else None
    )
    return PoolReport(
        fetched_at=fetched_at,
        now_ms=now_ms,
        spec=spec,
        traded_universe=len(tradable),
        selected=selected,
        passed=passed,
        rejected=result.rejected,
        funnel=_build_funnel(result.rejected, len(contracts)),
        volume_buckets=_volume_buckets(passed),
        selected_buckets=_volume_buckets(selected),
        spread_p10=_percentile(spreads, 10.0),
        spread_p50=_percentile(spreads, 50.0),
        spread_p90=_percentile(spreads, 90.0),
        capacity_low=_capacity(median_volume, _PARTICIPATION[0]),
        capacity_mid=_capacity(median_volume, _PARTICIPATION[1]),
        capacity_high=_capacity(median_volume, _PARTICIPATION[2]),
        legacy_symbols=legacy_symbols,
        overlap=len(passed_symbols & legacy),
        unscannable=_unscannable_symbols(passed),
    )


def _build_funnel(
    rejected: Sequence[tuple[str, RejectReason]],
    total: int,
) -> tuple[GateStep, ...]:
    """按 `RejectReason` 声明顺序累减，得到每道闸门的位置。"""
    tally: dict[RejectReason, int] = {}
    for _, reason in rejected:
        tally[reason] = tally.get(reason, 0) + 1
    remaining = total
    steps: list[GateStep] = []
    for reason in RejectReason:
        count = tally.get(reason, 0)
        remaining -= count
        steps.append(
            GateStep(
                reason=reason,
                label=_GATE_LABELS[reason],
                rejected=count,
                remaining=remaining,
            )
        )
    return tuple(steps)


def _volume_buckets(
    selected: Sequence[ScreenedContract],
) -> tuple[CountBucket, ...]:
    counts = [0] * (len(_VOLUME_EDGES) + 1)
    for item in selected:
        index = len(_VOLUME_EDGES)
        for position, (_, edge) in enumerate(_VOLUME_EDGES):
            if item.quote_volume < edge:
                index = position
                break
        counts[index] += 1
    labels = [label for label, _ in _VOLUME_EDGES] + [_VOLUME_TAIL]
    return tuple(
        CountBucket(label=label, count=count)
        for label, count in zip(labels, counts, strict=True)
    )


def _percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def _capacity(median_volume: float | None, participation: float) -> float | None:
    if median_volume is None:
        return None
    return median_volume * _CAPACITY_FACTOR * participation


def _unscannable_symbols(
    selected: Sequence[ScreenedContract],
) -> tuple[str, ...]:
    """入池但扫描器解析不了的 symbol（如中文交易对），必须单独报出来。"""
    blocked: list[str] = []
    for item in selected:
        try:
            Instrument.usdm(item.contract.symbol)
        except InstrumentError:
            blocked.append(item.contract.symbol)
    return tuple(blocked)


def render_markdown(report: PoolReport) -> str:
    """渲染成 Markdown；只陈述事实，不下“这个池子好”的结论。"""
    lines = [
        "# 标的池筛选（L0.4）",
        "",
        f"- 生成时间：{report.fetched_at}",
        f"- 规则指纹：`{report.spec.fingerprint()}`",
        (
            f"- 闸门：上市 ≥{report.spec.min_age_days:g} 天、"
            f"成交额 ≥${report.spec.min_quote_volume:,.0f}、"
            f"剔除前 {report.spec.exclude_top_n}、"
            f"点差 {report.spec.min_spread_bp:g}–{report.spec.max_spread_bp:g}bp"
        ),
        f"- 全市场可交易 USDT 永续：{report.traded_universe}",
        (
            f"- 通过全部闸门：**{len(report.passed)}**；"
            f"按成交额分档配额取出 {len(report.selected)} 个"
        ),
        (
            f"- 与旧口径 Top {len(report.legacy_symbols)} 重叠："
            f"**{report.overlap}**"
        ),
        "",
        "## 一、漏斗",
        "",
        "| 闸门 | 拒绝 | 剩余 |",
        "| --- | ---: | ---: |",
    ]
    for step in report.funnel:
        if step.rejected == 0:
            continue
        lines.append(f"| {step.label} | {step.rejected} | {step.remaining} |")
    lines.extend(
        [
            "",
            "## 二、成交额分档",
            "",
            "| 24h 成交额 | 通过 | 入选 |",
            "| --- | ---: | ---: |",
        ]
    )
    for passed_bucket, selected_bucket in zip(
        report.volume_buckets, report.selected_buckets, strict=True
    ):
        lines.append(
            f"| {passed_bucket.label} | {passed_bucket.count} | "
            f"{selected_bucket.count} |"
        )
    lines.extend(
        [
            "",
            "## 三、点差与容量",
            "",
            (
                f"- 点差 p10 / p50 / p90：{_fmt_bp(report.spread_p10)} / "
                f"{_fmt_bp(report.spread_p50)} / {_fmt_bp(report.spread_p90)}"
            ),
            f"- 容量估算（中位成交额 × {_CAPACITY_FACTOR:g} 根 × 参与率）：",
            f"  - 0.1%：{_fmt_money(report.capacity_low)}",
            f"  - 0.5%：{_fmt_money(report.capacity_mid)}",
            f"  - 1.0%：{_fmt_money(report.capacity_high)}",
            "",
        ]
    )
    if report.selected:
        lines.extend(
            [
                "## 四、入选名单",
                "",
                "| # | symbol | 24h 成交额 | 点差 bp |",
                "| ---: | --- | ---: | ---: |",
            ]
        )
        for index, item in enumerate(report.selected, start=1):
            lines.append(
                f"| {index} | `{item.contract.symbol}` | "
                f"${item.quote_volume:,.0f} | {item.spread_bp:.2f} |"
            )
    else:
        lines.extend(["## 四、入选名单", "", "本次筛选没有品种通过全部闸门。"])

    if report.unscannable:
        blocked = "、".join(f"`{symbol}`" for symbol in report.unscannable)
        lines.extend(
            [
                "",
                (
                    f"> 其中 {len(report.unscannable)} 个 symbol 无法被扫描器解析"
                    f"（非 ASCII 或长度不符）：{blocked}。它们占池子名额但不产生扫描。"
                ),
            ]
        )

    lines.extend(
        [
            "",
            "## 五、读法",
            "",
            "- 重叠度为 0 说明新旧池子几乎不共用品种：旧池子上的任何结论都不能迁移。",
            (
                "- 名单按成交额分档配额抽取（<$2M 10% / $2–10M 42% / "
                "$10–50M 40% / ≥$50M 8%），同档内优先点差窄的品种；"
                "**不是按成交额取前 N**。"
            ),
            "- 容量按“24h 成交额 / 6 × 72 根 × 参与率”估算，是量级判断，不是精确上限；",
            "  真实容量还要看盘口深度与你的成交方式。",
            "- 点差与成交额都是**单次快照**，不能当历史均值，也不能用于回填历史时点。",
            "- 存活偏差仍在：退市品种没有 K 线，池子结论只能用 `survivor-conditional` 表述。",
            "",
        ]
    )
    return "\n".join(lines)


def _fmt_bp(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}bp"


def _fmt_money(value: float | None) -> str:
    return "—" if value is None else f"${value:,.0f}"


def save_pool_snapshot(
    snapshot: UniverseSnapshot,
    quotes: Sequence[BookTicker],
    directory: Path = DEFAULT_POOL_DIR,
) -> Path:
    """原始响应 append-only 落盘；同一 UTC 秒重跑覆盖同目录。"""
    stamp = _stamp(snapshot.fetched_at)
    target = directory / stamp
    target.mkdir(parents=True, exist_ok=True)
    (target / "exchange_info.json").write_text(
        json.dumps(snapshot.raw_exchange_info, ensure_ascii=False),
        encoding="utf-8",
    )
    (target / "tickers_24hr.json").write_text(
        json.dumps(snapshot.raw_tickers, ensure_ascii=False),
        encoding="utf-8",
    )
    (target / "book_tickers.json").write_text(
        json.dumps(
            [
                {
                    "symbol": item.symbol,
                    "bidPrice": item.bid,
                    "askPrice": item.ask,
                    "time": item.time,
                }
                for item in quotes
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (target / "manifest.json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "fetched_at": snapshot.fetched_at,
                "contracts": len(snapshot.contracts),
                "tickers": len(snapshot.tickers),
                "quotes": len(quotes),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return target


def load_pool_snapshot(
    directory: Path = DEFAULT_POOL_DIR,
) -> tuple[UniverseSnapshot, tuple[BookTicker, ...]]:
    """读取最近一次含盘口的快照；缺失时抛 `UniverseError`。"""
    if not directory.exists():
        raise UniverseError(f"快照目录不存在：{directory}")
    candidates = sorted(path for path in directory.iterdir() if path.is_dir())
    if not candidates:
        raise UniverseError(f"快照目录为空：{directory}")
    target = candidates[-1]
    manifest_obj: object = json.loads(
        (target / "manifest.json").read_text(encoding="utf-8")
    )
    if not isinstance(manifest_obj, dict):
        raise UniverseError(f"manifest 不是对象：{target}")
    manifest = cast(dict[object, object], manifest_obj)
    fetched_at = manifest.get("fetched_at")
    if not isinstance(fetched_at, str):
        raise UniverseError(f"manifest 缺少 fetched_at：{target}")
    raw_info: object = json.loads(
        (target / "exchange_info.json").read_text(encoding="utf-8")
    )
    raw_tickers: object = json.loads(
        (target / "tickers_24hr.json").read_text(encoding="utf-8")
    )
    raw_books: object = json.loads(
        (target / "book_tickers.json").read_text(encoding="utf-8")
    )
    snapshot = UniverseSnapshot(
        fetched_at=fetched_at,
        contracts=parse_exchange_info(raw_info),
        tickers=parse_tickers(raw_tickers),
        raw_exchange_info=raw_info,
        raw_tickers=raw_tickers,
    )
    return snapshot, parse_book_tickers(raw_books)


def write_report(
    report: PoolReport, directory: Path = DEFAULT_OUTPUT_DIR
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "fetched_at": report.fetched_at,
                "now_ms": report.now_ms,
                "fingerprint": report.spec.fingerprint(),
                "traded_universe": report.traded_universe,
                "passed_total": len(report.passed),
                "selected_total": len(report.selected),
                "unscannable": list(report.unscannable),
                "selected": [
                    {
                        "symbol": item.contract.symbol,
                        "quote_volume": item.quote_volume,
                        "spread_bp": item.spread_bp,
                    }
                    for item in report.selected
                ],
                "rejected": [
                    {"symbol": symbol, "reason": reason.value}
                    for symbol, reason in report.rejected
                ],
                "funnel": [
                    {
                        "reason": step.reason.value,
                        "label": step.label,
                        "rejected": step.rejected,
                        "remaining": step.remaining,
                    }
                    for step in report.funnel
                ],
                "volume_buckets": [
                    {"label": bucket.label, "count": bucket.count}
                    for bucket in report.volume_buckets
                ],
                "selected_buckets": [
                    {"label": bucket.label, "count": bucket.count}
                    for bucket in report.selected_buckets
                ],
                "spread": {
                    "p10": report.spread_p10,
                    "p50": report.spread_p50,
                    "p90": report.spread_p90,
                },
                "capacity": {
                    "p01": report.capacity_low,
                    "p05": report.capacity_mid,
                    "p10": report.capacity_high,
                },
                "legacy_symbols": list(report.legacy_symbols),
                "overlap": report.overlap,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def _stamp(fetched_at: str) -> str:
    return datetime.fromisoformat(fetched_at).astimezone(UTC).strftime(
        "%Y%m%dT%H%M%SZ"
    )


def main(*, fetch: bool = True) -> None:
    """跑一次筛选并落盘；`fetch=False` 复用最近快照，不触网。"""
    if fetch:
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            snapshot = fetch_snapshot(client)
            quotes = fetch_book_tickers(client)
        directory = save_pool_snapshot(snapshot, quotes)
        print(f"snapshot: {directory}")
    else:
        snapshot, quotes = load_pool_snapshot()
        print(f"snapshot: {snapshot.fetched_at}")
    now_ms = int(time.time() * 1000)
    report = build_report(
        snapshot.contracts,
        snapshot.tickers,
        quotes,
        now_ms=now_ms,
        fetched_at=snapshot.fetched_at,
    )
    path = write_report(report)
    print(f"written: {path}")
    print(
        f"universe {report.traded_universe} passed {len(report.passed)} "
        f"shown {len(report.selected)} "
        f"overlap {report.overlap}/{len(report.legacy_symbols)}"
    )


if __name__ == "__main__":
    main()
