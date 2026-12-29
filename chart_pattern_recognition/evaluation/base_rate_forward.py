"""基率池预注册的前向采样与判据（`base-rate-forward-v1`）。

预注册：`.memory/90-preregistration-base-rate-atlas-5m-staircase.md`（`R-BASE-ATLAS-5M-001`）。

- 只收 `confirm_time >= frozen_at`（UTC 00:00）的窗口；旧样本不得回测。
- 非重叠：同品种上按 `confirm_index` 升序，若某信号的结果窗（到 `end_confirm_index`）与上一个
  已接受信号的结果窗重叠，则跳过该信号、不计数。
- 前向样本写 append-only JSONL（`.data/forward/base_rate_{hypothesis_id}.jsonl`），按
  `(symbol, confirm_time)` 去重；字段：`symbol, confirm_time, anchor_index, confirm_index,
  entry_close, atr, end_time, end_price, net_atr, up`（`end_time` = 第 N 个已确认折点的确认根时间）。
- 前向基线（只作对照，不替换冻结基线）：同 group（锚点 × 腿数 × horizon）全部 patterns 在
  `frozen_at` 之后已结算窗口的 up 率；按品种同样切分，用于广度判据。
- 判据（全部满足才通过）：`n >= min_forward_n`；前向 lift 对冻结基线的 Wald 95% CI 下界 >
  `min_lift_ci_low`；广度 >= `min_breadth`（品种前向 `n >= 3` 且该品种前向 up 率 > 该品种前向
  同口径基线；正品种数 / 有前向事件的品种数）。
- `n < min_forward_n` → `pending`（维持 `REGISTERED`，不下结论、不写 evidence）；
  n 达标且全过 → `passed`（evidence tier C：线索级，不是 A/B live）；否则 `killed`（`REJECTED`）。
  终态写 `evidence/base_rate_forward_{hypothesis_id}.json` 并追加 `evidence/trials.jsonl`。

只读本地 klines 缓存，不触网。产物：前向样本 JSONL + `.data/trade-review/BASE_RATE_FORWARD_{id}.md/.json`。
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.structure_atlas import (
    DEFAULT_ATLAS_SPEC,
    AtlasScan,
    AtlasSpec,
    build_atlas_windows,
    measure_atlas_forward,
)
from ..atr import atr_series
from ..evidence_tier import EvidenceTier
from ..instruments import Market, interval_slug
from ..research.base_rate_gate import Preregistration, load_registry
from ..research.evidence import EvidenceFile, EvidenceRecord, save_evidence
from ..research.ledger import DEFAULT_FAMILY_BUDGET, TrialLedger, TrialRecord
from ..zigzag import zigzag_indicator

__all__ = [
    "DEFAULT_EVIDENCE_DIR",
    "DEFAULT_FORWARD_DIR",
    "DEFAULT_HYPOTHESIS_ID",
    "DEFAULT_KLINE_DIR",
    "DEFAULT_LEDGER_PATH",
    "DEFAULT_REGISTRY",
    "DEFAULT_REVIEW_DIR",
    "FORWARD_VERSION",
    "FROZEN_SYMBOLS",
    "SYMBOL_MIN_N",
    "ForwardSample",
    "ForwardStatus",
    "ForwardVerdict",
    "FrozenPattern",
    "SymbolRow",
    "SymbolScan",
    "append_forward_evidence",
    "append_samples",
    "build_evidence_record",
    "collect_symbol_forward",
    "evaluate_forward",
    "load_samples",
    "main",
    "parse_frozen_definition",
    "render_markdown",
    "report_payload",
    "scan_symbol_forward",
    "select_non_overlapping",
]

FORWARD_VERSION = "base-rate-forward-v1"
DEFAULT_HYPOTHESIS_ID = "R-BASE-ATLAS-5M-001"
DEFAULT_REGISTRY = Path(".data/trade-review/BASE_RATES_PREREGS.json")
DEFAULT_KLINE_DIR = Path(".data/klines/usdm")
DEFAULT_FORWARD_DIR = Path(".data/forward")
DEFAULT_REVIEW_DIR = Path(".data/trade-review")
DEFAULT_LEDGER_PATH = Path("evidence/trials.jsonl")
DEFAULT_EVIDENCE_DIR = Path("evidence")

#: 90 号预注册冻结的 8 个品种（与 `structure_atlas_report._DEFAULT_SYMBOLS` 一致）。
FROZEN_SYMBOLS: tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
#: 广度判据的品种最小前向样本（90 号预注册第 4 节判据 3）。
SYMBOL_MIN_N = 3

_REQUIRED_COLUMNS = ("time", "high", "low", "close")
_ANCHOR_KINDS: dict[str, str] = {"高锚点": "high", "低锚点": "low"}
_WINDOW_PATTERN = re.compile(r"^未来(\d+)笔$")


class ForwardStatus(StrEnum):
    """前向判据状态：未达最小样本 / 通过 / 不通过。"""

    PENDING = "pending"
    PASSED = "passed"
    KILLED = "killed"


@dataclass(frozen=True, slots=True)
class FrozenPattern:
    """预注册冻结的结构图谱格定义（从 `condition` / `window` 文本解析）。"""

    anchor_kind: str
    leg_count: int
    pattern: str
    horizon: int


@dataclass(frozen=True, slots=True)
class ForwardSample:
    """一条前向已结算、非重叠的样本（字段与 90 号预注册一致）。"""

    symbol: str
    confirm_time: int
    anchor_index: int
    confirm_index: int
    entry_close: float
    atr: float
    end_time: int
    end_price: float
    net_atr: float
    up: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "confirm_time": self.confirm_time,
            "anchor_index": self.anchor_index,
            "confirm_index": self.confirm_index,
            "entry_close": self.entry_close,
            "atr": self.atr,
            "end_time": self.end_time,
            "end_price": self.end_price,
            "net_atr": self.net_atr,
            "up": self.up,
        }


@dataclass(frozen=True, slots=True)
class SymbolScan:
    """一个品种的前向扫描结果：非重叠样本 + 同组（全部 patterns）前向基线计数。"""

    symbol: str
    samples: tuple[ForwardSample, ...]
    group_observed: int
    group_up: int
    skipped_overlap: int
    bars: int
    data_end: int


@dataclass(frozen=True, slots=True)
class SymbolRow:
    """广度判据里一行品种：前向 n / up 与同品种前向同口径基线。"""

    symbol: str
    n: int
    up: int
    up_rate: float | None
    baseline_n: int
    baseline_rate: float | None
    positive: bool


@dataclass(frozen=True, slots=True)
class ForwardVerdict:
    """一次前向判据的结果。"""

    status: ForwardStatus
    n: int
    up: int
    up_rate: float | None
    lift: float | None
    lift_ci_low: float | None
    lift_ci_high: float | None
    baseline_rate_forward: float | None
    baseline_n_forward: int
    positive_symbols: int
    eligible_symbols: int
    breadth: float | None
    symbol_rows: tuple[SymbolRow, ...]


def parse_frozen_definition(condition: str, window: str) -> FrozenPattern:
    """从冻结的格文本解析出扫描需要的锚点 / 腿数 / 模式 / horizon；不合格式直接报错。"""
    parts = condition.split("·")
    if len(parts) != 4 or parts[0] != "结构图谱":
        raise ValueError(f"不是结构图谱条件：{condition!r}")
    anchor_kind = _ANCHOR_KINDS.get(parts[1])
    if anchor_kind is None:
        raise ValueError(f"未知锚点：{parts[1]!r}")
    if not parts[2].endswith("腿"):
        raise ValueError(f"腿数格式不对：{parts[2]!r}")
    try:
        leg_count = int(parts[2][:-1])
    except ValueError as exc:
        raise ValueError(f"腿数不是整数：{parts[2]!r}") from exc
    match = _WINDOW_PATTERN.match(window)
    if match is None:
        raise ValueError(f"测量窗不是「未来N笔」：{window!r}")
    return FrozenPattern(
        anchor_kind=anchor_kind,
        leg_count=leg_count,
        pattern=parts[3],
        horizon=int(match.group(1)),
    )


def select_non_overlapping(
    candidates: Sequence[tuple[ForwardSample, int]],
) -> tuple[tuple[ForwardSample, ...], int]:
    """同品种按 `confirm_index` 升序；结果窗 `[confirm_index, end_confirm]` 重叠就跳过。

    入参每项是 `(样本, end_confirm_index)`；返回 `(接受的样本, 跳过的重叠数)`。
    """
    ordered = sorted(
        candidates, key=lambda item: (item[0].confirm_index, item[0].confirm_time)
    )
    accepted: list[ForwardSample] = []
    skipped = 0
    last_end = -1
    for sample, end_confirm in ordered:
        if sample.confirm_index <= last_end:
            skipped += 1
            continue
        accepted.append(sample)
        last_end = end_confirm
    return tuple(accepted), skipped


def collect_symbol_forward(
    symbol: str,
    scan: AtlasScan,
    close: NDArray[np.float64],
    atr: NDArray[np.float64],
    times: NDArray[np.int64],
    *,
    target: FrozenPattern,
    frozen_at: int,
) -> SymbolScan:
    """在一个已构建的 `AtlasScan` 上收集前向样本与同组前向基线计数。"""
    group_observed = 0
    group_up = 0
    candidates: list[tuple[ForwardSample, int]] = []
    for window in scan.windows:
        if window.anchor_kind.name.lower() != target.anchor_kind:
            continue
        if window.leg_count != target.leg_count:
            continue
        confirm_time = int(times[window.confirm_index])
        if confirm_time < frozen_at:
            continue
        outcome = next(
            (
                item
                for item in measure_atlas_forward(scan, window, close, atr)
                if item.horizon == target.horizon
            ),
            None,
        )
        if outcome is None or not outcome.observed:
            continue
        if (
            outcome.up is None
            or outcome.net_atr is None
            or outcome.end_confirm_index is None
        ):
            continue
        group_observed += 1
        group_up += int(outcome.up)
        if window.pattern != target.pattern:
            continue
        end_pivot = scan.visible_pivots[window.anchor_position + target.horizon]
        candidates.append(
            (
                ForwardSample(
                    symbol=symbol,
                    confirm_time=confirm_time,
                    anchor_index=int(window.pivots[-1].index),
                    confirm_index=int(window.confirm_index),
                    entry_close=float(close[window.confirm_index]),
                    atr=float(atr[window.confirm_index]),
                    end_time=int(times[outcome.end_confirm_index]),
                    end_price=float(end_pivot.price),
                    net_atr=float(outcome.net_atr),
                    up=bool(outcome.up),
                ),
                int(outcome.end_confirm_index),
            )
        )
    accepted, skipped = select_non_overlapping(candidates)
    return SymbolScan(
        symbol=symbol,
        samples=accepted,
        group_observed=group_observed,
        group_up=group_up,
        skipped_overlap=skipped,
        bars=int(times.shape[0]),
        data_end=int(times[-1]) if times.size else 0,
    )


def scan_symbol_forward(
    symbol: str,
    interval: str,
    bars: pd.DataFrame,
    *,
    target: FrozenPattern,
    frozen_at: int,
    spec: AtlasSpec = DEFAULT_ATLAS_SPEC,
) -> SymbolScan:
    """读一个品种的 K 线，按 `structure-atlas-v1` 口径回放并收集前向样本。

    与 `structure_atlas_report.scan_symbol` 对齐：最后一根 K 线不算已结算
    （`settled_index = len - 2`）。
    """
    missing = [name for name in _REQUIRED_COLUMNS if name not in bars.columns]
    if missing:
        raise ValueError(f"{symbol} 缺少字段：{', '.join(missing)}")
    if bars.empty:
        raise ValueError(f"{symbol} 行情为空")
    ordered = bars.sort_values("time").reset_index(drop=True)
    result = zigzag_indicator(ordered)
    high = ordered["high"].to_numpy(dtype=np.float64)
    low = ordered["low"].to_numpy(dtype=np.float64)
    close = ordered["close"].to_numpy(dtype=np.float64)
    atr = atr_series(high, low, close, period=8)
    times = ordered["time"].to_numpy(dtype=np.int64)
    scan = build_atlas_windows(
        symbol,
        interval,
        result.pivots,
        atr,
        settled_index=len(ordered) - 2,
        spec=spec,
    )
    return collect_symbol_forward(
        symbol, scan, close, atr, times, target=target, frozen_at=frozen_at
    )


def evaluate_forward(
    prereg: Preregistration,
    samples: Sequence[ForwardSample],
    *,
    symbol_group_stats: Mapping[str, tuple[int, int]],
    symbol_min_n: int = SYMBOL_MIN_N,
) -> ForwardVerdict:
    """按 90 号预注册的判据评估前向样本。

    `symbol_group_stats`：品种 → (同组全部 patterns 前向已结算窗口数, 其中 up 数)。
    """
    n = len(samples)
    up = sum(1 for item in samples if item.up)
    up_rate = None if n == 0 else up / n
    cell = prereg.cell
    lift = (
        None
        if up_rate is None or cell.baseline_rate is None
        else up_rate - cell.baseline_rate
    )
    interval = None
    if n > 0 and cell.baseline_n is not None and cell.baseline_rate is not None:
        interval = replace(cell, n=n, successes=up).lift_ci()

    by_symbol: dict[str, list[bool]] = defaultdict(list)
    for sample in samples:
        by_symbol[sample.symbol].append(sample.up)
    rows: list[SymbolRow] = []
    for symbol in sorted(set(symbol_group_stats) | set(by_symbol)):
        outcomes = by_symbol.get(symbol, [])
        sym_n = len(outcomes)
        sym_up = sum(1 for hit in outcomes if hit)
        sym_rate = None if sym_n == 0 else sym_up / sym_n
        stats = symbol_group_stats.get(symbol)
        base_n, base_up = (0, 0) if stats is None else stats
        sym_baseline = None if base_n <= 0 else base_up / base_n
        positive = (
            sym_n >= symbol_min_n
            and sym_rate is not None
            and sym_baseline is not None
            and sym_rate > sym_baseline
        )
        rows.append(
            SymbolRow(
                symbol=symbol,
                n=sym_n,
                up=sym_up,
                up_rate=sym_rate,
                baseline_n=base_n,
                baseline_rate=sym_baseline,
                positive=positive,
            )
        )
    eligible = sum(1 for row in rows if row.n > 0)
    positive_symbols = sum(1 for row in rows if row.positive)
    breadth = None if eligible == 0 else positive_symbols / eligible

    total_observed = sum(stats[0] for stats in symbol_group_stats.values())
    total_up = sum(stats[1] for stats in symbol_group_stats.values())
    baseline_forward = None if total_observed == 0 else total_up / total_observed

    if n < prereg.min_forward_n:
        status = ForwardStatus.PENDING
    else:
        lift_ok = interval is not None and interval[0] > prereg.min_lift_ci_low
        breadth_ok = breadth is not None and breadth >= prereg.min_breadth
        status = (
            ForwardStatus.PASSED if lift_ok and breadth_ok else ForwardStatus.KILLED
        )

    return ForwardVerdict(
        status=status,
        n=n,
        up=up,
        up_rate=up_rate,
        lift=lift,
        lift_ci_low=None if interval is None else interval[0],
        lift_ci_high=None if interval is None else interval[1],
        baseline_rate_forward=baseline_forward,
        baseline_n_forward=total_observed,
        positive_symbols=positive_symbols,
        eligible_symbols=eligible,
        breadth=breadth,
        symbol_rows=tuple(rows),
    )


# ---------------------------------------------------------------- JSONL 样本


def sample_from_dict(data: Mapping[str, object]) -> ForwardSample:
    """读一行前向样本；字段缺失或类型不符直接报错。"""
    return ForwardSample(
        symbol=_str_field(data, "symbol"),
        confirm_time=_int_field(data, "confirm_time"),
        anchor_index=_int_field(data, "anchor_index"),
        confirm_index=_int_field(data, "confirm_index"),
        entry_close=_float_field(data, "entry_close"),
        atr=_float_field(data, "atr"),
        end_time=_int_field(data, "end_time"),
        end_price=_float_field(data, "end_price"),
        net_atr=_float_field(data, "net_atr"),
        up=_bool_field(data, "up"),
    )


def load_samples(path: Path) -> tuple[ForwardSample, ...]:
    """读 append-only JSONL；文件不存在视为空。"""
    if not path.exists():
        return ()
    samples: list[ForwardSample] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            payload: object = json.loads(line)
            if not isinstance(payload, Mapping):
                raise TypeError(f"{path.name} 的样本行必须是 JSON 对象")
            samples.append(sample_from_dict(cast(Mapping[str, object], payload)))
    return tuple(samples)


def append_samples(path: Path, samples: Sequence[ForwardSample]) -> int:
    """append-only 追加前向样本；按 `(symbol, confirm_time)` 去重，返回新增条数。"""
    seen = {(item.symbol, item.confirm_time) for item in load_samples(path)}
    fresh: list[ForwardSample] = []
    for item in samples:
        key = (item.symbol, item.confirm_time)
        if key in seen:
            continue
        seen.add(key)
        fresh.append(item)
    if not fresh:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for item in fresh:
            handle.write(
                json.dumps(item.to_dict(), ensure_ascii=False, sort_keys=True) + "\n"
            )
    return len(fresh)


# ---------------------------------------------------------------- 报告


def report_payload(
    prereg: Preregistration,
    verdict: ForwardVerdict,
    *,
    generated_at: str,
    samples_path: Path,
    data_end: str | None,
) -> dict[str, object]:
    """前向判据报告的 JSON 文档。"""
    return {
        "version": FORWARD_VERSION,
        "hypothesis_id": prereg.hypothesis_id,
        "spec_hash": prereg.spec_hash,
        "cell_id": prereg.cell_id,
        "frozen_at": prereg.frozen_at,
        "generated_at": generated_at,
        "status": verdict.status.value,
        "n": verdict.n,
        "up": verdict.up,
        "up_rate": verdict.up_rate,
        "lift": verdict.lift,
        "lift_ci_low": verdict.lift_ci_low,
        "lift_ci_high": verdict.lift_ci_high,
        "baseline_rate_frozen": prereg.cell.baseline_rate,
        "baseline_n_frozen": prereg.cell.baseline_n,
        "baseline_rate_forward": verdict.baseline_rate_forward,
        "baseline_n_forward": verdict.baseline_n_forward,
        "breadth": verdict.breadth,
        "positive_symbols": verdict.positive_symbols,
        "eligible_symbols": verdict.eligible_symbols,
        "criteria": {
            "min_forward_n": prereg.min_forward_n,
            "min_breadth": prereg.min_breadth,
            "min_lift_ci_low": prereg.min_lift_ci_low,
            "n_ok": verdict.n >= prereg.min_forward_n,
            "lift_ok": (
                verdict.lift_ci_low is not None
                and verdict.lift_ci_low > prereg.min_lift_ci_low
            ),
            "breadth_ok": (
                verdict.breadth is not None and verdict.breadth >= prereg.min_breadth
            ),
        },
        "symbols": [
            {
                "symbol": row.symbol,
                "n": row.n,
                "up": row.up,
                "up_rate": row.up_rate,
                "baseline_n": row.baseline_n,
                "baseline_rate": row.baseline_rate,
                "positive": row.positive,
            }
            for row in verdict.symbol_rows
        ],
        "samples_path": str(samples_path),
        "data_end": data_end,
    }


def _fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _fmt_lift(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.1f}pp"


def render_markdown(
    prereg: Preregistration,
    verdict: ForwardVerdict,
    *,
    generated_at: str,
    samples_path: Path,
    data_end: str | None,
) -> str:
    """前向判据报告的 Markdown。"""
    n_ok = verdict.n >= prereg.min_forward_n
    lift_ok = (
        verdict.lift_ci_low is not None
        and verdict.lift_ci_low > prereg.min_lift_ci_low
    )
    breadth_ok = (
        verdict.breadth is not None and verdict.breadth >= prereg.min_breadth
    )
    lines: list[str] = [
        f"# 基率预注册前向判据：{prereg.hypothesis_id}（{FORWARD_VERSION}）",
        "",
        (
            f"> 生成时间：{generated_at} ｜ 冻结日：{prereg.frozen_at} ｜ cell `{prereg.cell_id}`"
            f" ｜ spec `{prereg.spec_hash}`"
        ),
        f"> 前向样本：`{samples_path}`（append-only JSONL）；数据末端：{data_end or '—'}",
        "",
        f"- 状态：**{verdict.status.value}**",
        f"- 前向 n：{verdict.n} / 最小 {prereg.min_forward_n}（{n_ok}）",
        (
            f"- 前向 up 率：{_fmt_pct(verdict.up_rate)}（up {verdict.up}）；冻结基线 "
            f"{_fmt_pct(prereg.cell.baseline_rate)}；lift {_fmt_lift(verdict.lift)}，"
            f"Wald 95% CI [{_fmt_lift(verdict.lift_ci_low)}, {_fmt_lift(verdict.lift_ci_high)}]"
            f"（下限 > {prereg.min_lift_ci_low}：{lift_ok}）"
        ),
        (
            f"- 广度：{_fmt_pct(verdict.breadth)}（正品种 {verdict.positive_symbols} / "
            f"有前向事件品种 {verdict.eligible_symbols}，门槛 {prereg.min_breadth}："
            f"{breadth_ok}）"
        ),
        (
            f"- 前向同组基线（对照，不替换冻结基线）：{_fmt_pct(verdict.baseline_rate_forward)}"
            f"（n={verdict.baseline_n_forward}）"
        ),
        "",
        "| 品种 | 前向 n | up | up 率 | 同品种前向基线 (n) | 正品种 |",
        "| --- | ---: | ---: | ---: | --- | --- |",
    ]
    for row in verdict.symbol_rows:
        baseline = (
            "—"
            if row.baseline_rate is None
            else f"{_fmt_pct(row.baseline_rate)} ({row.baseline_n})"
        )
        lines.append(
            f"| {row.symbol} | {row.n} | {row.up} | {_fmt_pct(row.up_rate)} | "
            f"{baseline} | {'是' if row.positive else '否'} |"
        )
    lines.extend(
        [
            "",
            (
                "- 判据全额满足才 `passed`（tier C，线索级）；n 达标仍不满足 → `killed`（REJECTED）；"
                "n 不足 → `pending`（维持 REGISTERED，不写 evidence）。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- evidence / 台账


def build_evidence_record(
    prereg: Preregistration,
    verdict: ForwardVerdict,
    *,
    data_start: str,
    data_end: str,
) -> EvidenceRecord:
    """终态（passed / killed）的证据行；`mean/win_rate` 记前向 up 率，`ci_low/high` 记 lift 的 Wald 区间。"""
    if verdict.status is ForwardStatus.PENDING:
        raise ValueError("前向样本未达最小样本（pending），不得写 evidence")
    if verdict.up_rate is None or verdict.lift_ci_low is None or verdict.lift_ci_high is None:
        raise ValueError("终态判决缺少前向 up 率或 lift 区间")
    tier = (
        EvidenceTier.C
        if verdict.status is ForwardStatus.PASSED
        else EvidenceTier.REJECTED
    )
    return EvidenceRecord(
        hypothesis_id=prereg.hypothesis_id,
        version=FORWARD_VERSION,
        family=prereg.cell.family.value,
        market=Market(prereg.cell.market),
        tier=tier,
        reason=(
            f"n={verdict.n}; up={verdict.up}/{verdict.n} ({verdict.up_rate:.4f}); "
            f"lift={verdict.lift:+.4f}; lift_ci_low={verdict.lift_ci_low:+.4f}; "
            f"breadth={verdict.breadth}; pos={verdict.positive_symbols}/"
            f"{verdict.eligible_symbols}"
        ),
        spec_hash=prereg.spec_hash,
        data_start=data_start,
        data_end=data_end,
        n=verdict.n,
        mean=verdict.up_rate,
        median=verdict.up_rate,
        win_rate=verdict.up_rate,
        ci_low=verdict.lift_ci_low,
        ci_high=verdict.lift_ci_high,
        baseline_n=prereg.cell.baseline_n,
        baseline_mean=prereg.cell.baseline_rate,
        lift=verdict.lift,
        p_value=None,
        p_adjusted=None,
        positive_symbols=verdict.positive_symbols,
        total_symbols=verdict.eligible_symbols,
        extras={
            "protocol": FORWARD_VERSION,
            "frozen_at": prereg.frozen_at,
            "up": verdict.up,
            "up_rate": verdict.up_rate,
            "baseline_rate_forward": verdict.baseline_rate_forward,
            "baseline_n_forward": verdict.baseline_n_forward,
            "breadth": verdict.breadth,
            "ci_kind": "lift_wald_95",
            "status": verdict.status.value,
        },
    )


def append_forward_evidence(
    prereg: Preregistration,
    verdict: ForwardVerdict,
    *,
    evidence_path: Path,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    generated_at: str,
    data_start: str,
    data_end: str,
    budget: int = DEFAULT_FAMILY_BUDGET,
) -> int:
    """终态时写 evidence JSON 并追加台账；同 spec 已在台账则跳过（幂等），返回新增台账行。"""
    record = build_evidence_record(
        prereg, verdict, data_start=data_start, data_end=data_end
    )
    ledger = TrialLedger(ledger_path)
    if ledger.has_spec(record.spec_hash):
        return 0
    ledger.guard_new_attempt(record.spec_hash, record.family, budget=budget)
    save_evidence(
        evidence_path,
        EvidenceFile(
            generated_at=generated_at,
            data_start=data_start,
            data_end=data_end,
            config={
                "protocol": FORWARD_VERSION,
                "hypothesis_id": prereg.hypothesis_id,
                "spec_hash": prereg.spec_hash,
                "cell_id": prereg.cell_id,
                "frozen_at": prereg.frozen_at,
                "min_forward_n": prereg.min_forward_n,
                "min_breadth": prereg.min_breadth,
                "min_lift_ci_low": prereg.min_lift_ci_low,
            },
            records=(record,),
        ),
    )
    return ledger.append(
        [
            TrialRecord.from_evidence(
                record,
                recorded_at=generated_at,
                params={
                    "min_forward_n": float(prereg.min_forward_n),
                    "min_breadth": float(prereg.min_breadth),
                    "min_lift_ci_low": float(prereg.min_lift_ci_low),
                },
                note=f"{prereg.hypothesis_id} forward {verdict.status.value}",
            )
        ]
    )


# ---------------------------------------------------------------- 取值工具


def _str_field(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise TypeError(f"前向样本字段 {key} 必须是字符串")
    return value


def _int_field(data: Mapping[str, object], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"前向样本字段 {key} 必须是整数")
    return value


def _float_field(data: Mapping[str, object], key: str) -> float:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"前向样本字段 {key} 必须是数字")
    return float(value)


def _bool_field(data: Mapping[str, object], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise TypeError(f"前向样本字段 {key} 必须是布尔值")
    return value


def _epoch_iso(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, tz=UTC).isoformat()


def _frozen_at_epoch(frozen_at: str) -> int:
    moment = datetime.fromisoformat(frozen_at).replace(tzinfo=UTC)
    return int(moment.timestamp())


# ---------------------------------------------------------------- CLI


def _find_prereg(
    registry: Path, hypothesis_id: str
) -> Preregistration | None:
    for item in load_registry(registry):
        if item.hypothesis_id == hypothesis_id:
            return item
    return None


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="基率池预注册的前向采样与判据（base-rate-forward-v1）"
    )
    parser.add_argument("--hypothesis-id", default=DEFAULT_HYPOTHESIS_ID)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--kline-dir", type=Path, default=DEFAULT_KLINE_DIR)
    parser.add_argument("--samples", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_REVIEW_DIR)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE_DIR)
    args = parser.parse_args(argv)

    prereg = _find_prereg(Path(args.registry), str(args.hypothesis_id))
    if prereg is None:
        print(f"registry 中没有预注册：{args.hypothesis_id}")
        return 1
    target = parse_frozen_definition(prereg.cell.condition, prereg.cell.window)
    frozen_at = _frozen_at_epoch(prereg.frozen_at)
    interval = prereg.cell.interval
    slug = interval_slug(interval)
    kline_dir = Path(args.kline_dir)

    scans: list[SymbolScan] = []
    for symbol in FROZEN_SYMBOLS:
        path = kline_dir / f"{symbol}_{slug}.parquet"
        if not path.exists():
            print(f"[{symbol}] 缺 {path.name}，跳过")
            continue
        bars = pd.read_parquet(path)
        scans.append(
            scan_symbol_forward(
                symbol,
                interval,
                bars,
                target=target,
                frozen_at=frozen_at,
            )
        )
    if not scans:
        print("没有可扫描的 5m K 线")
        return 1

    samples_path = (
        Path(args.samples)
        if args.samples is not None
        else DEFAULT_FORWARD_DIR / f"base_rate_{prereg.hypothesis_id}.jsonl"
    )
    fresh = [sample for scan in scans for sample in scan.samples]
    added = append_samples(samples_path, fresh)
    samples = load_samples(samples_path)
    verdict = evaluate_forward(
        prereg,
        samples,
        symbol_group_stats={
            scan.symbol: (scan.group_observed, scan.group_up) for scan in scans
        },
    )

    now = datetime.now(tz=UTC).isoformat()
    data_end_epoch = max(scan.data_end for scan in scans)
    data_end = _epoch_iso(data_end_epoch)
    payload = report_payload(
        prereg,
        verdict,
        generated_at=now,
        samples_path=samples_path,
        data_end=data_end,
    )
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"BASE_RATE_FORWARD_{prereg.hypothesis_id}"
    _atomic_write(
        output_dir / f"{stem}.json",
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    _atomic_write(
        output_dir / f"{stem}.md",
        render_markdown(
            prereg,
            verdict,
            generated_at=now,
            samples_path=samples_path,
            data_end=data_end,
        ),
    )

    ledger_rows = 0
    if verdict.status is not ForwardStatus.PENDING:
        data_start = datetime.fromtimestamp(frozen_at, tz=UTC).isoformat()
        ledger_rows = append_forward_evidence(
            prereg,
            verdict,
            evidence_path=Path(args.evidence_dir)
            / f"base_rate_forward_{prereg.hypothesis_id}.json",
            ledger_path=Path(args.ledger),
            generated_at=now,
            data_start=data_start,
            data_end=data_end,
        )

    print(
        f"{prereg.hypothesis_id} 前向：status={verdict.status.value} n={verdict.n}"
        f"/{prereg.min_forward_n} 新增样本 {added}（总 {len(samples)}）"
        f" 数据末端 {data_end} 台账新增 {ledger_rows}"
    )
    if data_end_epoch < frozen_at:
        print(f"注意：本地 {interval} K 线末端早于冻结时刻 {prereg.frozen_at}，前向样本为 0 是预期结果")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
