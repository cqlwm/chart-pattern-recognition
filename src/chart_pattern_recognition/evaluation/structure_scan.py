"""结构基率扫描：同一止损/目标口径下比较不同结构的命中率与期望。

目的不是评价某个 setup 的原始出场，而是回答一个更基础的问题：

> 这个结构在 1 ATR 止损、2R/3R 目标下，能否在样本内和 holdout 同时超过
> 盈亏平衡胜率？如果不能，换入场/出场也救不回来。

只读 `evidence/samples/*.jsonl` 与 `.data/*.parquet`，写
`.data/trade-review/STRUCTURE_SCAN.md/.json`；不写证据、不追加台账。
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..research.episodes import DEFAULT_EPISODE_CONFIG
from ..research.samples import SampleRecord, load_samples
from .trade_review import ReviewFrame, index_at_time, prepare_frame

_DATA_DIR = Path(".data")
_SAMPLES_DIR = Path("evidence/samples")
_OUTPUT_DIR = Path(".data/trade-review")
_MAX_BARS = 72
_INTERVALS = frozenset({"1h", "4h"})
_HYPOTHESES = (
    "S1_TREND_PULLBACK",
    "S2_RANGE_REVERSAL",
    "S3_RANGE_BREAKOUT",
    "H3_ZONE_ENTRY",
)


@dataclass(frozen=True, slots=True)
class StructureSample:
    """一个结构样本的统一字段；atr 由样本或原始止损距离还原。"""

    hypothesis: str
    record: SampleRecord
    frame: ReviewFrame
    entry_index: int
    atr: float
    original_rr: float | None


@dataclass(frozen=True, slots=True)
class BracketResult:
    """同一止损/目标下的结果。"""

    sample_id: str
    hypothesis: str
    symbol: str
    direction: int
    entry_time: int
    rr: float
    exit_reason: str
    bars_held: int
    r_gross: float
    r_net: float
    atr_pct: float
    cost_atr: float


@dataclass(frozen=True, slots=True)
class StructureSummary:
    """一个结构的聚合结果。"""

    hypothesis: str
    n: int
    mean_r2: float | None
    median_r2: float | None
    win2: float | None
    edge2: float | None
    mean_r3: float | None
    median_r3: float | None
    win3: float | None
    edge3: float | None
    train_r2: float | None
    holdout_r2: float | None
    train_r3: float | None
    holdout_r3: float | None
    mean_cost_atr: float | None
    mean_atr_pct: float | None
    mean_bars: float | None
    original_rr: float | None


def load_structure_samples(
    directory: Path,
    data_dir: Path,
) -> list[StructureSample]:
    """读取 S1/S2/S3/H3 样本，并还原入场根与 ATR。"""
    frames: dict[tuple[str, str], ReviewFrame] = {}
    samples: list[StructureSample] = []
    for hypothesis in _HYPOTHESES:
        path = directory / f"{hypothesis}.jsonl"
        if not path.exists():
            continue
        for record in load_samples(path):
            if record.interval not in _INTERVALS:
                continue
            key = (record.symbol, record.interval)
            frame = frames.get(key)
            if frame is None:
                data_path = data_dir / f"{record.symbol}_{record.interval}.parquet"
                if not data_path.exists():
                    continue
                frame = prepare_frame(
                    pd.read_parquet(data_path).reset_index(drop=True),
                    record.interval,
                )
                frames[key] = frame
            atr = _atr_of(record)
            if atr is None or atr <= 0.0:
                continue
            index = index_at_time(frame, record.trigger_time)
            rr = (
                None
                if record.stop is None or record.target is None
                else abs(record.target - record.entry)
                / max(abs(record.entry - record.stop), 1e-12)
            )
            samples.append(
                StructureSample(
                    hypothesis=hypothesis,
                    record=record,
                    frame=frame,
                    entry_index=index,
                    atr=atr,
                    original_rr=rr,
                )
            )
    return samples


def evaluate(
    sample: StructureSample,
    rr: float,
    *,
    max_bars: int = _MAX_BARS,
) -> BracketResult:
    """1 ATR 止损 + rr×ATR 目标，逐根扫描；同根先止损。"""
    frame = sample.frame
    record = sample.record
    entry = record.entry
    direction = record.direction
    atr = sample.atr
    stop = entry - direction * atr
    target = entry + direction * rr * atr
    high = frame.bars["high"].to_numpy(dtype=np.float64)
    low = frame.bars["low"].to_numpy(dtype=np.float64)
    close = frame.bars["close"].to_numpy(dtype=np.float64)
    end = min(len(frame.bars) - 1, sample.entry_index + max_bars)
    config = DEFAULT_EPISODE_CONFIG
    cost_atr = entry * (2.0 * config.fee + 2.0 * config.slippage) / atr

    exit_reason = "timeout"
    exit_price = float(close[end])
    bars = end - sample.entry_index
    for index in range(sample.entry_index + 1, end + 1):
        if (direction > 0 and float(low[index]) <= stop) or (
            direction < 0 and float(high[index]) >= stop
        ):
            exit_reason = "stop"
            exit_price = stop
            bars = index - sample.entry_index
            break
        if (direction > 0 and float(high[index]) >= target) or (
            direction < 0 and float(low[index]) <= target
        ):
            exit_reason = "target"
            exit_price = target
            bars = index - sample.entry_index
            break

    r_gross = direction * (exit_price - entry) / atr
    return BracketResult(
        sample_id=record.sample_id,
        hypothesis=sample.hypothesis,
        symbol=record.symbol,
        direction=direction,
        entry_time=record.trigger_time,
        rr=rr,
        exit_reason=exit_reason,
        bars_held=bars,
        r_gross=r_gross,
        r_net=r_gross - cost_atr,
        atr_pct=atr / entry,
        cost_atr=cost_atr,
    )


def summarize(
    results: Sequence[BracketResult],
) -> dict[str, StructureSummary]:
    """按结构聚合 2R/3R 结果；超额 = 命中率 - 盈亏平衡胜率。"""
    grouped: dict[str, list[BracketResult]] = {}
    for result in results:
        grouped.setdefault(result.hypothesis, []).append(result)
    summaries: dict[str, StructureSummary] = {}
    for hypothesis, items in grouped.items():
        ordered = sorted(items, key=lambda item: item.entry_time)
        split = (
            min(max(int(len(ordered) * 0.7), 1), len(ordered) - 1)
            if len(ordered) >= 2
            else len(ordered)
        )
        train = ordered[:split]
        holdout = ordered[split:]
        values2 = [item.r_net for item in items if item.rr == 2.0]
        values3 = [item.r_net for item in items if item.rr == 3.0]
        cost = _mean([item.cost_atr for item in items]) or 0.0
        sample_count = len({item.sample_id for item in items})
        win2 = _win(values2)
        win3 = _win(values3)
        summaries[hypothesis] = StructureSummary(
            hypothesis=hypothesis,
            n=sample_count,
            mean_r2=_mean(values2),
            median_r2=_median(values2),
            win2=win2,
            edge2=(
                None if win2 is None else win2 - (1.0 + cost) / 3.0
            ),
            mean_r3=_mean(values3),
            median_r3=_median(values3),
            win3=win3,
            edge3=(
                None if win3 is None else win3 - (1.0 + cost) / 4.0
            ),
            train_r2=_mean([item.r_net for item in train if item.rr == 2.0]),
            holdout_r2=_mean(
                [item.r_net for item in holdout if item.rr == 2.0]
            ),
            train_r3=_mean([item.r_net for item in train if item.rr == 3.0]),
            holdout_r3=_mean(
                [item.r_net for item in holdout if item.rr == 3.0]
            ),
            mean_cost_atr=_mean([item.cost_atr for item in items]),
            mean_atr_pct=_mean([item.atr_pct for item in items]),
            mean_bars=_mean([float(item.bars_held) for item in items]),
            original_rr=None,
        )
    return summaries

def render_markdown(
    summaries: Mapping[str, StructureSummary],
    *,
    generated_at: str,
) -> str:
    """按 2R 均值排序输出扫描结果。"""
    ordered = sorted(
        summaries.values(),
        key=lambda item: item.mean_r2 if item.mean_r2 is not None else -99.0,
        reverse=True,
    )
    lines = [
        "# 结构基率扫描（1 ATR 止损 / 2R·3R 目标）",
        "",
        f"- 生成时间：{generated_at}",
        "- 数据：`evidence/samples` 的 S1/S2/S3/H3；行情 1h/4h；最长持有 72 根",
        "- 统一口径：止损 = entry ∓ 1 ATR；目标 = entry ± 2/3 ATR；同根先止损",
        "- 成本：单边 0.05% 手续费 + 0.02% 滑点",
        "",
        "> 诊断，不写 evidence、不追加台账、不改变 Tier。",
        "",
        "## 排名",
        "",
        "| 结构 | n | 2R 均值 | 2R 中位 | 2R 命中 | 2R 超额 | 3R 均值 | 3R 命中 | 3R 超额 | train/2R | holdout/2R |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in ordered:
        lines.append(
            f"| `{item.hypothesis}` | {item.n} | {_signed(item.mean_r2)} | "
            f"{_signed(item.median_r2)} | {_pct(item.win2)} | "
            f"{_signed(item.edge2)} | {_signed(item.mean_r3)} | "
            f"{_pct(item.win3)} | {_signed(item.edge3)} | "
            f"{_signed(item.train_r2)} | {_signed(item.holdout_r2)} |"
        )
    lines.extend(
        [
            "",
            "## 读法",
            "",
            "- `2R 超额 = 命中率 - 盈亏平衡胜率`；≤0 表示该结构在 2R 目标下没有基率优势。",
            "- 1 ATR 止损是统一口径，不代表最终结构止损；先筛掉基率不过线的结构，再谈结构止损。",
            "- `train/holdout` 符号相反视为未验证；n<30 只报样本不足。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="结构基率扫描")
    parser.add_argument("--samples-dir", type=Path, default=_SAMPLES_DIR)
    parser.add_argument("--data-dir", type=Path, default=_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=_OUTPUT_DIR)
    args = parser.parse_args(argv)

    samples = load_structure_samples(args.samples_dir, args.data_dir)
    if not samples:
        print("没有可扫描的样本")
        return
    results = [
        evaluate(sample, rr)
        for sample in samples
        for rr in (2.0, 3.0)
    ]
    summaries = summarize(results)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    markdown = render_markdown(summaries, generated_at=generated_at)
    payload = {
        "generated_at": generated_at,
        "summaries": {
            key: {
                "n": item.n,
                "mean_r2": item.mean_r2,
                "median_r2": item.median_r2,
                "win2": item.win2,
                "edge2": item.edge2,
                "mean_r3": item.mean_r3,
                "median_r3": item.median_r3,
                "win3": item.win3,
                "edge3": item.edge3,
                "train_r2": item.train_r2,
                "holdout_r2": item.holdout_r2,
                "train_r3": item.train_r3,
                "holdout_r3": item.holdout_r3,
                "mean_cost_atr": item.mean_cost_atr,
                "mean_atr_pct": item.mean_atr_pct,
                "mean_bars": item.mean_bars,
            }
            for key, item in summaries.items()
        },
        "results": [
            {
                "sample_id": item.sample_id,
                "hypothesis": item.hypothesis,
                "symbol": item.symbol,
                "direction": item.direction,
                "rr": item.rr,
                "exit_reason": item.exit_reason,
                "bars_held": item.bars_held,
                "r_net": item.r_net,
                "atr_pct": item.atr_pct,
                "cost_atr": item.cost_atr,
            }
            for item in results
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    md = args.output_dir / "STRUCTURE_SCAN.md"
    js = args.output_dir / "STRUCTURE_SCAN.json"
    _atomic_write(md, markdown)
    _atomic_write(
        js,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(markdown)
    print(f"结构扫描已写入 {md} 与 {js}")


def _atr_of(record: SampleRecord) -> float | None:
    raw = record.extras.get("atr_at_entry")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        if record.hypothesis_id == "H3_ZONE_ENTRY" and record.stop is not None:
            return abs(record.entry - record.stop) / 1.5
        return None
    return float(raw)



def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def _win(values: Sequence[float]) -> float | None:
    return (
        float(np.count_nonzero(np.asarray(values) > 0.0)) / len(values)
        if values
        else None
    )



def _signed(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _atomic_write(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
