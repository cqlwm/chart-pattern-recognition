"""S3 出场规则对照：同一入场、同一行情，只改止盈止损（诊断，不是证据）。

用途是回答“2 ATR 目标 / 1 ATR 止损是不是太早太紧”，而不是产出 Tier 或交易信号：

- 入场价、入场根、区间边界全部由行情重算，和 `trade_review` 同一口径；
- 所有变体使用同一个最大持仓 horizon 与同一套“同根先止损”假设；
- 不写 `evidence/`、不追加台账、不改 `setup-v1`。

超过原 episode 段末的持仓也按 horizon 继续计算，因此结果只能用于机制对照，
不能当作 P2 证据。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path

import numpy as np
import pandas as pd

from ..analysis.range import DEFAULT_RANGE_SPEC
from ..research.episodes import DEFAULT_EPISODE_CONFIG, EpisodeConfig
from ..research.samples import SampleRecord, load_samples, sample_path
from .trade_review import (
    ReviewFrame,
    index_at_time,
    prepare_frame,
    range_at,
)

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_SAMPLE_PATH = Path("evidence/samples/S3_RANGE_BREAKOUT.jsonl")
_DEFAULT_MAX_BARS = 72
_STRUCT_BUFFER_ATR = DEFAULT_RANGE_SPEC.breakout_buffer_atr


class StopMode(StrEnum):
    """止损价来源。"""

    FIXED = "fixed"
    STRUCT = "struct"


@dataclass(frozen=True, slots=True)
class ExitVariant:
    """一个出场变体；只描述规则，不包含任何标的参数。

    Attributes
    ----------
    code : str
        变体名，也是报告主键。
    stop_mode : StopMode
        `fixed` = 入场价 ∓ N ATR；`struct` = 区间边界 ∓ 0.25 ATR。
    stop_atr : float
        固定止损距离。
    target_atr : float
        第一目标距离；`partial > 0` 时只平掉一部分。
    partial : float
        目标位平仓比例；0 表示全平。
    trail_atr : float | None
        目标达成后，剩余仓位按 N ATR 跟踪；None 表示不跟踪。
    close_invalidation : bool
        收盘回到区间内是否立即退出。
    max_risk_atr : float | None
        结构止损的风险上限；超过则跳过该样本。
    """

    code: str
    stop_mode: StopMode = StopMode.FIXED
    stop_atr: float = 1.0
    target_atr: float = 2.0
    partial: float = 0.0
    trail_atr: float | None = None
    close_invalidation: bool = False
    max_risk_atr: float | None = None

    def __post_init__(self) -> None:
        if not self.code:
            raise ValueError("code 不能为空")
        if self.stop_atr <= 0.0:
            raise ValueError("stop_atr 必须为正")
        if self.target_atr <= 0.0:
            raise ValueError("target_atr 必须为正")
        if not 0.0 <= self.partial < 1.0:
            raise ValueError("partial 必须落在 [0, 1)")
        if self.partial > 0.0 and self.trail_atr is None:
            raise ValueError("部分止盈必须同时给出 trail_atr")
        if self.trail_atr is not None and self.trail_atr <= 0.0:
            raise ValueError("trail_atr 必须为正")
        if self.max_risk_atr is not None and self.max_risk_atr <= 0.0:
            raise ValueError("max_risk_atr 必须为正")


DEFAULT_VARIANTS: tuple[ExitVariant, ...] = (
    ExitVariant("fixed_1_2"),
    ExitVariant("fixed_1p5_2", stop_atr=1.5),
    ExitVariant("fixed_1_3", target_atr=3.0),
    ExitVariant("fixed_1p5_3", stop_atr=1.5, target_atr=3.0),
    ExitVariant("fixed_1_2_reentry", close_invalidation=True),
    ExitVariant(
        "fixed_1p5_partial_trail",
        stop_atr=1.5,
        partial=0.5,
        trail_atr=1.0,
    ),
    ExitVariant("struct_2", stop_mode=StopMode.STRUCT),
    ExitVariant("struct_cap1p5_2", stop_mode=StopMode.STRUCT, max_risk_atr=1.5),
    ExitVariant(
        "struct_cap1p5_partial_trail",
        stop_mode=StopMode.STRUCT,
        max_risk_atr=1.5,
        partial=0.5,
        trail_atr=1.0,
    ),
)


@dataclass(frozen=True, slots=True)
class SampleInput:
    """一笔样本的入场事实；不同变体共用，保证“只改出场”。"""

    record: SampleRecord
    entry_index: int
    entry: float
    atr: float
    range_high: float | None
    range_low: float | None
    frame: ReviewFrame


@dataclass(frozen=True, slots=True)
class VariantTrade:
    """一个样本 × 一个变体的结果。"""

    sample_id: str
    variant: str
    traded: bool
    skip_reason: str | None
    exit_reason: str | None
    r_gross: float
    r_net: float
    bars_held: int
    risk_atr: float | None
    tp1_hit: bool
    exit_price: float | None


@dataclass(frozen=True, slots=True)
class VariantSummary:
    """一个变体的聚合结果。"""

    variant: str
    traded: int
    skipped: int
    mean_r: float | None
    median_r: float | None
    win_rate: float | None
    total_r: float | None
    mean_bars: float | None
    mean_risk_atr: float | None
    stops: int
    targets: int
    timeouts: int
    trails: int
    reentries: int
    best_r: float | None
    worst_r: float | None


@dataclass(frozen=True, slots=True)
class ExitStudy:
    """全部样本 × 全部变体。"""

    trades: tuple[VariantTrade, ...]
    summaries: tuple[VariantSummary, ...]
    variants: tuple[ExitVariant, ...]
    samples: tuple[str, ...]
    max_bars: int


def build_sample_input(
    record: SampleRecord,
    frame: ReviewFrame,
) -> SampleInput:
    """按触发时间定位入场根，并重算入场价、ATR 与区间。"""
    index = index_at_time(frame, record.trigger_time)
    entry = float(frame.bars["close"].to_numpy(dtype=np.float64)[index])
    atr = float(frame.atr[index])
    if not isfinite(atr) or atr <= 0.0:
        raise ValueError(f"{record.sample_id} 在入场根的 ATR 非正或非有限")
    context = range_at(frame, index)
    return SampleInput(
        record=record,
        entry_index=index,
        entry=entry,
        atr=atr,
        range_high=None if context is None else context.high,
        range_low=None if context is None else context.low,
        frame=frame,
    )


def simulate(
    sample: SampleInput,
    variant: ExitVariant,
    *,
    max_bars: int = _DEFAULT_MAX_BARS,
    config: EpisodeConfig = DEFAULT_EPISODE_CONFIG,
) -> VariantTrade:
    """按变体逐根模拟；同一根同时触及止损与目标时按止损。

    R 以入场 ATR 为单位，与 `Episode` 口径一致；成本按一次完整往返计。
    """
    if max_bars <= 0:
        raise ValueError("max_bars 必须为正")
    direction = sample.record.direction
    entry = sample.entry
    atr = sample.atr
    stop = _initial_stop(sample, variant)
    if stop is None:
        return _skipped(sample, variant, "no_range")
    risk = direction * (entry - stop) / atr
    if risk <= 0.0:
        return _skipped(sample, variant, "invalid_stop")
    if variant.max_risk_atr is not None and risk > variant.max_risk_atr:
        return _skipped(sample, variant, "risk_above_cap")

    target = entry + direction * variant.target_atr * atr
    high = sample.frame.bars["high"].to_numpy(dtype=np.float64)
    low = sample.frame.bars["low"].to_numpy(dtype=np.float64)
    close = sample.frame.bars["close"].to_numpy(dtype=np.float64)
    count = len(sample.frame.bars)

    current_stop = stop
    remaining = 1.0
    realized = 0.0
    tp1_hit = False
    exit_reason = "timeout"
    exit_price: float | None = None
    bars_held = 0

    for offset in range(1, max_bars + 1):
        index = sample.entry_index + offset
        if index >= count:
            bars_held = offset - 1
            exit_reason = "data_end"
            exit_price = float(close[count - 1])
            realized += (
                remaining * direction * (exit_price - entry) / atr
            )
            break
        bars_held = offset

        stop_hit = (
            float(low[index]) <= current_stop
            if direction > 0
            else float(high[index]) >= current_stop
        )
        if stop_hit:
            realized += remaining * direction * (current_stop - entry) / atr
            exit_price = current_stop
            if tp1_hit:
                exit_reason = "trail" if current_stop != stop else "partial_stop"
            else:
                exit_reason = "stop"
            break

        if not tp1_hit:
            target_hit = (
                float(high[index]) >= target
                if direction > 0
                else float(low[index]) <= target
            )
            if target_hit:
                if variant.partial > 0.0:
                    realized += (
                        variant.partial * direction * (target - entry) / atr
                    )
                    remaining -= variant.partial
                    tp1_hit = True
                    current_stop = (
                        max(current_stop, entry)
                        if direction > 0
                        else min(current_stop, entry)
                    )
                else:
                    realized += direction * (target - entry) / atr
                    remaining = 0.0
                    exit_reason = "target"
                    exit_price = target
                    break

        if sample.range_high is not None and sample.range_low is not None:
            boundary = (
                sample.range_high if direction > 0 else sample.range_low
            )
            back_inside = (
                float(close[index]) < boundary
                if direction > 0
                else float(close[index]) > boundary
            )
            if variant.close_invalidation and back_inside:
                realized += (
                    remaining * direction * (float(close[index]) - entry) / atr
                )
                exit_reason = "reentry"
                exit_price = float(close[index])
                break

        if tp1_hit and variant.trail_atr is not None:
            if direction > 0:
                candidate = min(
                    float(high[index]) - variant.trail_atr * atr,
                    float(close[index]),
                )
                current_stop = max(current_stop, candidate)
            else:
                candidate = max(
                    float(low[index]) + variant.trail_atr * atr,
                    float(close[index]),
                )
                current_stop = min(current_stop, candidate)

        if offset == max_bars:
            realized += (
                remaining * direction * (float(close[index]) - entry) / atr
            )
            exit_reason = "partial_timeout" if tp1_hit else "timeout"
            exit_price = float(close[index])
            break

    cost = entry * (
        2.0 * config.fee + 2.0 * config.slippage
    ) / atr
    return VariantTrade(
        sample_id=sample.record.sample_id,
        variant=variant.code,
        traded=True,
        skip_reason=None,
        exit_reason=exit_reason,
        r_gross=realized,
        r_net=realized - cost,
        bars_held=bars_held,
        risk_atr=risk,
        tp1_hit=tp1_hit,
        exit_price=exit_price,
    )


def run_study(
    samples: Sequence[SampleInput],
    variants: Sequence[ExitVariant] = DEFAULT_VARIANTS,
    *,
    max_bars: int = _DEFAULT_MAX_BARS,
) -> ExitStudy:
    """对每个样本跑全部变体；变体顺序即报告列顺序。"""
    trades: list[VariantTrade] = []
    for sample in samples:
        for variant in variants:
            trades.append(simulate(sample, variant, max_bars=max_bars))
    return ExitStudy(
        trades=tuple(trades),
        summaries=tuple(_summarize(variant, trades) for variant in variants),
        variants=tuple(variants),
        samples=tuple(sample.record.sample_id for sample in samples),
        max_bars=max_bars,
    )


def render_markdown(
    study: ExitStudy,
    *,
    hypothesis_id: str,
    generated_at: str,
    source: str,
) -> str:
    """渲染对照报告；同一输入逐字节一致。"""
    lines: list[str] = [
        f"# {hypothesis_id} 出场规则对照（诊断）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 样本来源：`{source}`（{len(study.samples)} 笔）",
        f"- 最大持仓：{study.max_bars} 根；超过原段末仍继续计算",
        (
            f"- 成本：单边 {DEFAULT_EPISODE_CONFIG.fee:.4%} 手续费 + "
            f"{DEFAULT_EPISODE_CONFIG.slippage:.4%} 滑点"
        ),
        "",
        "> 同一入场、同一行情，只改出场；结果只用于机制对照，不是 P2 证据。",
        "> 同一根同时触及止损与目标时按止损（保守）。",
        "",
        "## 汇总",
        "",
        "| 变体 | 交易/跳过 | 均值 R | 中位 R | 胜率 | 合计 R | 平均根数 | 平均风险 ATR | 止损 | 目标 | 超时 | 跟踪 | 收回 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for summary in study.summaries:
        lines.append(
            f"| `{summary.variant}` | {summary.traded}/{summary.skipped} | "
            f"{_signed(summary.mean_r)} | {_signed(summary.median_r)} | "
            f"{_percent(summary.win_rate)} | {_signed(summary.total_r)} | "
            f"{_number(summary.mean_bars)} | {_number(summary.mean_risk_atr)} | "
            f"{summary.stops} | {summary.targets} | {summary.timeouts} | "
            f"{summary.trails} | {summary.reentries} |"
        )

    lines.extend(["", "## 逐笔 R", ""])
    header = "| 样本 | " + " | ".join(
        f"`{variant.code}`" for variant in study.variants
    ) + " |"
    divider = "| --- | " + " | ".join("---" for _ in study.variants) + " |"
    lines.extend([header, divider])
    by_sample: dict[str, list[VariantTrade]] = {}
    for trade in study.trades:
        by_sample.setdefault(trade.sample_id, []).append(trade)
    for sample_id in study.samples:
        cells: list[str] = []
        for variant in study.variants:
            trade = next(
                item
                for item in by_sample[sample_id]
                if item.variant == variant.code
            )
            cells.append(_signed(trade.r_net) if trade.traded else "—")
        lines.append(f"| `{sample_id}` | " + " | ".join(cells) + " |")

    lines.extend(["", "## 读法", ""])
    lines.extend(_reading_notes(study))
    return "\n".join(lines) + "\n"


def payload_to_dict(
    study: ExitStudy,
    *,
    hypothesis_id: str,
    generated_at: str,
    source: str,
) -> dict[str, object]:
    """整份对照的 JSON 载荷。"""
    return {
        "hypothesis_id": hypothesis_id,
        "generated_at": generated_at,
        "source": source,
        "max_bars": study.max_bars,
        "variants": [
            {
                "code": variant.code,
                "stop_mode": variant.stop_mode.value,
                "stop_atr": variant.stop_atr,
                "target_atr": variant.target_atr,
                "partial": variant.partial,
                "trail_atr": variant.trail_atr,
                "close_invalidation": variant.close_invalidation,
                "max_risk_atr": variant.max_risk_atr,
            }
            for variant in study.variants
        ],
        "summary": [
            {
                "variant": summary.variant,
                "traded": summary.traded,
                "skipped": summary.skipped,
                "mean_r": summary.mean_r,
                "median_r": summary.median_r,
                "win_rate": summary.win_rate,
                "total_r": summary.total_r,
                "mean_bars": summary.mean_bars,
                "mean_risk_atr": summary.mean_risk_atr,
                "stops": summary.stops,
                "targets": summary.targets,
                "timeouts": summary.timeouts,
                "trails": summary.trails,
                "reentries": summary.reentries,
                "best_r": summary.best_r,
                "worst_r": summary.worst_r,
            }
            for summary in study.summaries
        ],
        "trades": [
            {
                "sample_id": trade.sample_id,
                "variant": trade.variant,
                "traded": trade.traded,
                "skip_reason": trade.skip_reason,
                "exit_reason": trade.exit_reason,
                "r_gross": trade.r_gross,
                "r_net": trade.r_net,
                "bars_held": trade.bars_held,
                "risk_atr": trade.risk_atr,
                "tp1_hit": trade.tp1_hit,
                "exit_price": trade.exit_price,
            }
            for trade in study.trades
        ],
    }


def write_study(
    directory: Path,
    hypothesis_id: str,
    markdown: str,
    payload: Mapping[str, object],
) -> tuple[Path, Path]:
    """整体覆写 `{slug}_exit_variants.md/.json`；重跑幂等。"""
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{sample_path(directory, hypothesis_id).stem}_exit_variants"
    markdown_path = directory / f"{stem}.md"
    json_path = directory / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return markdown_path, json_path


def main(argv: Sequence[str] | None = None) -> None:
    """CLI：读样本 → 同入场跑多套出场 → 打印并写 `.data/trade-review/`。"""
    parser = argparse.ArgumentParser(description="S3 出场规则对照（诊断）")
    parser.add_argument("--samples", type=Path, default=_SAMPLE_PATH)
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--hypothesis", default="S3_RANGE_BREAKOUT")
    parser.add_argument("--max-bars", type=int, default=_DEFAULT_MAX_BARS)
    args = parser.parse_args(argv)

    records = load_samples(args.samples)
    frames: dict[tuple[str, str], ReviewFrame] = {}
    samples: list[SampleInput] = []
    for record in records:
        key = (record.symbol, record.interval)
        frame = frames.get(key)
        if frame is None:
            path = args.data_dir / f"{record.symbol}_{record.interval}.parquet"
            if not path.exists():
                raise FileNotFoundError(f"缺少行情缓存：{path}")
            frame = prepare_frame(
                pd.read_parquet(path).reset_index(drop=True),
                record.interval,
            )
            frames[key] = frame
        samples.append(build_sample_input(record, frame))

    study = run_study(samples, max_bars=args.max_bars)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    source = str(args.samples)
    markdown = render_markdown(
        study,
        hypothesis_id=args.hypothesis,
        generated_at=generated_at,
        source=source,
    )
    payload = payload_to_dict(
        study,
        hypothesis_id=args.hypothesis,
        generated_at=generated_at,
        source=source,
    )
    markdown_path, json_path = write_study(
        args.output_dir, args.hypothesis, markdown, payload
    )
    print(markdown)
    print(f"出场对照已写入 {markdown_path} 与 {json_path}")


def _initial_stop(
    sample: SampleInput,
    variant: ExitVariant,
) -> float | None:
    direction = sample.record.direction
    if variant.stop_mode is StopMode.FIXED:
        return sample.entry - direction * variant.stop_atr * sample.atr
    if sample.range_high is None or sample.range_low is None:
        return None
    boundary = sample.range_high if direction > 0 else sample.range_low
    return boundary - direction * _STRUCT_BUFFER_ATR * sample.atr


def _skipped(
    sample: SampleInput,
    variant: ExitVariant,
    reason: str,
) -> VariantTrade:
    return VariantTrade(
        sample_id=sample.record.sample_id,
        variant=variant.code,
        traded=False,
        skip_reason=reason,
        exit_reason=None,
        r_gross=0.0,
        r_net=0.0,
        bars_held=0,
        risk_atr=None,
        tp1_hit=False,
        exit_price=None,
    )


def _summarize(
    variant: ExitVariant,
    trades: Sequence[VariantTrade],
) -> VariantSummary:
    selected = [trade for trade in trades if trade.variant == variant.code]
    traded = [trade for trade in selected if trade.traded]
    values = [trade.r_net for trade in traded]
    risks = [trade.risk_atr for trade in traded if trade.risk_atr is not None]
    bars = [float(trade.bars_held) for trade in traded]
    return VariantSummary(
        variant=variant.code,
        traded=len(traded),
        skipped=len(selected) - len(traded),
        mean_r=float(np.mean(values)) if values else None,
        median_r=float(np.median(values)) if values else None,
        win_rate=(
            float(np.count_nonzero(np.asarray(values) > 0.0)) / len(values)
            if values
            else None
        ),
        total_r=float(np.sum(values)) if values else None,
        mean_bars=float(np.mean(bars)) if bars else None,
        mean_risk_atr=float(np.mean(risks)) if risks else None,
        stops=sum(
            1
            for trade in traded
            if trade.exit_reason in ("stop", "partial_stop")
        ),
        targets=sum(1 for trade in traded if trade.exit_reason == "target"),
        timeouts=sum(
            1
            for trade in traded
            if trade.exit_reason in ("timeout", "partial_timeout", "data_end")
        ),
        trails=sum(1 for trade in traded if trade.exit_reason == "trail"),
        reentries=sum(1 for trade in traded if trade.exit_reason == "reentry"),
        best_r=max(values) if values else None,
        worst_r=min(values) if values else None,
    )


def _reading_notes(study: ExitStudy) -> list[str]:
    baseline = next(
        (item for item in study.summaries if item.variant == "fixed_1_2"),
        None,
    )
    notes = [
        (
            "`fixed_1_2` 是当前 `setup-v1` 口径（1 ATR 止损 / 2 ATR 目标），"
            "它的均值应与样本的 `r_net` 一致；不一致说明入场价或成本口径漂移。"
        ),
        (
            "`fixed_1p5_2` 只改变亏损幅度，不会提高盈利单的 R；它救回的是"
            "“止损后回头”的单子，同时放大“止损正确”的单子。"
        ),
        "`fixed_1_3` 检验“单纯加宽固定止盈”；若均值下降，说明右尾必须用部分止盈 + 跟踪承接。",
        (
            "`fixed_1p5_partial_trail` 是“宽止损 + 半仓 2 ATR + 余仓 1 ATR 跟踪”，"
            "用于判断右尾是否足以补偿更宽的初始风险。"
        ),
        (
            "`fixed_1p5_3` 对应 episode 口径下均值最高的简单组合；它与 "
            "`fixed_1p5_2` 的取舍是“均值 / 右尾”对“胜率 / 中位数”。"
        ),
        "`fixed_1_2_reentry` 只增加“收盘收回区间即退出”，用于检验失效退出的价值。",
        (
            "`struct_*` 把止损放到区间边界外 0.25 ATR；`cap1p5` 跳过风险超过 1.5 ATR "
            "的追突破单，因此交易数会少于样本数。"
        ),
        (
            "`struct_cap1p5_partial_trail` 在 2 ATR 平一半、余仓 1 ATR 跟踪，"
            "用于检验“右尾是否足以补偿回撤与超时”。"
        ),
    ]
    if baseline is not None and baseline.mean_r is not None:
        notes.append(
            f"基线 `fixed_1_2`：{baseline.traded} 笔，均值 "
            f"{baseline.mean_r:+.3f}R，合计 {baseline.total_r:+.3f}R。"
        )
    return notes


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _number(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
