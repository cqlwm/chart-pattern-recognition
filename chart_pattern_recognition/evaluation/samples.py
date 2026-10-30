"""逐笔样本：把一次触发落成一行，供界面与离线分析对照结构。

证据行只保留聚合；本模块把 `SetupSample` / `ZoneRecord` 翻译成稳定的 `SampleRecord`，
写 `evidence/samples/{hypothesis}.jsonl`。样本永远来自已判定 episode，不含未确认折点。

样本只描述“当时发生了什么”，不参与 Tier 判定。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import cast

import numpy as np
from numpy.typing import NDArray

from .episodes import Episode
from .setup_samples import SetupSample


class SampleOutcome(StrEnum):
    """一笔样本的结局。"""

    TARGET = "target"
    STOP = "stop"
    TIMEOUT = "timeout"
    OPEN = "open"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class SampleRecord:
    """一行样本；字段够画出完整结构，不再回读原始 episode。"""

    sample_id: str
    hypothesis_id: str
    version: str
    symbol: str
    interval: str
    direction: int
    trigger_index: int
    trigger_time: int
    entry: float
    stop: float | None
    target: float | None
    outcome: SampleOutcome
    exit_index: int | None
    exit_time: int | None
    exit_price: float | None
    r_net: float | None
    r_gross: float | None
    mfe_atr: float | None
    mae_atr: float | None
    label_atr: float | None
    label_sign: int | None
    bars_held: int | None
    regime: str
    state: str | None = None
    range_shape: str | None = None
    range_location: str | None = None
    width_atr: float | None = None
    distance_to_boundary_atr: float | None = None
    pivot_kind: str | None = None
    extras: Mapping[str, object] = field(default_factory=dict[str, object])


def sample_id_for(
    hypothesis_id: str, symbol: str, interval: str, trigger_time: int
) -> str:
    """稳定主键；同一触发重复导出不会产生两行。"""
    return f"{hypothesis_id}:{symbol}:{interval}:{trigger_time}"


def sample_from_setup(
    sample: SetupSample,
    times: NDArray[np.int64],
    *,
    hypothesis_id: str | None = None,
) -> SampleRecord:
    """把 setup 触发 + Episode 转成样本行。"""
    episode = sample.episode
    exit_time = (
        int(times[episode.exit_index])
        if episode.exit_index is not None and 0 <= episode.exit_index < times.size
        else None
    )
    range_ctx = sample.range
    identifier = hypothesis_id or sample.setup_id.value
    return SampleRecord(
        sample_id=sample_id_for(
            identifier, sample.symbol, sample.interval, sample.trigger_time
        ),
        hypothesis_id=identifier,
        version=sample.setup_version,
        symbol=sample.symbol,
        interval=sample.interval,
        direction=sample.direction,
        trigger_index=sample.trigger_index,
        trigger_time=sample.trigger_time,
        entry=episode.entry_price,
        stop=episode.sl_price,
        target=episode.tp_price,
        outcome=SampleOutcome(episode.outcome.value),
        exit_index=episode.exit_index,
        exit_time=exit_time,
        exit_price=episode.exit_price,
        r_net=episode.r_net,
        r_gross=episode.r_gross,
        mfe_atr=episode.mfe_atr,
        mae_atr=episode.mae_atr,
        label_atr=episode.label_atr,
        label_sign=episode.label_sign,
        bars_held=_bars_held(episode),
        regime=episode.regime,
        state=sample.state.value,
        range_shape=None if range_ctx is None else range_ctx.shape.value,
        range_location=None if range_ctx is None else range_ctx.location.value,
        width_atr=None if range_ctx is None else range_ctx.width_atr,
        distance_to_boundary_atr=sample_distance(sample),
        pivot_kind=sample.pivot_kind.name.lower(),
        extras={
            "range_high": None if range_ctx is None else range_ctx.high,
            "range_low": None if range_ctx is None else range_ctx.low,
            "atr_at_entry": episode.atr_at_entry,
            "ema_side": sample.ema_side.value,
        },
    )


def _bars_held(episode: Episode) -> int | None:
    """持有根数 = 出场根 − 入场根；没有出场时退回段长。"""
    if episode.exit_index is not None:
        return episode.exit_index - episode.confirm_index
    return episode.segment_bars


def sample_distance(sample: SetupSample) -> float | None:
    """触发折点到区间边界的距离（ATR），由 range context 与价格推出。"""
    context = sample.range
    if context is None or context.low is None or context.high is None:
        return None
    atr = sample.episode.atr_at_entry
    if atr <= 0.0:
        return None
    distance = (
        sample.trigger_price - context.low
        if sample.direction > 0
        else context.high - sample.trigger_price
    )
    return abs(distance) / atr


def sample_path(directory: Path, hypothesis_id: str) -> Path:
    """`evidence/samples/{slug}.jsonl`；冒号等字符替换为下划线。"""
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", hypothesis_id).strip("_")
    return directory / f"{slug}.jsonl"


def write_samples(
    directory: Path,
    hypothesis_id: str,
    records: Sequence[SampleRecord],
) -> Path:
    """整体覆写该假设的样本文件；重跑幂等。"""
    path = sample_path(directory, hypothesis_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(
                json.dumps(_to_dict(record), ensure_ascii=False, sort_keys=True)
                + "\n"
            )
    temp.replace(path)
    return path


def load_samples(path: Path) -> tuple[SampleRecord, ...]:
    """读取样本文件；坏行直接报错。"""
    records: list[SampleRecord] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            payload: object = json.loads(line)
            records.append(_from_dict(payload))
    return tuple(records)


def view_counts(records: Sequence[SampleRecord]) -> dict[str, int]:
    """诊断视图的计数；口径集中在这里，界面只展示。"""
    right_but_loss = 0
    near_target = 0
    lucky = 0
    losers = 0
    winners = 0
    for record in records:
        if record.r_net is not None:
            if record.r_net > 0.0:
                winners += 1
            else:
                losers += 1
        if (
            record.label_sign is not None
            and record.label_sign == record.direction
            and record.r_net is not None
            and record.r_net <= 0.0
        ):
            right_but_loss += 1
        if (
            record.mfe_atr is not None
            and record.mfe_atr >= 1.8
            and record.outcome is SampleOutcome.TIMEOUT
        ):
            near_target += 1
        if (
            record.label_sign is not None
            and record.label_sign == -record.direction
            and record.r_net is not None
            and record.r_net > 0.0
        ):
            lucky += 1
    return {
        "all": len(records),
        "winners": winners,
        "losers": losers,
        "direction_right_loss": right_but_loss,
        "near_target": near_target,
        "lucky": lucky,
        "adjacent": count_adjacent(records, gap_bars=20),
    }


def count_adjacent(
    records: Sequence[SampleRecord], *, gap_bars: int = 20
) -> int:
    """同一品种相邻触发间隔小于 `gap_bars` 的样本数（独立性问题）。"""
    previous: dict[tuple[str, str], int] = {}
    adjacent = 0
    for record in sorted(records, key=lambda item: item.trigger_time):
        key = (record.symbol, record.interval)
        last = previous.get(key)
        if last is not None and record.trigger_index - last < gap_bars:
            adjacent += 1
        previous[key] = record.trigger_index
    return adjacent


def _to_dict(record: SampleRecord) -> dict[str, object]:
    payload: dict[str, object] = {
        "sample_id": record.sample_id,
        "hypothesis_id": record.hypothesis_id,
        "version": record.version,
        "symbol": record.symbol,
        "interval": record.interval,
        "direction": record.direction,
        "trigger_index": record.trigger_index,
        "trigger_time": record.trigger_time,
        "entry": record.entry,
        "stop": record.stop,
        "target": record.target,
        "outcome": record.outcome.value,
        "exit_index": record.exit_index,
        "exit_time": record.exit_time,
        "exit_price": record.exit_price,
        "r_net": record.r_net,
        "r_gross": record.r_gross,
        "mfe_atr": record.mfe_atr,
        "mae_atr": record.mae_atr,
        "label_atr": record.label_atr,
        "label_sign": record.label_sign,
        "bars_held": record.bars_held,
        "regime": record.regime,
        "state": record.state,
        "range_shape": record.range_shape,
        "range_location": record.range_location,
        "width_atr": record.width_atr,
        "distance_to_boundary_atr": record.distance_to_boundary_atr,
        "pivot_kind": record.pivot_kind,
        "extras": dict(record.extras),
    }
    return payload


def _from_dict(payload: object) -> SampleRecord:
    if not isinstance(payload, dict):
        raise TypeError("样本行必须是 JSON 对象")
    raw = cast(dict[object, object], payload)
    mapping: dict[str, object] = {str(key): value for key, value in raw.items()}
    return SampleRecord(
        sample_id=_str(mapping, "sample_id"),
        hypothesis_id=_str(mapping, "hypothesis_id"),
        version=_str(mapping, "version"),
        symbol=_str(mapping, "symbol"),
        interval=_str(mapping, "interval"),
        direction=_int(mapping, "direction"),
        trigger_index=_int(mapping, "trigger_index"),
        trigger_time=_int(mapping, "trigger_time"),
        entry=_float(mapping, "entry"),
        stop=_opt_float(mapping, "stop"),
        target=_opt_float(mapping, "target"),
        outcome=SampleOutcome(_str(mapping, "outcome")),
        exit_index=_opt_int(mapping, "exit_index"),
        exit_time=_opt_int(mapping, "exit_time"),
        exit_price=_opt_float(mapping, "exit_price"),
        r_net=_opt_float(mapping, "r_net"),
        r_gross=_opt_float(mapping, "r_gross"),
        mfe_atr=_opt_float(mapping, "mfe_atr"),
        mae_atr=_opt_float(mapping, "mae_atr"),
        label_atr=_opt_float(mapping, "label_atr"),
        label_sign=_opt_int(mapping, "label_sign"),
        bars_held=_opt_int(mapping, "bars_held"),
        regime=_str(mapping, "regime"),
        state=_opt_str(mapping, "state"),
        range_shape=_opt_str(mapping, "range_shape"),
        range_location=_opt_str(mapping, "range_location"),
        width_atr=_opt_float(mapping, "width_atr"),
        distance_to_boundary_atr=_opt_float(mapping, "distance_to_boundary_atr"),
        pivot_kind=_opt_str(mapping, "pivot_kind"),
        extras=_mapping(mapping, "extras"),
    )


def _str(mapping: Mapping[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _opt_str(mapping: Mapping[str, object], key: str) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串或 null")
    return value


def _int(mapping: Mapping[str, object], key: str) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数")
    return value


def _opt_int(mapping: Mapping[str, object], key: str) -> int | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数或 null")
    return value


def _float(mapping: Mapping[str, object], key: str) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _opt_float(mapping: Mapping[str, object], key: str) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字或 null")
    return float(value)


def _mapping(mapping: Mapping[str, object], key: str) -> dict[str, object]:
    value = mapping.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError(f"{key} 必须是对象")
    raw = cast(dict[object, object], value)
    return {str(item_key): item for item_key, item in raw.items()}
