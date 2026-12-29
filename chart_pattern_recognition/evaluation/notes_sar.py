"""交易心得 C07–C10 AlphaValue + SAR 进出场（纯函数）。

口径见 `.memory/67-preregistration-notes-sar.md`。不 import 行情与 server。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..research.evidence import spec_hash_of
from .notes_bracket import COST, Trade, TradeSummary, analyze_trades, exit_reason_counts

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")

ALPHA_PERIOD = 8
ATR_MULTIPLE = 1.0
SAR_STEP = 0.02
SAR_MAX = 0.2
MAX_HOLD_BARS = 288
FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002

SAR_ARMS: tuple[str, ...] = (
    "alpha_break_plain",
    "alpha_break_doc_exit",
    "sar_break_plain",
    "sar_break_doc_exit",
)

_ARM_RULES: dict[str, tuple[str, str]] = {
    "alpha_break_plain": ("alpha_break_sar_ok", "plain_sar_flip"),
    "alpha_break_doc_exit": ("alpha_break_sar_ok", "doc_c09_c10"),
    "sar_break_plain": ("sar_break_alpha_ok", "plain_sar_flip"),
    "sar_break_doc_exit": ("sar_break_alpha_ok", "doc_c09_c10"),
}

_COMMON: dict[str, object] = {
    "version": "notes-sar-v1",
    "family": "notes-sar",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "alpha_period": ALPHA_PERIOD,
    "atr_multiple": ATR_MULTIPLE,
    "sar_step": SAR_STEP,
    "sar_max": SAR_MAX,
    "entry_price": "signal_bar_close",
    "single_position": True,
    "max_hold_bars": MAX_HOLD_BARS,
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "seed": 0,
    "min_samples": 30,
}


def sar_spec(arm: str) -> dict[str, object]:
    if arm not in _ARM_RULES:
        raise ValueError(f"未知 SAR 臂: {arm}")
    entry_rule, exit_rule = _ARM_RULES[arm]
    return {
        **_COMMON,
        "arm": arm,
        "entry_rule": entry_rule,
        "exit_rule": exit_rule,
    }


def sar_spec_hash(arm: str) -> str:
    return spec_hash_of(sar_spec(arm))


def parabolic_sar(
    high: Sequence[float] | np.ndarray,
    low: Sequence[float] | np.ndarray,
    close: Sequence[float] | np.ndarray,
    *,
    step: float = SAR_STEP,
    max_af: float = SAR_MAX,
) -> tuple[np.ndarray, np.ndarray]:
    """Wilder Parabolic SAR；返回 `(sar, direction)`，direction ∈ {+1, -1}。"""
    highs = np.asarray(high, dtype=np.float64)
    lows = np.asarray(low, dtype=np.float64)
    closes = np.asarray(close, dtype=np.float64)
    n = int(closes.size)
    if n < 2 or highs.size != n or lows.size != n:
        raise ValueError("high/low/close 必须等长且至少 2 根")
    sar_out = np.empty(n, dtype=np.float64)
    direction_out = np.empty(n, dtype=np.int64)
    trend = 1 if closes[1] >= closes[0] else -1
    sar = float(lows[0]) if trend == 1 else float(highs[0])
    ep = float(highs[0]) if trend == 1 else float(lows[0])
    af = step
    sar_out[0] = sar
    direction_out[0] = trend
    for idx in range(1, n):
        sar = sar + af * (ep - sar)
        if trend == 1:
            sar = min(sar, float(lows[idx - 1]))
            if idx >= 2:
                sar = min(sar, float(lows[idx - 2]))
            if float(lows[idx]) < sar:
                trend = -1
                sar = ep
                ep = float(lows[idx])
                af = step
            elif float(highs[idx]) > ep:
                ep = float(highs[idx])
                af = min(max_af, af + step)
        else:
            sar = max(sar, float(highs[idx - 1]))
            if idx >= 2:
                sar = max(sar, float(highs[idx - 2]))
            if float(highs[idx]) > sar:
                trend = 1
                sar = ep
                ep = float(highs[idx])
                af = step
            elif float(lows[idx]) < ep:
                ep = float(lows[idx])
                af = min(max_af, af + step)
        sar_out[idx] = sar
        direction_out[idx] = trend
    return sar_out, direction_out


@dataclass
class _Pos:
    direction: int
    entry_idx: int
    entry_price: float
    mode: str  # "normal" | "alpha_target"
    target: float


def _entry_direction(
    idx: int,
    entry_rule: str,
    closes: np.ndarray,
    alpha: np.ndarray,
    sar_dir: np.ndarray,
) -> int:
    a = float(alpha[idx])
    if not math.isfinite(a):
        return 0
    if entry_rule == "alpha_break_sar_ok":
        prev = float(alpha[idx - 1])
        if not math.isfinite(prev):
            return 0
        if (
            float(closes[idx]) > a
            and float(closes[idx - 1]) <= prev
            and int(sar_dir[idx]) == 1
        ):
            return 1
        if (
            float(closes[idx]) < a
            and float(closes[idx - 1]) >= prev
            and int(sar_dir[idx]) == -1
        ):
            return -1
        return 0
    if int(sar_dir[idx]) == int(sar_dir[idx - 1]):
        return 0
    if int(sar_dir[idx]) == 1 and float(closes[idx]) > a:
        return 1
    if int(sar_dir[idx]) == -1 and float(closes[idx]) < a:
        return -1
    return 0


def run_sar_strategy(
    opens: Sequence[float] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    times: Sequence[int] | np.ndarray,
    alpha: Sequence[float] | np.ndarray,
    sar_dir: Sequence[int] | np.ndarray,
    *,
    symbol: str,
    entry_rule: str,
    exit_rule: str,
    cost: float = COST,
    max_hold_bars: int = MAX_HOLD_BARS,
) -> tuple[list[Trade], int]:
    if entry_rule not in ("alpha_break_sar_ok", "sar_break_alpha_ok"):
        raise ValueError(f"未知入场规则: {entry_rule}")
    if exit_rule not in ("plain_sar_flip", "doc_c09_c10"):
        raise ValueError(f"未知出场规则: {exit_rule}")
    open_arr = np.asarray(opens, dtype=np.float64)
    high_arr = np.asarray(highs, dtype=np.float64)
    low_arr = np.asarray(lows, dtype=np.float64)
    close_arr = np.asarray(closes, dtype=np.float64)
    time_arr = np.asarray(times, dtype=np.int64)
    alpha_arr = np.asarray(alpha, dtype=np.float64)
    dir_arr = np.asarray(sar_dir, dtype=np.int64)
    n = int(close_arr.size)
    trades: list[Trade] = []
    pos: _Pos | None = None

    for idx in range(1, n):
        exited_this_bar = False
        if pos is not None:
            direction = pos.direction
            entry = pos.entry_price
            held = idx - pos.entry_idx
            exit_price: float | None = None
            reason = ""
            if pos.mode == "alpha_target":
                if direction == 1 and float(low_arr[idx]) <= pos.target:
                    exit_price = min(float(open_arr[idx]), pos.target)
                    reason = "alpha_target"
                elif direction == -1 and float(high_arr[idx]) >= pos.target:
                    exit_price = max(float(open_arr[idx]), pos.target)
                    reason = "alpha_target"
                elif held >= max_hold_bars:
                    exit_price = float(close_arr[idx])
                    reason = "time"
            else:
                flip_against = (
                    int(dir_arr[idx]) != int(dir_arr[idx - 1])
                    and int(dir_arr[idx]) == -direction
                )
                if flip_against:
                    if exit_rule == "plain_sar_flip":
                        exit_price = float(close_arr[idx])
                        reason = "sar_flip"
                    else:
                        alpha_now = float(alpha_arr[idx])
                        new_dir = int(dir_arr[idx])
                        if not math.isfinite(alpha_now):
                            exit_price = float(close_arr[idx])
                            reason = "sar_flip"
                        else:
                            c10 = (
                                new_dir == 1 and float(close_arr[idx]) > alpha_now
                            ) or (
                                new_dir == -1 and float(close_arr[idx]) < alpha_now
                            )
                            profitable = (
                                direction == 1 and alpha_now > entry
                            ) or (direction == -1 and alpha_now < entry)
                            if c10:
                                exit_price = float(close_arr[idx])
                                reason = "sar_flip"
                            elif profitable:
                                pos.mode = "alpha_target"
                                pos.target = alpha_now
                                if held >= max_hold_bars:
                                    exit_price = float(close_arr[idx])
                                    reason = "time"
                            else:
                                exit_price = float(close_arr[idx])
                                reason = "sar_flip"
                elif held >= max_hold_bars:
                    exit_price = float(close_arr[idx])
                    reason = "time"
            if exit_price is not None:
                gross = direction * (exit_price / entry - 1.0)
                trades.append(
                    Trade(
                        symbol=symbol,
                        entry_time=int(time_arr[pos.entry_idx]),
                        exit_time=int(time_arr[idx]),
                        direction=direction,
                        entry_price=entry,
                        exit_price=exit_price,
                        net_return=gross - cost,
                        exit_reason=reason,
                        bars_held=held,
                    )
                )
                pos = None
                exited_this_bar = True
        if pos is None and not exited_this_bar:
            direction = _entry_direction(
                idx, entry_rule, close_arr, alpha_arr, dir_arr
            )
            if direction != 0:
                pos = _Pos(
                    direction=direction,
                    entry_idx=idx,
                    entry_price=float(close_arr[idx]),
                    mode="normal",
                    target=0.0,
                )
    return trades, (1 if pos is not None else 0)


__all__ = [
    "SAR_ARMS",
    "Trade",
    "TradeSummary",
    "analyze_trades",
    "exit_reason_counts",
    "parabolic_sar",
    "run_sar_strategy",
    "sar_spec",
    "sar_spec_hash",
]

