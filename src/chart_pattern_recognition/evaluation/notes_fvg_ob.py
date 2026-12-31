"""交易心得 C95 / C96 FVG / OB 共振（纯函数与共振筛选）。

口径见 `.memory/85-preregistration-notes-fvg-ob.md`。不 import 行情与 server。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from .notes_alpha_shared import COST, DATA_START, SYMBOLS

INF_TIME = 10**18
H4_SECONDS = 14_400
FVG_MIN_GAP_ATR = 0.25
FVG_MAX_AGE_BARS = 100
OB_ACTIVE_BARS = 100
MAX_HOLD_BARS = 24
ATR_PERIOD = 14
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

FVG_OB_ARMS: tuple[str, ...] = (
    "ltf_ob_all",
    "c95_htf_fvg_ltf_ob",
    "c96_htf_ob_ltf_ob",
)

_ARM_FILTER: dict[str, str] = {
    "ltf_ob_all": "none",
    "c95_htf_fvg_ltf_ob": "active_htf_4h_fvg_same_side_overlap",
    "c96_htf_ob_ltf_ob": "active_htf_4h_ob_same_side_overlap",
}

_COMMON: dict[str, object] = {
    "version": "notes-fvg-ob-v1",
    "family": "notes-fvg-ob-resonance",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "ltf_1h_htf_4h",
    "window_start": DATA_START,
    "window_end": "2026-12-18T23:59:59+00:00",
    "ltf_interval": "1h",
    "htf_interval": "4h",
    "fvg_detector": "analysis.fvg.detect_fvgs",
    "fvg_min_gap_atr": FVG_MIN_GAP_ATR,
    "fvg_max_age_bars": FVG_MAX_AGE_BARS,
    "ob_detector": "analysis.order_block.detect_order_block_events",
    "ob_spec_version": "smc-ob-v1",
    "ob_spec": "DEFAULT_ORDER_BLOCK_SPEC",
    "atr_period": ATR_PERIOD,
    "htf_zone_active_bars": OB_ACTIVE_BARS,
    "resonance_overlap_rule": "zones_overlap_inclusive",
    "entry": "ltf_ob_trigger_bar_close",
    "exit_rule": "first_ltf_alpha_trend_sign_flip_or_24_bars",
    "max_hold_bars": MAX_HOLD_BARS,
    "single_position": True,
    "cost_round_trip": COST,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def fvg_ob_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_FILTER:
        raise ValueError(f"未知 fvg-ob arm: {arm}")
    return {**_COMMON, "arm": arm, "filter": _ARM_FILTER[arm]}


def fvg_ob_spec_hash(arm: str) -> str:
    return spec_hash_of(fvg_ob_spec(arm))


@dataclass(frozen=True, slots=True)
class HtfZone:
    start_time: int
    end_time: int
    side: int
    low: float
    high: float


@dataclass(frozen=True, slots=True)
class LtfObEvent:
    index: int
    trigger_time: int
    direction: int
    zone_low: float
    zone_high: float
    symbol: str


def zones_overlap(a_low: float, a_high: float, b_low: float, b_high: float) -> bool:
    return a_low <= b_high and b_low <= a_high


def build_fvg_zone(
    *,
    formed_index: int,
    expires_index: int,
    side: int,
    low: float,
    high: float,
    times4: Sequence[int] | np.ndarray,
) -> HtfZone:
    stamps = np.asarray(times4, dtype=np.int64)
    start = int(stamps[formed_index]) + H4_SECONDS
    if expires_index >= int(stamps.size):
        end = INF_TIME
    else:
        end = int(stamps[expires_index]) + H4_SECONDS
    return HtfZone(start_time=start, end_time=end, side=side, low=low, high=high)


def build_htf_ob_zone(
    *,
    break_index: int,
    zone_low: float,
    zone_high: float,
    direction: int,
    times4: Sequence[int] | np.ndarray,
    closes4: Sequence[float] | np.ndarray,
    max_age_bars: int = OB_ACTIVE_BARS,
) -> HtfZone | None:
    stamps = np.asarray(times4, dtype=np.int64)
    closes = np.asarray(closes4, dtype=np.float64)
    n = int(closes.size)
    if break_index < 0 or break_index >= n:
        return None
    avail = int(stamps[break_index]) + H4_SECONDS
    last_idx = min(break_index + max_age_bars, n - 1)
    expiry = INF_TIME if break_index + max_age_bars >= n else int(stamps[last_idx]) + H4_SECONDS
    for j in range(break_index + 1, last_idx + 1):
        c = float(closes[j])
        invalid = c < zone_low if direction > 0 else c > zone_high
        if invalid:
            expiry = int(stamps[j]) + H4_SECONDS
            break
    if expiry <= avail:
        return None
    return HtfZone(
        start_time=avail,
        end_time=expiry,
        side=direction,
        low=zone_low,
        high=zone_high,
    )


def has_active_overlap(
    t: int,
    direction: int,
    zone_low: float,
    zone_high: float,
    zones: Sequence[HtfZone],
) -> bool:
    for zone in zones:
        if zone.side != direction:
            continue
        if not (zone.start_time <= t < zone.end_time):
            continue
        if zones_overlap(zone.low, zone.high, zone_low, zone_high):
            return True
    return False


def select_resonant(
    events: Sequence[LtfObEvent],
    *,
    gate: str,
    fvg_zones: Sequence[HtfZone],
    ob_zones: Sequence[HtfZone],
) -> list[LtfObEvent]:
    if gate == "all":
        return list(events)
    if gate == "c95":
        zones = fvg_zones
    elif gate == "c96":
        zones = ob_zones
    else:
        raise ValueError(f"未知 gate: {gate}")
    out: list[LtfObEvent] = []
    for item in events:
        if has_active_overlap(
            item.trigger_time,
            item.direction,
            item.zone_low,
            item.zone_high,
            zones,
        ):
            out.append(item)
    return out
