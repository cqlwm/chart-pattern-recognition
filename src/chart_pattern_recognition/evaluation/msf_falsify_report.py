"""MSF 证伪 atlas：读 4h level 破位、条件化 27 格、写台账与报告。

预注册：`.memory/42-preregistration-msf-falsification-atlas.md`
（`msf-atlas-v1`，指纹 `ae46453ae062689e`）。本模块只执行冻结口径，
没有调参入口：格子、边界、屏障、成本、置换次数、SESOI 全部写死。

产物：`.data/trade-review/MSF_FALSIFY_ATLAS.md/.json`；
台账：`evidence/trials.jsonl`，`family=msf-falsify`，每格一行。
"""

from __future__ import annotations

import json
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.market_structure import (
    FactStatus,
    Structure,
    build_structures,
)
from ..analysis.structure_breakout import (
    StructureBreakEvent,
    detect_structure_breaks,
)
from ..core.atr import atr_series
from ..core.evidence_tier import EvidenceTier
from ..core.instruments import Market
from ..core.zigzag import ZigzagPivot, zigzag_indicator
from ..research.ledger import TrialLedger, TrialRecord
from ..research.stats import block_bootstrap_ci
from .corpus import spot_path
from .excess_r import (
    Frame,
    Plan,
    bar_seconds,
    controls,
    horizon_bars,
    simulate_plan,
)
from .msf_atlas import (
    ALPHA,
    CELLS,
    FAMILY,
    INTERVAL,
    MIN_N,
    SESOI,
    VERSION,
    CellRow,
    CellState,
    Fact,
    FactCell,
    Report,
    bias_code,
    degree_code,
    direction_code,
    distance_code,
    kind_code,
    latest_known_position,
    m_for_fdr,
    overlap_code,
    permutation_p,
    shape_code,
    since_code,
    verdict_for,
)
from .setup_registry import bh_adjust

__all__ = [
    "FAMILY",
    "SPEC_FINGERPRINT",
    "VERSION",
    "BaseEvent",
    "evaluate",
    "main",
    "render_markdown",
    "trial_records",
    "write_report",
]

SPEC_FINGERPRINT = "b971e65565016cef"
_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "LINKUSDT",
)
_PLAN = Plan(interval=INTERVAL)
_CONTROL_RATIO = 5
_N_PERM = 2000
_N_BOOT = 2000
_SEED = 20261209
_FAMILY_BUDGET = 40
_OUTPUT_DIR = Path(".data/trade-review")
_OUTPUT_STEM = "MSF_FALSIFY_ATLAS"
_TRIALS_PATH = Path("evidence/trials.jsonl")
_SESOI_LABEL = f"{SESOI:+.2f}R"


@dataclass(frozen=True, slots=True)
class BaseEvent:
    """一个 4h level 破位及其当时可见的 MSF 状态编码。"""

    symbol: str
    year: int
    time: int
    index: int
    direction: int
    codes: Mapping[Fact, float]
    r: float


@dataclass(frozen=True, slots=True)
class _CellStats:
    """FDR 之前的格子统计；state 由 BH 校正后统一判定。"""

    cell: FactCell
    n: int
    mean: float
    ci_low: float
    ci_high: float
    control_n: int
    control_mean: float
    excess: float
    excess_low: float
    excess_high: float
    base_n: int
    base_mean: float
    p_raw: float | None


def evaluate(*, ledger: TrialLedger | None = None) -> Report:
    """跑全部品种的 4h level 破位与 27 个格子。"""
    events: list[BaseEvent] = []
    frames: dict[str, Frame] = {}
    n_level_breaks = 0
    for symbol in _SYMBOLS:
        loaded = _load(symbol)
        if loaded is None:
            continue
        frame, pivots = loaded
        frames[symbol] = frame
        symbol_events, total = _events(symbol, frame, pivots)
        events.extend(symbol_events)
        n_level_breaks += total

    if not events:
        raise ValueError("没有任何带可见 MSF 状态的 4h level 破位；检查行情缓存")

    data_start = _iso(min(event.time for event in events))
    data_end = _iso(max(event.time for event in events))
    existing = (
        [
            record.spec_hash
            for record in ledger.records
            if record.family == FAMILY
        ]
        if ledger is not None
        else []
    )
    m = m_for_fdr([cell.spec_hash for cell in CELLS], existing)

    stats = tuple(_cell_stats(cell, events, frames) for cell in CELLS)
    adjusted = bh_adjust(
        {
            item.cell.cell_id: item.p_raw
            for item in stats
            if item.p_raw is not None
        },
        m=m,
    )
    rows: list[CellRow] = []
    for item in stats:
        p_adj = adjusted.get(item.cell.cell_id)
        state, reason = verdict_for(
            n=item.n,
            mean=item.mean,
            ci_low=item.ci_low,
            excess_low=item.excess_low,
            p_adj=p_adj,
        )
        rows.append(
            CellRow(
                cell=item.cell,
                n=item.n,
                mean=item.mean,
                ci_low=item.ci_low,
                ci_high=item.ci_high,
                control_n=item.control_n,
                control_mean=item.control_mean,
                excess=item.excess,
                excess_low=item.excess_low,
                excess_high=item.excess_high,
                base_n=item.base_n,
                base_mean=item.base_mean,
                p_raw=item.p_raw,
                p_adj=p_adj,
                state=state,
                reason=reason,
            )
        )
    return Report(
        rows=tuple(rows),
        n_events=len(events),
        n_symbols=len({event.symbol for event in events}),
        data_start=data_start,
        data_end=data_end,
        generated_at=datetime.now(UTC).isoformat(),
        n_level_breaks=n_level_breaks,
    )


def _events(
    symbol: str,
    frame: Frame,
    pivots: tuple[ZigzagPivot, ...],
) -> tuple[list[BaseEvent], int]:
    """只保留破位时已有可见确认结构的事件；返回事件与全部 level 破位数。"""
    structures = [
        structure
        for structure in build_structures(pivots, frame.atr)
        if structure.status is FactStatus.CONFIRMED
        and structure.known_at is not None
    ]
    structures.sort(key=lambda structure: _known_at(structure))
    known_ats = [_known_at(structure) for structure in structures]

    out: list[BaseEvent] = []
    total = 0
    for event in detect_structure_breaks(pivots, frame.close, frame.atr):
        total += 1
        value = simulate_plan(frame, event.index, event.direction, _PLAN)
        if value is None:
            continue
        position = latest_known_position(known_ats, event.index)
        if position is None:
            continue
        stamp = int(frame.times[event.index])
        out.append(
            BaseEvent(
                symbol=symbol,
                year=datetime.fromtimestamp(stamp, UTC).year,
                time=stamp,
                index=event.index,
                direction=event.direction,
                codes=_codes(event, structures[position]),
                r=value,
            )
        )
    return out, total


def _codes(
    event: StructureBreakEvent, state: Structure
) -> Mapping[Fact, float]:
    """把事件与可见状态压成 8 个数值代码。"""
    return {
        Fact.DIRECTION: direction_code(event.direction),
        Fact.KIND: kind_code(event.kind),
        Fact.BIAS: bias_code(state.bias),
        Fact.SHAPE: shape_code(state.shape),
        Fact.OVERLAP: overlap_code(
            state.overlap.ratio if state.overlap else None
        ),
        Fact.DEGREE: degree_code(state.legs[2].degree),
        Fact.BREAK_DISTANCE: distance_code(event.break_distance_atr),
        Fact.SINCE_CONFIRM: since_code(event.bars_since_confirm),
    }


def _cell_stats(
    cell: FactCell,
    events: Sequence[BaseEvent],
    frames: Mapping[str, Frame],
) -> _CellStats:
    selected = [
        event for event in events if cell.contains(event.codes[cell.fact])
    ]
    others = [
        event for event in events if not cell.contains(event.codes[cell.fact])
    ]
    n = len(selected)
    if n == 0:
        return _CellStats(
            cell=cell,
            n=0,
            mean=0.0,
            ci_low=0.0,
            ci_high=0.0,
            control_n=0,
            control_mean=0.0,
            excess=0.0,
            excess_low=0.0,
            excess_high=0.0,
            base_n=len(others),
            base_mean=_mean([event.r for event in others]),
            p_raw=None,
        )

    values = np.asarray([event.r for event in selected], dtype=np.float64)
    mean = float(values.mean())
    se = _se(values)
    low, high = block_bootstrap_ci(
        [(event.time, event.r) for event in selected],
        block_seconds=horizon_bars(INTERVAL) * bar_seconds(INTERVAL),
        n_boot=_N_BOOT,
        seed=_SEED,
    )
    control = _controls(selected, frames, cell.cell_id)
    control_mean = _mean(control.tolist())
    excess = mean - control_mean
    se_diff = float(np.sqrt(se**2 + _se(control) ** 2))
    return _CellStats(
        cell=cell,
        n=n,
        mean=mean,
        ci_low=low,
        ci_high=high,
        control_n=int(control.size),
        control_mean=control_mean,
        excess=excess,
        excess_low=excess - 1.96 * se_diff,
        excess_high=excess + 1.96 * se_diff,
        base_n=len(others),
        base_mean=_mean([event.r for event in others]),
        p_raw=(
            permutation_p(
                [event.r for event in events],
                [
                    cell.contains(event.codes[cell.fact])
                    for event in events
                ],
                [(event.symbol, event.year) for event in events],
                n_perm=_N_PERM,
                seed=_SEED,
            )
            if n >= MIN_N
            else None
        ),
    )


def _controls(
    selected: Sequence[BaseEvent],
    frames: Mapping[str, Frame],
    key: str,
) -> NDArray[np.float64]:
    parts: list[NDArray[np.float64]] = []
    by_symbol: dict[str, list[BaseEvent]] = {}
    for event in selected:
        by_symbol.setdefault(event.symbol, []).append(event)
    for symbol, subset in sorted(by_symbol.items()):
        frame = frames.get(symbol)
        if frame is None:
            continue
        entries = [
            (event.symbol, event.index, event.direction, event.time)
            for event in subset
        ]
        rng = np.random.default_rng(
            _SEED + zlib.crc32(f"{key}:{symbol}".encode())
        )
        values = controls(
            frame, entries, _PLAN, ratio=_CONTROL_RATIO, rng=rng
        )
        if values.size:
            parts.append(values)
    return (
        np.concatenate(parts)
        if parts
        else np.asarray([], dtype=np.float64)
    )


def trial_records(
    rows: Sequence[CellRow],
    *,
    data_start: str,
    data_end: str,
    recorded_at: str,
) -> tuple[TrialRecord, ...]:
    """每格一行台账；`SURVIVES` 也只是 C，不是候选。"""
    records: list[TrialRecord] = []
    for row in rows:
        records.append(
            TrialRecord(
                trial_id=TrialRecord.trial_id_for(
                    row.cell.spec_hash, data_end
                ),
                spec_hash=row.cell.spec_hash,
                hypothesis_id=row.cell.cell_id,
                family=FAMILY,
                version=VERSION,
                market=Market.SPOT,
                tier=_tier(row.state),
                n=row.n,
                mean=row.mean,
                ci_low=row.ci_low,
                ci_high=row.ci_high,
                p_adjusted=row.p_adj,
                data_start=data_start,
                data_end=data_end,
                recorded_at=recorded_at,
                params={
                    "low": row.cell.low,
                    "high": row.cell.high,
                    "stop_atr": 1.0,
                    "target_atr": 2.0,
                    "horizon_bars": 60.0,
                    "fee": 0.0014,
                    "control_ratio": 5.0,
                    "sesoi": SESOI,
                },
                note=(
                    f"{row.cell.fact.value}:{row.cell.label}; "
                    "exploratory; not a candidate"
                ),
            )
        )
    return tuple(records)


def render_markdown(report: Report) -> str:
    """渲染 atlas；先把规则与禁止写在前面，再看结果。"""
    lines = [
        "# MSF 证伪 atlas（4h level 破位）",
        "",
        "- 预注册：`.memory/42-preregistration-msf-falsification-atlas.md`",
        f"- 规则指纹：`{SPEC_FINGERPRINT}`",
        "- 基线事件：`structure_breakout.detect_structure_breaks` 的 4h level 破位",
        "- 样本：破位时至少有一个已确认 MSF 结构可见（`known_at < 破位根`）",
        "- 结果：1 ATR 止损 / 2 ATR 目标 / 60 根 / 14bp 往返",
        "- 对照：同方向随机 5 倍 + 同品种同年其余破位的层内置换",
        "- FDR：Benjamini-Hochberg，M 按台账 `msf-falsify` 的 distinct spec_hash",
        f"- 生成于 {report.generated_at}",
        "",
        "## 判据（每格独立，六条全过才 SURVIVES）",
        "",
        f"1. n ≥ {MIN_N}；2. 均值 > 0；3. 时间块 CI 下界 > 0；",
        "4. 相对随机对照的超额 CI 下界 > 0；",
        f"5. BH 校正后 p < {ALPHA}；6. 均值 ≥ {_SESOI_LABEL}（SESOI）。",
        "",
        "## 汇总",
        "",
        "| level 破位 | 可用 | 品种 | 格子 | SURVIVES | KILLED | INSUFFICIENT |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| {report.n_level_breaks} | {report.n_events} | "
            f"{report.n_symbols} | {len(report.rows)} | "
            f"{len(report.survivors)} | {report.killed} | "
            f"{report.insufficient} |"
        ),
        "",
    ]
    if report.survivors:
        lines.extend(
            [
                "## SURVIVES（线索，不是候选）",
                "",
                "| fact | 桶 | n | 均值 R | 95% CI | 超额 vs 随机 | p_adj |",
                "| --- | --- | ---: | ---: | --- | --- | ---: |",
            ]
        )
        for row in report.survivors:
            lines.append(
                f"| {row.cell.fact.value} | {row.cell.label} | {row.n} | "
                f"{row.mean:+.3f} | [{row.ci_low:+.3f},{row.ci_high:+.3f}] | "
                f"{row.excess:+.3f} "
                f"[{row.excess_low:+.3f},{row.excess_high:+.3f}] | "
                f"{_fmt_p(row.p_adj)} |"
            )
        lines.append("")
    else:
        lines.extend(
            [
                "## 结论",
                "",
                "**0 格 SURVIVES。** MSF 事实层在 4h level 破位上没有可观测的条件",
                "增量；按预注册关闭 `msf-falsify` family，不再枚举。",
                "",
            ]
        )
    lines.extend(
        [
            "## 全部格子",
            "",
            "| fact | 桶 | n | 均值 R | 95% CI | 对照 R | 超额 CI | 补集 R | p_raw | p_adj | 状态 |",
            "| --- | --- | ---: | ---: | --- | ---: | --- | ---: | ---: | ---: | --- |",
        ]
    )
    for row in report.rows:
        lines.append(
            f"| {row.cell.fact.value} | {row.cell.label} | {row.n} | "
            f"{row.mean:+.3f} | [{row.ci_low:+.3f},{row.ci_high:+.3f}] | "
            f"{row.control_mean:+.3f} | "
            f"[{row.excess_low:+.3f},{row.excess_high:+.3f}] | "
            f"{row.base_mean:+.3f} | {_fmt_p(row.p_raw)} | "
            f"{_fmt_p(row.p_adj)} | {row.state.value} |"
        )
    lines.extend(
        [
            "",
            "## 判读",
            "",
            "- 27 格共享同一批事件且互相嵌套；BH 在正相关下偏保守，但仍按 27 计。",
            "- `bias:rising`/`shape:rising` 与 `bias:falling`/`shape:falling` 是同一批",
            "  事件的两种标签（bias 由 shape 决定）；实际独立格 25 个，M 仍按 27 计，",
            "  只会更保守。",
            "- `direction:short` 的正号与 R-BOS-DIR-001 的已知空边同源，不是本轮新发现；",
            "  它的 p_adj 也未过。",
            "- 条件不是随机分配；p 值只回答“同层内是否不同”，不是因果。",
            "- 方向/kind 格子的补集会换方向；判定同时要求同方向随机对照的超额 CI。",
            "- 前向窗口重叠，有效样本小于 n；块 bootstrap 只部分校正。",
            "- spot、4h 单周期、无资金费；不得外推到永续或 1h。",
            "- 2026 已在样本内，不构成 OOS。",
            "",
            "## 禁止",
            "",
            "- 不得合并格子、改分桶边界或增删格子；",
            "- 不得按品种/年份剔除救活某格；",
            "- 不得把 SURVIVES 写成候选、edge 或策略；",
            "- 不得在 `msf-falsify` 之外补同一批格子绕过预算；",
            "- 不得调整 n_perm、seed、SESOI、块长或成本口径。",
        ]
    )
    return "\n".join(lines) + "\n"


def write_report(report: Report, directory: Path = _OUTPUT_DIR) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{_OUTPUT_STEM}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "preregistration": (
                    ".memory/42-preregistration-msf-falsification-atlas.md"
                ),
                "family": FAMILY,
                "version": VERSION,
                "spec_fingerprint": SPEC_FINGERPRINT,
                "generated_at": report.generated_at,
                "n_level_breaks": report.n_level_breaks,
                "n_events": report.n_events,
                "n_symbols": report.n_symbols,
                "data_start": report.data_start,
                "data_end": report.data_end,
                "summary": {
                    "survivors": len(report.survivors),
                    "killed": report.killed,
                    "insufficient": report.insufficient,
                },
                "rows": [
                    {
                        "fact": row.cell.fact.value,
                        "bucket": row.cell.label,
                        "spec_hash": row.cell.spec_hash,
                        "n": row.n,
                        "mean": row.mean,
                        "ci_block": [row.ci_low, row.ci_high],
                        "control_n": row.control_n,
                        "control_mean": row.control_mean,
                        "excess": row.excess,
                        "excess_ci": [row.excess_low, row.excess_high],
                        "base_n": row.base_n,
                        "base_mean": row.base_mean,
                        "p_raw": row.p_raw,
                        "p_adjusted": row.p_adj,
                        "state": row.state.value,
                        "reason": row.reason,
                    }
                    for row in report.rows
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def main() -> None:
    ledger = TrialLedger(_TRIALS_PATH)
    for cell in CELLS:
        ledger.guard_new_attempt(
            cell.spec_hash, FAMILY, budget=_FAMILY_BUDGET
        )
    report = evaluate(ledger=ledger)
    records = trial_records(
        report.rows,
        data_start=report.data_start,
        data_end=report.data_end,
        recorded_at=report.generated_at,
    )
    written = ledger.append(records)
    path = write_report(report)
    print(f"written: {path}")
    print(
        f"level_breaks {report.n_level_breaks} events {report.n_events} "
        f"symbols {report.n_symbols} cells {len(report.rows)} ledger+{written}"
    )
    for row in report.rows:
        print(
            f"{row.cell.cell_id:<28} n={row.n:<4} "
            f"mean{row.mean:+.3f} "
            f"CI[{row.ci_low:+.3f},{row.ci_high:+.3f}] "
            f"excess{row.excess:+.3f} "
            f"p_adj={_fmt_p(row.p_adj)} {row.state.value}"
        )


def _load(symbol: str) -> tuple[Frame, tuple[ZigzagPivot, ...]] | None:
    path = spot_path(symbol, INTERVAL)
    if not path.exists():
        return None
    raw = pd.read_parquet(path).reset_index(drop=True)
    if len(raw) < 500:
        return None
    high = raw["high"].to_numpy(dtype=np.float64)
    low = raw["low"].to_numpy(dtype=np.float64)
    close = raw["close"].to_numpy(dtype=np.float64)
    frame = Frame(
        times=raw["time"].to_numpy(dtype=np.int64),
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
    )
    zigzag = zigzag_indicator(raw, atr_multiple=1.0, period=8)
    return frame, tuple(zigzag.pivots)


def _known_at(structure: Structure) -> int:
    if structure.known_at is None:
        raise ValueError("已确认结构必须有 known_at")
    return structure.known_at


def _se(values: NDArray[np.float64]) -> float:
    if values.size <= 1:
        return 0.0
    return float(values.std(ddof=1) / np.sqrt(values.size))


def _mean(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def _tier(state: CellState) -> EvidenceTier:
    if state is CellState.SURVIVES:
        return EvidenceTier.C
    if state is CellState.KILLED:
        return EvidenceTier.REJECTED
    return EvidenceTier.INSUFFICIENT


def _iso(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def _fmt_p(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


if __name__ == "__main__":
    main()
