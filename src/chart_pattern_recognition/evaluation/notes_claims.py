"""交易心得主张验证的纯函数层（日线偏向 / 伦敦-纽约交集时段）。

口径见：

- `.memory/62-preregistration-notes-daily-bias.md`
- `.memory/63-preregistration-notes-session-overlap.md`

不 import 行情、server；输入是已裁剪到窗口内的 DataFrame / 字典，
输出是观测与统计摘要。IO 与落盘在 `notes_claims_report.py`。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ..core.evidence_tier import EvidenceTier
from ..research.evidence import spec_hash_of
from ..research.stats import block_bootstrap_ci, block_bootstrap_p

SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT")

FEE_SIDE = 0.0005
SLIPPAGE_SIDE = 0.0002
COST = 2.0 * FEE_SIDE + 2.0 * SLIPPAGE_SIDE  # 往返 14bp

DAILY_ARMS: tuple[str, ...] = ("own_body", "own_close", "vote4_basket")
SESSION_ARMS: tuple[str, ...] = ("overlap_long", "overlap_bias", "extended_long")

DAY_SECONDS = 86_400
BAR_SECONDS = 300
MIN_DAY_COVERAGE = 259  # 288 × 0.9，向上取整
CONTROL_STEP_SECONDS = 1800  # 30 分钟

_DAILY_SPLIT_TS = 1_767_225_600  # 2026-01-01 00:00:00 UTC
_SESSION_SPLIT_TS = 1_777_593_600  # 2026-05-01 00:00:00 UTC

type PriceBar = tuple[float, float, float, float]  # open, high, low, close

_DAILY_COMMON: dict[str, object] = {
    "version": "notes-daily-bias-v1",
    "family": "notes-daily-bias",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "1d",
    "window_start": "2024-01-02T00:00:00+00:00",
    "window_end": "2026-12-17T23:59:59+00:00",
    "day_boundary": "UTC",
    "entry": "open",
    "exit": "close",
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "flat_sign": "skip",
    "vote_tie": "skip",
    "split_date": "2026-01-01T00:00:00+00:00",
    "block_days": 30,
    "n_boot": 2000,
    "n_perm": 2000,
    "seed": 0,
    "min_samples": 30,
}

_SESSION_COMMON: dict[str, object] = {
    "version": "notes-session-v1.1",
    "family": "notes-session",
    "market": "usdm",
    "symbols": list(SYMBOLS),
    "interval": "5m",
    "window_start": "2025-02-01T00:00:00+00:00",
    "window_end": "2026-12-18T23:59:59+00:00",
    "london_tz": "Europe/London",
    "london_start": "08:00",
    "london_end": "16:30",
    "ny_tz": "America/New_York",
    "ny_start": "09:30",
    "ny_end": "16:00",
    "extended_minutes": 60,
    "entry": "first_bar_open",
    "exit": "last_bar_close",
    "fee_side": FEE_SIDE,
    "slippage_side": SLIPPAGE_SIDE,
    "cost_round_trip": COST,
    "min_day_coverage": 0.9,
    "control_scheme": "same_length_non_overlapping_sliding",
    "control_step_minutes": 30,
    "split_date": "2026-05-01T00:00:00+00:00",
    "block_days": 7,
    "n_boot": 2000,
    "n_perm": 2000,
    "seed": 0,
    "min_samples": 30,
}


def daily_spec(arm: str) -> dict[str, object]:
    """日线臂的规范化参数；未知臂直接报错。"""
    if arm not in DAILY_ARMS:
        raise ValueError(f"未知日线臂: {arm}")
    return {**_DAILY_COMMON, "arm": arm}


def daily_spec_hash(arm: str) -> str:
    return spec_hash_of(daily_spec(arm))


def session_spec(arm: str) -> dict[str, object]:
    if arm not in SESSION_ARMS:
        raise ValueError(f"未知时段臂: {arm}")
    return {**_SESSION_COMMON, "arm": arm}


def session_spec_hash(arm: str) -> str:
    return spec_hash_of(session_spec(arm))


def sign(value: float) -> int:
    if value > 0.0:
        return 1
    if value < 0.0:
        return -1
    return 0


# ------------------------------------------------------------------ 日线


@dataclass(frozen=True, slots=True)
class DailyObs:
    timestamp: int
    symbol: str
    direction: int
    gross: float
    net: float


@dataclass(frozen=True, slots=True)
class DailySummary:
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    direction_hit: float
    ci_low: float
    ci_high: float
    gross_mean: float
    baseline_gross: float
    lift: float
    p_value: float
    train_mean: float
    holdout_mean: float


@dataclass(frozen=True, slots=True)
class SessionObs:
    timestamp: int
    symbol: str
    treat_net: float
    control_net: float
    diff: float


@dataclass(frozen=True, slots=True)
class SessionSummary:
    n: int
    mean_net: float
    median_net: float
    win_rate: float
    ci_low: float
    ci_high: float
    mean_control: float
    mean_diff: float
    ci_low_diff: float
    ci_high_diff: float
    p_value: float
    train_mean: float
    holdout_mean: float


def _frame_arrays(
    frame: pd.DataFrame,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    times = np.asarray(frame["time"], dtype=np.int64)
    opens = np.asarray(frame["open"], dtype=np.float64)
    closes = np.asarray(frame["close"], dtype=np.float64)
    return times, opens, closes


def _own_series(
    frame: pd.DataFrame, symbol: str, arm: str
) -> list[DailyObs]:
    times, opens, closes = _frame_arrays(frame)
    start = 1 if arm == "own_body" else 2
    obs: list[DailyObs] = []
    for idx in range(start, int(times.size)):
        if arm == "own_body":
            if int(times[idx] - times[idx - 1]) != DAY_SECONDS:
                continue
            direction = sign(float(closes[idx - 1] - opens[idx - 1]))
        else:
            if int(times[idx] - times[idx - 1]) != DAY_SECONDS:
                continue
            if int(times[idx - 1] - times[idx - 2]) != DAY_SECONDS:
                continue
            direction = sign(float(closes[idx - 1] - closes[idx - 2]))
        if direction == 0:
            continue
        raw = float(closes[idx] / opens[idx] - 1.0)
        gross = direction * raw
        obs.append(
            DailyObs(
                timestamp=int(times[idx]),
                symbol=symbol,
                direction=direction,
                gross=gross,
                net=gross - COST,
            )
        )
    return obs


def _vote_series(
    frames: Mapping[str, pd.DataFrame],
) -> dict[str, list[DailyObs]]:
    maps: dict[str, dict[int, tuple[float, float, int]]] = {}
    for symbol, frame in frames.items():
        times, opens, closes = _frame_arrays(frame)
        row: dict[int, tuple[float, float, int]] = {}
        for idx in range(int(times.size)):
            o = float(opens[idx])
            c = float(closes[idx])
            row[int(times[idx])] = (o, c, sign(c - o))
        maps[symbol] = row

    common: set[int] = set(next(iter(maps.values())))
    for row in maps.values():
        common &= set(row)

    basket: list[DailyObs] = []
    legs: dict[str, list[DailyObs]] = {symbol: [] for symbol in SYMBOLS}
    for ts in sorted(common):
        prev = ts - DAY_SECONDS
        if any(prev not in row for row in maps.values()):
            continue
        votes = [maps[symbol][prev][2] for symbol in SYMBOLS]
        total = sum(votes)
        if total == 0:
            continue  # 2:2 平票
        direction = 1 if total > 0 else -1
        raw_by_symbol: dict[str, float] = {}
        for symbol in SYMBOLS:
            o, c, _ = maps[symbol][ts]
            raw_by_symbol[symbol] = float(c / o - 1.0)
            gross_leg = direction * raw_by_symbol[symbol]
            legs[symbol].append(
                DailyObs(
                    timestamp=ts,
                    symbol=symbol,
                    direction=direction,
                    gross=gross_leg,
                    net=gross_leg - COST,
                )
            )
        gross_basket = direction * float(np.mean(list(raw_by_symbol.values())))
        basket.append(
            DailyObs(
                timestamp=ts,
                symbol="BASKET",
                direction=direction,
                gross=gross_basket,
                net=gross_basket - COST,
            )
        )
    result: dict[str, list[DailyObs]] = {"BASKET": basket}
    result.update(legs)
    return result


def daily_series(
    frames: Mapping[str, pd.DataFrame], arm: str
) -> dict[str, list[DailyObs]]:
    """把四品种 1d 帧转成指定臂的观测序列。

    - `own_body` / `own_close`：返回 `{symbol: obs}`；
    - `vote4_basket`：返回 `{"BASKET": obs, symbol: 腿obs, ...}`。
    """
    if arm not in DAILY_ARMS:
        raise ValueError(f"未知日线臂: {arm}")
    if arm == "vote4_basket":
        return _vote_series(frames)
    return {symbol: _own_series(frame, symbol, arm) for symbol, frame in frames.items()}


def _mean_or_nan(values: Sequence[float]) -> float:
    if not values:
        return float("nan")
    return float(np.mean(values))


def analyze_daily(
    series: Mapping[str, Sequence[DailyObs]],
    *,
    split_ts: int = _DAILY_SPLIT_TS,
    block_seconds: int = 30 * DAY_SECONDS,
    n_boot: int = 2000,
    n_perm: int = 2000,
    seed: int = 0,
) -> DailySummary:
    """池化统计与循环平移置换检验（按序列独立平移信号）。"""
    obs = [item for items in series.values() for item in items]
    if not obs:
        raise ValueError("没有观测，无法统计")
    nets = np.asarray([item.net for item in obs], dtype=np.float64)
    gross = np.asarray([item.gross for item in obs], dtype=np.float64)
    directions = np.asarray([item.direction for item in obs], dtype=np.float64)

    raw = gross * directions  # gross 已经是 s*r，乘以 s 还原为原始收益 r
    gross_mean = float(np.mean(gross))
    baseline = float(np.mean(directions) * np.mean(raw))
    lift = gross_mean - baseline
    ci_low, ci_high = block_bootstrap_ci(
        [(item.timestamp, item.net) for item in obs],
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )

    p_value = _daily_perm_p(series, observed_lift=lift, n_perm=n_perm, seed=seed)
    train = [item.net for item in obs if item.timestamp < split_ts]
    holdout = [item.net for item in obs if item.timestamp >= split_ts]
    return DailySummary(
        n=len(obs),
        mean_net=float(np.mean(nets)),
        median_net=float(np.median(nets)),
        win_rate=float(np.mean(nets > 0.0)),
        direction_hit=float(np.mean(gross > 0.0)),
        ci_low=ci_low,
        ci_high=ci_high,
        gross_mean=gross_mean,
        baseline_gross=baseline,
        lift=lift,
        p_value=p_value,
        train_mean=_mean_or_nan(train),
        holdout_mean=_mean_or_nan(holdout),
    )


def _daily_perm_p(
    series: Mapping[str, Sequence[DailyObs]],
    *,
    observed_lift: float,
    n_perm: int,
    seed: int,
) -> float:
    arrays: list[tuple[np.ndarray, np.ndarray]] = []
    for items in series.values():
        if not items:
            continue
        directions = np.asarray([item.direction for item in items], dtype=np.float64)
        raw = np.asarray(
            [item.gross * item.direction for item in items], dtype=np.float64
        )
        arrays.append((directions, raw))
    rng = np.random.default_rng(seed + 7)
    hits = 0
    threshold = abs(observed_lift) - 1e-12
    for _ in range(n_perm):
        shifted_dirs: list[np.ndarray] = []
        raw_parts: list[np.ndarray] = []
        for directions, raw in arrays:
            size = int(directions.size)
            shift = int(rng.integers(1, size)) if size > 1 else 0
            shifted_dirs.append(np.roll(directions, shift))
            raw_parts.append(raw)
        dirs_all = np.concatenate(shifted_dirs)
        raw_all = np.concatenate(raw_parts)
        perm_lift = float(
            np.mean(dirs_all * raw_all)
            - np.mean(dirs_all) * np.mean(raw_all)
        )
        if abs(perm_lift) >= threshold:
            hits += 1
    return float((hits + 1) / (n_perm + 1))


# ------------------------------------------------------------------ 时段


@dataclass(frozen=True, slots=True)
class SessionWindow:
    day: str
    day_start: int
    overlap_start: int
    overlap_end: int
    extended_start: int
    extended_end: int


def session_windows(start: date, end: date) -> list[SessionWindow]:
    """按 IANA 时区逐日生成伦敦-纽约交集窗口（含 ±60 分钟扩展）。"""
    london = ZoneInfo("Europe/London")
    new_york = ZoneInfo("America/New_York")
    windows: list[SessionWindow] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        lon_start = datetime(day.year, day.month, day.day, 8, 0, tzinfo=london)
        lon_end = datetime(day.year, day.month, day.day, 16, 30, tzinfo=london)
        ny_start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=new_york)
        ny_end = datetime(day.year, day.month, day.day, 16, 0, tzinfo=new_york)
        overlap_start = max(int(lon_start.timestamp()), int(ny_start.timestamp()))
        overlap_end = min(int(lon_end.timestamp()), int(ny_end.timestamp()))
        if overlap_end <= overlap_start:
            continue
        day_start = int(
            datetime(day.year, day.month, day.day, 0, 0, tzinfo=UTC).timestamp()
        )
        windows.append(
            SessionWindow(
                day=day.isoformat(),
                day_start=day_start,
                overlap_start=overlap_start,
                overlap_end=overlap_end,
                extended_start=overlap_start - 60 * 60,
                extended_end=overlap_end + 60 * 60,
            )
        )
    return windows


def price_map(frame: pd.DataFrame) -> dict[int, PriceBar]:
    """5m 帧 → `{timestamp: (open, high, low, close)}`。"""
    times = np.asarray(frame["time"], dtype=np.int64)
    opens = np.asarray(frame["open"], dtype=np.float64)
    highs = np.asarray(frame["high"], dtype=np.float64)
    lows = np.asarray(frame["low"], dtype=np.float64)
    closes = np.asarray(frame["close"], dtype=np.float64)
    bars: dict[int, PriceBar] = {}
    for idx in range(int(times.size)):
        bars[int(times[idx])] = (
            float(opens[idx]),
            float(highs[idx]),
            float(lows[idx]),
            float(closes[idx]),
        )
    return bars


def daily_bodies(frame: pd.DataFrame) -> dict[int, int]:
    """1d 帧 → `{day_start_ts: sign(close - open)}`。"""
    times = np.asarray(frame["time"], dtype=np.int64)
    opens = np.asarray(frame["open"], dtype=np.float64)
    closes = np.asarray(frame["close"], dtype=np.float64)
    bodies: dict[int, int] = {}
    for idx in range(int(times.size)):
        bodies[int(times[idx])] = sign(float(closes[idx] - opens[idx]))
    return bodies


def control_windows(
    day_start: int,
    length: int,
    treat_start: int,
    treat_end: int,
    *,
    step: int = CONTROL_STEP_SECONDS,
) -> list[tuple[int, int]]:
    """同日、同长度、按 30 分钟滑动的对照窗口；剔除与处理窗口相交者。

    长度随 DST 错位期变化（2h/3h，扩展后 4h/5h），不再假设整除一天。
    """
    if length <= 0 or length % BAR_SECONDS != 0:
        raise ValueError(f"窗口长度必须是 5 分钟的整数倍，实际 {length}")
    if step <= 0 or step % BAR_SECONDS != 0:
        raise ValueError(f"滑动步长必须是 5 分钟的整数倍，实际 {step}")
    windows: list[tuple[int, int]] = []
    last_start = day_start + DAY_SECONDS - length
    for start in range(day_start, last_start + 1, step):
        end = start + length
        if start < treat_end and end > treat_start:
            continue
        windows.append((start, end))
    return windows


def _coverage_ok(bars: Mapping[int, PriceBar], day_start: int) -> bool:
    present = 0
    for ts in range(day_start, day_start + DAY_SECONDS, BAR_SECONDS):
        if ts in bars:
            present += 1
    return present >= MIN_DAY_COVERAGE


def _window_net(
    bars: Mapping[int, PriceBar],
    start: int,
    end: int,
    direction: int,
) -> float | None:
    for ts in range(start, end, BAR_SECONDS):
        if ts not in bars:
            return None
    first = bars.get(start)
    last = bars.get(end - BAR_SECONDS)
    if first is None or last is None:
        return None
    gross = last[3] / first[0] - 1.0
    return direction * gross - COST


def session_series(
    bars: Mapping[str, Mapping[int, PriceBar]],
    bodies: Mapping[str, Mapping[int, int]],
    windows: Sequence[SessionWindow],
    arm: str,
) -> dict[str, list[SessionObs]]:
    """逐品种生成时段臂的观测（不含篮子合成）。"""
    if arm not in SESSION_ARMS:
        raise ValueError(f"未知时段臂: {arm}")
    use_extended = arm == "extended_long"
    out: dict[str, list[SessionObs]] = {}
    for symbol, symbol_bars in bars.items():
        body_map = bodies.get(symbol, {})
        obs: list[SessionObs] = []
        for window in windows:
            if not _coverage_ok(symbol_bars, window.day_start):
                continue
            if use_extended:
                treat_start, treat_end = window.extended_start, window.extended_end
            else:
                treat_start, treat_end = window.overlap_start, window.overlap_end
            if arm == "overlap_bias":
                direction = body_map.get(window.day_start - DAY_SECONDS, 0)
                if direction == 0:
                    continue
            else:
                direction = 1
            treat = _window_net(symbol_bars, treat_start, treat_end, direction)
            if treat is None:
                continue
            length = treat_end - treat_start
            controls: list[float] = []
            for c_start, c_end in control_windows(
                window.day_start, length, treat_start, treat_end
            ):
                value = _window_net(symbol_bars, c_start, c_end, direction)
                if value is not None:
                    controls.append(value)
            if len(controls) < 2:
                continue
            control = float(np.mean(controls))
            obs.append(
                SessionObs(
                    timestamp=window.day_start,
                    symbol=symbol,
                    treat_net=treat,
                    control_net=control,
                    diff=treat - control,
                )
            )
        out[symbol] = obs
    return out


def basket_series(legs: Mapping[str, Sequence[SessionObs]]) -> list[SessionObs]:
    """四腿齐全的交易日合成等权篮子；缺任一条腿则当日跳过。"""
    if not all(symbol in legs for symbol in SYMBOLS):
        return []
    by_ts: dict[int, dict[str, SessionObs]] = {}
    for symbol in SYMBOLS:
        for item in legs[symbol]:
            by_ts.setdefault(item.timestamp, {})[symbol] = item
    basket: list[SessionObs] = []
    for ts in sorted(by_ts):
        day_legs = by_ts[ts]
        if len(day_legs) != len(SYMBOLS):
            continue
        treat = float(np.mean([day_legs[s].treat_net for s in SYMBOLS]))
        control = float(np.mean([day_legs[s].control_net for s in SYMBOLS]))
        basket.append(
            SessionObs(
                timestamp=ts,
                symbol="BASKET",
                treat_net=treat,
                control_net=control,
                diff=treat - control,
            )
        )
    return basket


def analyze_session(
    obs: Sequence[SessionObs],
    *,
    split_ts: int = _SESSION_SPLIT_TS,
    block_seconds: int = 7 * DAY_SECONDS,
    n_boot: int = 2000,
    seed: int = 0,
) -> SessionSummary:
    if not obs:
        raise ValueError("没有观测，无法统计")
    treats = np.asarray([item.treat_net for item in obs], dtype=np.float64)
    controls = np.asarray([item.control_net for item in obs], dtype=np.float64)
    diffs = np.asarray([item.diff for item in obs], dtype=np.float64)
    ci_low, ci_high = block_bootstrap_ci(
        [(item.timestamp, item.treat_net) for item in obs],
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )
    diff_ci_low, diff_ci_high = block_bootstrap_ci(
        [(item.timestamp, item.diff) for item in obs],
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )
    p_value = block_bootstrap_p(
        [(item.timestamp, item.diff) for item in obs],
        block_seconds=block_seconds,
        n_boot=n_boot,
        seed=seed,
    )
    train = [item.treat_net for item in obs if item.timestamp < split_ts]
    holdout = [item.treat_net for item in obs if item.timestamp >= split_ts]
    return SessionSummary(
        n=len(obs),
        mean_net=float(np.mean(treats)),
        median_net=float(np.median(treats)),
        win_rate=float(np.mean(treats > 0.0)),
        ci_low=ci_low,
        ci_high=ci_high,
        mean_control=float(np.mean(controls)),
        mean_diff=float(np.mean(diffs)),
        ci_low_diff=diff_ci_low,
        ci_high_diff=diff_ci_high,
        p_value=p_value,
        train_mean=_mean_or_nan(train),
        holdout_mean=_mean_or_nan(holdout),
    )


def volatility_ratios(
    bars: Mapping[int, PriceBar],
    windows: Sequence[SessionWindow],
) -> list[tuple[float, float]]:
    """每个可用交易日的（交集/非交集）平均振幅比 与 平均绝对收益比。"""
    ratios: list[tuple[float, float]] = []
    for window in windows:
        if not _coverage_ok(bars, window.day_start):
            continue
        overlap_ranges: list[float] = []
        rest_ranges: list[float] = []
        overlap_abs: list[float] = []
        rest_abs: list[float] = []
        complete = True
        for ts in range(window.day_start, window.day_start + DAY_SECONDS, BAR_SECONDS):
            bar = bars.get(ts)
            if bar is None:
                complete = False
                break
            o, h, low, c = bar
            if c <= 0.0 or o <= 0.0:
                complete = False
                break
            range_pct = (h - low) / c
            abs_ret = abs(c / o - 1.0)
            if window.overlap_start <= ts < window.overlap_end:
                overlap_ranges.append(range_pct)
                overlap_abs.append(abs_ret)
            else:
                rest_ranges.append(range_pct)
                rest_abs.append(abs_ret)
        if not complete or not overlap_ranges or not rest_ranges:
            continue
        rest_range_mean = float(np.mean(rest_ranges))
        rest_abs_mean = float(np.mean(rest_abs))
        if rest_range_mean <= 0.0 or rest_abs_mean <= 0.0:
            continue
        ratios.append(
            (
                float(np.mean(overlap_ranges)) / rest_range_mean,
                float(np.mean(overlap_abs)) / rest_abs_mean,
            )
        )
    return ratios


# ------------------------------------------------------------------ Tier


def tier_for(
    *,
    n: int,
    mean_net: float,
    ci_low: float,
    lift: float,
    p_adj: float,
    train_mean: float,
    holdout_mean: float,
    positive_symbols: int,
    total_symbols: int,
    diff_ci_low: float | None = None,
) -> EvidenceTier:
    """按预注册第 2.6/2.7 节判定 Tier；n<30 永远 INSUFFICIENT。"""
    if n < 30:
        return EvidenceTier.INSUFFICIENT
    if not (math.isfinite(mean_net) and math.isfinite(lift)):
        return EvidenceTier.INSUFFICIENT
    if mean_net <= 0.0 or lift <= 0.0:
        return EvidenceTier.REJECTED
    a_ok = (
        ci_low > 0.0
        and p_adj < 0.05
        and train_mean > 0.0
        and holdout_mean > 0.0
        and total_symbols > 0
        and positive_symbols * 2 >= total_symbols
    )
    if diff_ci_low is not None:
        a_ok = a_ok and diff_ci_low > 0.0
    if a_ok:
        return EvidenceTier.A
    if p_adj < 0.10:
        return EvidenceTier.B
    return EvidenceTier.C
