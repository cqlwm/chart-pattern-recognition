"""H3_ZONE_ENTRY 证据报告。

读 `.data/{symbol}_1h.parquet` 与 `{symbol}_4h.parquet`，按 `zone-entry-v1` 触发、
模拟屏障、做 70/30 时间切分，写 `evidence/zone_entry.json`。

状态由文件决定，不允许人工填；规则与判定口径见 `.memory/04-evaluation.md` 第二十节。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd

from ..analysis.hypotheses import HypothesisStatus
from ..analysis.snapshot import StructureState, structure_state_series
from ..analysis.zone_entry import (
    DEFAULT_ZONE_ENTRY_SPEC,
    ZoneEntrySpec,
    ZoneOutcome,
    ZoneSetup,
    align_htf,
    detect_zone_setups,
    htf_trend_mask,
    simulate_zone_trade,
)
from ..atr import atr_series
from ..zigzag import zigzag_indicator
from .stats import DEFAULT_STATS_CONFIG, StatsConfig, summarize

_DATA_DIR = Path(".data")
_EVIDENCE_PATH = Path("evidence/zone_entry.json")
_HYPOTHESIS_ID = "H3_ZONE_ENTRY"
_MIN_SAMPLES = 100
_MIN_SYMBOL_SHARE = 0.6
_TRAIN_SHARE = 0.7


@dataclass(frozen=True, slots=True)
class ZoneRecord:
    """一笔已判定交易的最小记录。"""

    symbol: str
    trigger_time: int
    r_net: float
    risk_pct: float
    r_multiple: float


@dataclass(frozen=True, slots=True)
class SymbolStat:
    """单个品种的汇总。"""

    symbol: str
    n: int
    mean: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class ZoneEvidence:
    """H3 的证据行。"""

    hypothesis_id: str
    version: str
    n: int
    win_rate: float
    mean: float
    median: float
    ci_low: float
    ci_high: float
    mean_risk_pct: float
    mean_r_multiple: float
    train_mean: float
    holdout_mean: float
    positive_symbols: int
    total_symbols: int
    status: HypothesisStatus
    reason: str


@dataclass(frozen=True, slots=True)
class ZoneRegistry:
    """一次运行的可落盘结果。"""

    generated_at: str
    data_start: str
    data_end: str
    spec: dict[str, object]
    stats_config: dict[str, object]
    evidence: ZoneEvidence
    by_symbol: tuple[SymbolStat, ...]


def classify_zone_status(
    *,
    n: int,
    mean: float,
    ci_low: float,
    ci_high: float,
    positive_symbols: int,
    total_symbols: int,
    train_mean: float,
    holdout_mean: float,
    min_samples: int = _MIN_SAMPLES,
) -> tuple[HypothesisStatus, str]:
    """按预注册口径判定状态；先判 REJECTED，再判 INSUFFICIENT。"""
    if mean <= 0.0:
        return HypothesisStatus.REJECTED, f"均值 {mean:+.3f}R <= 0"
    if ci_high < 0.0:
        return HypothesisStatus.REJECTED, f"CI 上界 {ci_high:+.3f} < 0"

    if n < min_samples:
        return HypothesisStatus.INSUFFICIENT, f"样本 {n} < {min_samples}"
    if ci_low <= 0.0:
        return (
            HypothesisStatus.INSUFFICIENT,
            f"CI [{ci_low:+.3f}, {ci_high:+.3f}] 跨 0",
        )
    share = positive_symbols / max(total_symbols, 1)
    if share < _MIN_SYMBOL_SHARE:
        return (
            HypothesisStatus.INSUFFICIENT,
            f"品种为正 {positive_symbols}/{total_symbols} < {_MIN_SYMBOL_SHARE:.0%}",
        )
    if train_mean <= 0.0 or holdout_mean <= 0.0:
        return (
            HypothesisStatus.INSUFFICIENT,
            f"train/holdout 不同号：{train_mean:+.3f} / {holdout_mean:+.3f}",
        )
    return (
        HypothesisStatus.VALIDATED,
        f"n={n}、CI [{ci_low:+.3f}, {ci_high:+.3f}]、train/holdout 同号",
    )


def build_registry(
    records: list[ZoneRecord],
    *,
    generated_at: str,
    data_start: str,
    data_end: str,
    spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
    stats_config: StatsConfig = DEFAULT_STATS_CONFIG,
) -> ZoneRegistry:
    """把逐笔记录聚合成证据行。"""
    if not records:
        raise ValueError("没有样本，不能生成证据")

    ordered = sorted(records, key=lambda item: item.trigger_time)
    values = [item.r_net for item in ordered]
    distribution = summarize(values, stats_config)

    by_symbol: list[SymbolStat] = []
    for symbol in sorted({item.symbol for item in ordered}):
        subset = [item for item in ordered if item.symbol == symbol]
        by_symbol.append(
            SymbolStat(
                symbol=symbol,
                n=len(subset),
                mean=float(np.mean([item.r_net for item in subset])),
                win_rate=float(np.mean([item.r_net > 0.0 for item in subset])),
            )
        )
    positive_symbols = sum(1 for item in by_symbol if item.mean > 0.0)

    split = min(max(int(len(ordered) * _TRAIN_SHARE), 1), len(ordered))
    train = [item.r_net for item in ordered[:split]]
    holdout = [item.r_net for item in ordered[split:]] or train
    train_mean = float(np.mean(train))
    holdout_mean = float(np.mean(holdout))

    status, reason = classify_zone_status(
        n=distribution.n,
        mean=distribution.mean,
        ci_low=distribution.ci_low,
        ci_high=distribution.ci_high,
        positive_symbols=positive_symbols,
        total_symbols=len(by_symbol),
        train_mean=train_mean,
        holdout_mean=holdout_mean,
        min_samples=max(stats_config.min_samples, _MIN_SAMPLES),
    )

    return ZoneRegistry(
        generated_at=generated_at,
        data_start=data_start,
        data_end=data_end,
        spec={
            "version": spec.version,
            "depth_min": spec.depth_min,
            "depth_max": spec.depth_max,
            "leg_min_atr": spec.leg_min_atr,
            "leg_max_atr": spec.leg_max_atr,
            "swing_min_atr": spec.swing_min_atr,
            "stop_atr": spec.stop_atr,
            "target_leg_mult": spec.target_leg_mult,
        },
        stats_config={
            "block_size": stats_config.block_size,
            "n_boot": stats_config.n_boot,
            "n_perm": stats_config.n_perm,
            "seed": stats_config.seed,
            "min_samples": stats_config.min_samples,
        },
        evidence=ZoneEvidence(
            hypothesis_id=_HYPOTHESIS_ID,
            version=spec.version,
            n=distribution.n,
            win_rate=distribution.win_rate,
            mean=distribution.mean,
            median=distribution.median,
            ci_low=distribution.ci_low,
            ci_high=distribution.ci_high,
            mean_risk_pct=float(np.mean([item.risk_pct for item in ordered])),
            mean_r_multiple=float(np.mean([item.r_multiple for item in ordered])),
            train_mean=train_mean,
            holdout_mean=holdout_mean,
            positive_symbols=positive_symbols,
            total_symbols=len(by_symbol),
            status=status,
            reason=reason,
        ),
        by_symbol=tuple(by_symbol),
    )


def evaluate_symbol(
    symbol: str,
    df1h: pd.DataFrame,
    df4h: pd.DataFrame,
    *,
    spec: ZoneEntrySpec = DEFAULT_ZONE_ENTRY_SPEC,
) -> list[ZoneRecord]:
    """跑一个品种：4h 掩码 → 1h 触发 → 屏障。"""
    atr1h = atr_series(
        df1h["high"].to_numpy(dtype=np.float64),
        df1h["low"].to_numpy(dtype=np.float64),
        df1h["close"].to_numpy(dtype=np.float64),
        period=8,
    )
    mask4 = htf_trend_mask(df4h)
    mask1 = align_htf(df1h, df4h, mask4)
    states = structure_state_series(df1h, zigzag_indicator(df1h).pivots, atr1h)
    trend = np.array([state is StructureState.UPTREND for state in states])
    setups = detect_zone_setups(
        df1h,
        atr1h,
        mask1,
        trend,
        symbol=symbol,
        interval="1h",
        spec=spec,
    )

    records: list[ZoneRecord] = []
    for setup in setups:
        outcome = simulate_zone_trade(df1h, setup)
        records.append(_record(setup, outcome))
    return records


def _record(setup: ZoneSetup, outcome: ZoneOutcome) -> ZoneRecord:
    return ZoneRecord(
        symbol=setup.symbol,
        trigger_time=setup.trigger_time,
        r_net=outcome.r_net,
        risk_pct=setup.risk / setup.entry_price,
        r_multiple=setup.r_multiple,
    )


def save_registry(path: Path, registry: ZoneRegistry) -> None:
    """原子写 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = registry_to_dict(registry)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def load_registry(path: Path) -> ZoneRegistry:
    """读回 JSON；字段缺失或类型不符直接报错。"""
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("zone evidence 顶层必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    evidence_raw = mapping.get("evidence")
    if not isinstance(evidence_raw, dict):
        raise TypeError("zone evidence.evidence 必须是对象")
    by_symbol_raw = mapping.get("by_symbol")
    if not isinstance(by_symbol_raw, list):
        raise TypeError("zone evidence.by_symbol 必须是数组")

    return ZoneRegistry(
        generated_at=_required_str(mapping, "generated_at"),
        data_start=_required_str(mapping, "data_start"),
        data_end=_required_str(mapping, "data_end"),
        spec=_required_mapping(mapping, "spec"),
        stats_config=_required_mapping(mapping, "stats_config"),
        evidence=_evidence_from_dict(cast(dict[object, object], evidence_raw)),
        by_symbol=tuple(
            _symbol_from_dict(item) for item in cast(list[object], by_symbol_raw)
        ),
    )


def registry_to_dict(registry: ZoneRegistry) -> dict[str, object]:
    evidence = registry.evidence
    return {
        "exploratory": False,
        "hypothesis_id": evidence.hypothesis_id,
        "generated_at": registry.generated_at,
        "data_start": registry.data_start,
        "data_end": registry.data_end,
        "spec": dict(registry.spec),
        "stats_config": dict(registry.stats_config),
        "evidence": {
            "hypothesis_id": evidence.hypothesis_id,
            "version": evidence.version,
            "n": evidence.n,
            "win_rate": evidence.win_rate,
            "mean": evidence.mean,
            "median": evidence.median,
            "ci_low": evidence.ci_low,
            "ci_high": evidence.ci_high,
            "mean_risk_pct": evidence.mean_risk_pct,
            "mean_r_multiple": evidence.mean_r_multiple,
            "train_mean": evidence.train_mean,
            "holdout_mean": evidence.holdout_mean,
            "positive_symbols": evidence.positive_symbols,
            "total_symbols": evidence.total_symbols,
            "status": evidence.status.value,
            "reason": evidence.reason,
        },
        "by_symbol": [
            {
                "symbol": item.symbol,
                "n": item.n,
                "mean": item.mean,
                "win_rate": item.win_rate,
            }
            for item in registry.by_symbol
        ],
    }


def main() -> None:
    """读缓存行情，生成 `evidence/zone_entry.json`。"""
    files = sorted(_DATA_DIR.glob("*_1h.parquet"))
    if not files:
        print(f"没有找到缓存行情：{_DATA_DIR}/*_1h.parquet")
        return

    records: list[ZoneRecord] = []
    starts: list[int] = []
    ends: list[int] = []
    used: list[str] = []
    for path in files:
        symbol = path.stem.rsplit("_", 1)[0]
        high_path = _DATA_DIR / f"{symbol}_4h.parquet"
        if not high_path.exists():
            print(f"跳过 {symbol}：缺少 4h 缓存")
            continue
        df1h = pd.read_parquet(path).reset_index(drop=True)
        df4h = pd.read_parquet(high_path).reset_index(drop=True)
        records.extend(evaluate_symbol(symbol, df1h, df4h))
        starts.append(int(df1h["time"].min()))
        ends.append(int(df1h["time"].max()))
        used.append(symbol)

    if not records:
        print("没有触发，未写入证据")
        return

    registry = build_registry(
        records,
        generated_at=datetime.now(UTC).isoformat(),
        data_start=_iso(min(starts)),
        data_end=_iso(max(ends)),
    )
    save_registry(_EVIDENCE_PATH, registry)
    _print_registry(registry, used)


def _print_registry(registry: ZoneRegistry, used: list[str]) -> None:
    evidence = registry.evidence
    print(
        f"H3_ZONE_ENTRY · {evidence.version} · symbols={len(used)} · "
        f"n={evidence.n}"
    )
    print(
        f"win={evidence.win_rate:.3f} mean={evidence.mean:+.3f}R "
        f"median={evidence.median:+.3f} CI [{evidence.ci_low:+.3f}, "
        f"{evidence.ci_high:+.3f}]"
    )
    print(
        f"train={evidence.train_mean:+.3f} holdout={evidence.holdout_mean:+.3f} "
        f"symbols+={evidence.positive_symbols}/{evidence.total_symbols}"
    )
    print(f"status={evidence.status.value} · {evidence.reason}")
    print(f"written: {_EVIDENCE_PATH}")


def _evidence_from_dict(payload: object) -> ZoneEvidence:
    if not isinstance(payload, dict):
        raise TypeError("zone evidence.evidence 必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    return ZoneEvidence(
        hypothesis_id=_required_str(mapping, "hypothesis_id"),
        version=_required_str(mapping, "version"),
        n=_required_int(mapping, "n"),
        win_rate=_required_float(mapping, "win_rate"),
        mean=_required_float(mapping, "mean"),
        median=_required_float(mapping, "median"),
        ci_low=_required_float(mapping, "ci_low"),
        ci_high=_required_float(mapping, "ci_high"),
        mean_risk_pct=_required_float(mapping, "mean_risk_pct"),
        mean_r_multiple=_required_float(mapping, "mean_r_multiple"),
        train_mean=_required_float(mapping, "train_mean"),
        holdout_mean=_required_float(mapping, "holdout_mean"),
        positive_symbols=_required_int(mapping, "positive_symbols"),
        total_symbols=_required_int(mapping, "total_symbols"),
        status=HypothesisStatus(_required_str(mapping, "status")),
        reason=_required_str(mapping, "reason"),
    )


def _symbol_from_dict(payload: object) -> SymbolStat:
    if not isinstance(payload, dict):
        raise TypeError("zone evidence.by_symbol 行必须是对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    return SymbolStat(
        symbol=_required_str(mapping, "symbol"),
        n=_required_int(mapping, "n"),
        mean=_required_float(mapping, "mean"),
        win_rate=_required_float(mapping, "win_rate"),
    )


def _required_str(mapping: dict[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _required_int(mapping: dict[str, object], key: str) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数")
    return value


def _required_float(mapping: dict[str, object], key: str) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _required_mapping(
    mapping: dict[str, object],
    key: str,
) -> dict[str, object]:
    value = mapping[key]
    if not isinstance(value, dict):
        raise TypeError(f"{key} 必须是对象")
    raw = cast(dict[object, object], value)
    return {str(item_key): item for item_key, item in raw.items()}


def _iso(seconds: int) -> str:
    return pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()


if __name__ == "__main__":
    main()
