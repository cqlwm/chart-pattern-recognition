"""S3 + 形态共振：诊断报告（不是证据）。

定义：一个 S3 样本在触发根同时满足

- 存在 `status=confirmed` 的形态；
- 形态方向与 S3 方向一致；
- `confirmed_at_index` 落在触发根或之前 `max_age_bars` 根内；
- `score >= min_score`；
- `end_index <= trigger_index`。

本模块只读 `evidence/samples/S3_RANGE_BREAKOUT.jsonl` 与 `.data/*.parquet`，
写 `.data/trade-review/S3_PATTERN_CONFLUENCE.md/.json`。不写 `evidence/`、
不追加台账、不改变 Tier；n < 30 时明确标 `INSUFFICIENT`。
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.patterns import (
    PatternDirection,
    PatternKind,
    PatternMatch,
    PatternStatus,
    detect_patterns,
)
from ..research.samples import SampleRecord, load_samples, sample_path
from .trade_review import (
    ReviewFrame,
    index_at_time,
    prepare_frame,
)

_DATA_DIR = Path(".data")
_OUTPUT_DIR = Path(".data/trade-review")
_SAMPLE_PATH = Path("evidence/samples/S3_RANGE_BREAKOUT.jsonl")
_MIN_SAMPLES = 30


class ConfluenceStatus(StrEnum):
    """共振诊断的结论；不进入证据 Tier。"""

    INSUFFICIENT = "INSUFFICIENT"
    DESCRIPTIVE = "DESCRIPTIVE"


@dataclass(frozen=True, slots=True)
class ConfluenceSpec:
    """共振条件；预注册后不得原地调参。

    Attributes
    ----------
    max_age_bars : int
        形态确认根距 S3 触发根的最大根数；0 表示必须同根。
    min_score : float
        形态最低分。
    kinds : frozenset[PatternKind] | None
        允许的形态种类；None 表示全部有方向含义的形态。
    """

    version: str = "s3-confluence-v1"
    max_age_bars: int = 0
    min_score: float = 0.5
    kinds: frozenset[PatternKind] | None = None

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("version 不能为空")
        if self.max_age_bars < 0:
            raise ValueError("max_age_bars 不能为负")
        if not 0.0 <= self.min_score <= 1.0:
            raise ValueError("min_score 必须在 [0, 1]")


DEFAULT_CONFLUENCE_SPEC = ConfluenceSpec()


@dataclass(frozen=True, slots=True)
class ConfluenceSample:
    """一个 S3 样本及其命中的共振形态。"""

    record: SampleRecord
    entry_index: int
    patterns: tuple[PatternMatch, ...]


@dataclass(frozen=True, slots=True)
class ConfluenceSummary:
    """共振子集与全量 S3 的对比。"""

    opportunities: int
    matched: int
    mean_r: float | None
    median_r: float | None
    win_rate: float | None
    train_mean: float | None
    holdout_mean: float | None
    baseline_mean: float | None
    baseline_median: float | None
    baseline_win_rate: float | None
    lift: float | None
    kind_counts: Mapping[str, int]
    status: ConfluenceStatus
    status_reason: str


def find_confluence(
    record: SampleRecord,
    patterns: Sequence[PatternMatch],
    *,
    trigger_index: int,
    spec: ConfluenceSpec = DEFAULT_CONFLUENCE_SPEC,
) -> tuple[PatternMatch, ...]:
    """返回触发根可见的同向共振形态；按分数降序、确认根升序。"""
    expected = (
        PatternDirection.BULLISH
        if record.direction > 0
        else PatternDirection.BEARISH
    )
    matched: dict[str, PatternMatch] = {}
    for pattern in patterns:
        if pattern.status is not PatternStatus.CONFIRMED:
            continue
        if pattern.direction is not expected:
            continue
        if spec.kinds is not None and pattern.kind not in spec.kinds:
            continue
        confirmed = pattern.confirmed_at_index
        if confirmed is None or confirmed > trigger_index:
            continue
        if pattern.end_index > trigger_index:
            continue
        if trigger_index - confirmed > spec.max_age_bars:
            continue
        if pattern.score < spec.min_score:
            continue
        matched.setdefault(pattern.id, pattern)
    return tuple(
        sorted(
            matched.values(),
            key=lambda item: (
                -item.score,
                item.confirmed_at_index
                if item.confirmed_at_index is not None
                else trigger_index,
                item.id,
            ),
        )
    )


def build_samples(
    records: Sequence[SampleRecord],
    frames: Mapping[tuple[str, str], ReviewFrame],
    *,
    spec: ConfluenceSpec = DEFAULT_CONFLUENCE_SPEC,
) -> tuple[ConfluenceSample, ...]:
    """对每个 S3 样本做共振判定；形态检测按 symbol×interval 缓存。"""
    pattern_cache: dict[tuple[str, str], tuple[PatternMatch, ...]] = {}
    samples: list[ConfluenceSample] = []
    for record in records:
        key = (record.symbol, record.interval)
        frame = frames[key]
        if key not in pattern_cache:
            close = frame.bars["close"].to_numpy(dtype=np.float64)
            pattern_cache[key] = tuple(
                detect_patterns(
                    frame.pivots,
                    frame.atr,
                    close,
                    settled_index=len(frame.bars) - 2,
                )
            )
        trigger_index = index_at_time(frame, record.trigger_time)
        samples.append(
            ConfluenceSample(
                record=record,
                entry_index=trigger_index,
                patterns=find_confluence(
                    record,
                    pattern_cache[key],
                    trigger_index=trigger_index,
                    spec=spec,
                ),
            )
        )
    return tuple(samples)


def summarize(
    samples: Sequence[ConfluenceSample],
    *,
    min_samples: int = _MIN_SAMPLES,
) -> ConfluenceSummary:
    """统计共振子集，并与全部 S3 样本比较；不做显著性判定。"""
    matched = [sample for sample in samples if sample.patterns]
    values = [
        sample.record.r_net
        for sample in matched
        if sample.record.r_net is not None
    ]
    baseline = [
        sample.record.r_net
        for sample in samples
        if sample.record.r_net is not None
    ]
    ordered = sorted(matched, key=lambda item: item.record.trigger_time)
    train, holdout = _split(ordered)
    kind_counts = Counter(
        sample.patterns[0].kind.value for sample in matched
    )
    status = (
        ConfluenceStatus.DESCRIPTIVE
        if len(values) >= min_samples
        else ConfluenceStatus.INSUFFICIENT
    )
    reason = (
        f"n={len(values)} >= {min_samples}"
        if status is ConfluenceStatus.DESCRIPTIVE
        else f"n={len(values)} < {min_samples}，只报样本不足"
    )
    return ConfluenceSummary(
        opportunities=len(samples),
        matched=len(matched),
        mean_r=_mean(values),
        median_r=_median(values),
        win_rate=_win_rate(values),
        train_mean=_mean(train),
        holdout_mean=_mean(holdout),
        baseline_mean=_mean(baseline),
        baseline_median=_median(baseline),
        baseline_win_rate=_win_rate(baseline),
        lift=(
            None
            if not values or not baseline
            else float(np.mean(values) - np.mean(baseline))
        ),
        kind_counts=dict(kind_counts),
        status=status,
        status_reason=reason,
    )


def render_markdown(
    samples: Sequence[ConfluenceSample],
    summary: ConfluenceSummary,
    *,
    hypothesis_id: str,
    generated_at: str,
    source: str,
    spec: ConfluenceSpec = DEFAULT_CONFLUENCE_SPEC,
) -> str:
    """渲染诊断报告；同一输入逐字节一致。"""
    lines: list[str] = [
        f"# {hypothesis_id} + 形态共振（诊断）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 样本来源：`{source}`（{summary.opportunities} 笔 S3）",
        (
            f"- 条件：同向已确认形态；确认根 ≤ 触发根 + {spec.max_age_bars} 根；"
            f"score ≥ {spec.min_score:.2f}；形态末点 ≤ 触发根"
        ),
        f"- 结论：`{summary.status.value}` — {summary.status_reason}",
        "",
        "> 本报告不写 `evidence/`、不追加台账、不改变 Tier；n < 30 不能当结论。",
        "",
        "## 汇总",
        "",
        "| 指标 | 全部 S3 | 共振子集 |",
        "| --- | --- | --- |",
        f"| 样本 | {summary.opportunities} | {summary.matched} |",
        f"| 均值 R | {_signed(summary.baseline_mean)} | {_signed(summary.mean_r)} |",
        f"| 中位 R | {_signed(summary.baseline_median)} | {_signed(summary.median_r)} |",
        f"| 胜率 | {_percent(summary.baseline_win_rate)} | {_percent(summary.win_rate)} |",
        f"| train 均值 | — | {_signed(summary.train_mean)} |",
        f"| holdout 均值 | — | {_signed(summary.holdout_mean)} |",
        f"| lift（vs 全部 S3） | — | {_signed(summary.lift)} |",
        "",
        "## 形态分布",
        "",
    ]
    if summary.kind_counts:
        lines.extend(
            f"- `{kind}`：{count} 笔"
            for kind, count in sorted(summary.kind_counts.items())
        )
    else:
        lines.append("- 无共振样本")

    lines.extend(["", "## 共振样本", ""])
    lines.extend(
        [
            "| 样本 | 时间 | 方向 | R | 形态（score） |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for sample in sorted(
        (item for item in samples if item.patterns),
        key=lambda item: item.record.trigger_time,
    ):
        record = sample.record
        kinds = "、".join(
            f"{pattern.kind.value}({pattern.score:.3f})"
            for pattern in sample.patterns
        )
        lines.append(
            f"| `{record.sample_id}` | {_utc(record.trigger_time)} | "
            f"{'多' if record.direction > 0 else '空'} | "
            f"{_signed(record.r_net)} | {kinds} |"
        )

    lines.extend(["", "## 读法", ""])
    lines.extend(_reading_notes(summary))
    return "\n".join(lines) + "\n"


def payload_to_dict(
    samples: Sequence[ConfluenceSample],
    summary: ConfluenceSummary,
    *,
    hypothesis_id: str,
    generated_at: str,
    source: str,
    spec: ConfluenceSpec = DEFAULT_CONFLUENCE_SPEC,
) -> dict[str, object]:
    """稳定 JSON 载荷。"""
    return {
        "hypothesis_id": hypothesis_id,
        "generated_at": generated_at,
        "source": source,
        "spec": {
            "version": spec.version,
            "max_age_bars": spec.max_age_bars,
            "min_score": spec.min_score,
            "kinds": (
                None
                if spec.kinds is None
                else sorted(kind.value for kind in spec.kinds)
            ),
        },
        "summary": {
            "opportunities": summary.opportunities,
            "matched": summary.matched,
            "mean_r": summary.mean_r,
            "median_r": summary.median_r,
            "win_rate": summary.win_rate,
            "train_mean": summary.train_mean,
            "holdout_mean": summary.holdout_mean,
            "baseline_mean": summary.baseline_mean,
            "baseline_median": summary.baseline_median,
            "baseline_win_rate": summary.baseline_win_rate,
            "lift": summary.lift,
            "kind_counts": dict(summary.kind_counts),
            "status": summary.status.value,
            "status_reason": summary.status_reason,
        },
        "samples": [
            {
                "sample_id": sample.record.sample_id,
                "trigger_time": sample.record.trigger_time,
                "direction": sample.record.direction,
                "r_net": sample.record.r_net,
                "patterns": [
                    {
                        "id": pattern.id,
                        "kind": pattern.kind.value,
                        "direction": pattern.direction.value,
                        "score": pattern.score,
                        "confirmed_at_index": pattern.confirmed_at_index,
                    }
                    for pattern in sample.patterns
                ],
            }
            for sample in samples
        ],
    }


def write_report(
    directory: Path,
    hypothesis_id: str,
    markdown: str,
    payload: Mapping[str, object],
) -> tuple[Path, Path]:
    """整体覆写 `{slug}_pattern_confluence.md/.json`；重跑幂等。"""
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{sample_path(directory, hypothesis_id).stem}_pattern_confluence"
    markdown_path = directory / f"{stem}.md"
    json_path = directory / f"{stem}.json"
    _atomic_write(markdown_path, markdown)
    _atomic_write(
        json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return markdown_path, json_path


def main(argv: Sequence[str] | None = None) -> None:
    """CLI：S3 样本 → 形态共振 → 打印并写 `.data/trade-review/`。"""
    parser = argparse.ArgumentParser(description="S3 + 形态共振（诊断）")
    parser.add_argument("--samples", type=Path, default=_SAMPLE_PATH)
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    parser.add_argument("--hypothesis", default="S3_RANGE_BREAKOUT")
    parser.add_argument("--max-age", type=int, default=0)
    parser.add_argument("--min-score", type=float, default=0.5)
    args = parser.parse_args(argv)

    records = load_samples(args.samples)
    frames: dict[tuple[str, str], ReviewFrame] = {}
    for record in records:
        key = (record.symbol, record.interval)
        if key in frames:
            continue
        path = args.data_dir / f"{record.symbol}_{record.interval}.parquet"
        if not path.exists():
            raise FileNotFoundError(f"缺少行情缓存：{path}")
        frames[key] = prepare_frame(
            pd.read_parquet(path).reset_index(drop=True),
            record.interval,
        )
    spec = ConfluenceSpec(
        max_age_bars=args.max_age,
        min_score=args.min_score,
    )
    samples = build_samples(records, frames, spec=spec)
    summary = summarize(samples)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    source = str(args.samples)
    markdown = render_markdown(
        samples,
        summary,
        hypothesis_id=args.hypothesis,
        generated_at=generated_at,
        source=source,
        spec=spec,
    )
    payload = payload_to_dict(
        samples,
        summary,
        hypothesis_id=args.hypothesis,
        generated_at=generated_at,
        source=source,
        spec=spec,
    )
    markdown_path, json_path = write_report(
        args.output_dir, args.hypothesis, markdown, payload
    )
    print(markdown)
    print(f"共振诊断已写入 {markdown_path} 与 {json_path}")


def _split(
    samples: Sequence[ConfluenceSample],
) -> tuple[list[float], list[float]]:
    values = [
        float(sample.record.r_net)
        for sample in samples
        if sample.record.r_net is not None
    ]
    if len(values) < 2:
        return values, []
    split = min(max(int(len(values) * 0.7), 1), len(values) - 1)
    return values[:split], values[split:]


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def _win_rate(values: Sequence[float]) -> float | None:
    return (
        float(np.count_nonzero(np.asarray(values) > 0.0)) / len(values)
        if values
        else None
    )


def _reading_notes(summary: ConfluenceSummary) -> list[str]:
    notes = [
        "共振子集与全部 S3 是嵌套关系，不能把 `lift` 当作独立样本的显著性检验。",
        "n < 30 时只能作为筛选线索；不得据此修改 `setup-v1` 或生成 live 卡。",
        "形态分数只描述几何质量，不包含 regime、周期与品种上下文。",
    ]
    if summary.status is ConfluenceStatus.INSUFFICIENT:
        notes.append(
            f"当前只有 {summary.matched} 笔共振样本，离 30 笔门槛还差 "
            f"{max(30 - summary.matched, 0)} 笔；需要更多品种或更长的 S3 样本。"
        )
    if summary.mean_r is not None and summary.baseline_mean is not None:
        notes.append(
            f"共振子集均值 {summary.mean_r:+.3f}R，全部 S3 均值 "
            f"{summary.baseline_mean:+.3f}R；中位数 "
            f"{_signed(summary.median_r)} vs {_signed(summary.baseline_median)}。"
        )
    return notes


def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _utc(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
