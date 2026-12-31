"""超额 R：把每个假设的收益减去"同方向随机入场"的基准，用来剥离 beta。

原始评估只回答"这个假设赚钱吗"，不回答"它比随便进场强吗"。在单边上涨的样本里，
后者才是关键：趋势基线在 8 年牛市里 +0.42R，但方向随机的对照组也有 +0.31R。

口径（所有行统一，便于横向比较）：

- 屏障：1×入场 ATR 止损、2×入场 ATR 目标（与 setup 默认一致）；
- 时间屏障：1h 200 根、4h 60 根（约 8–10 天）；
- 入场：触发根收盘价；
- 对照：同一品种、同一周期、同一方向，在同期内均匀随机取点，同样屏障与时间屏障；
- 超额 = 实际均值 − 对照均值；SE = sqrt(se_actual² + se_control²)。

对照组不共享实际交易的路径，因此两者独立；实际样本的块重采样另算，只用于展示重叠程度。

产物：`.data/trade-review/EXCESS_R.md` / `.json`。
"""

from __future__ import annotations

import json
import math
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.setups import SetupId, detect_setups
from ..core.atr import atr_series, ema_series
from ..core.zigzag import zigzag_indicator
from ..research.stats import block_bootstrap_ci
from .corpus import spot_path

_DATA_DIR = Path(".data")
_OUTPUT_DIR = _DATA_DIR / "trade-review"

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
_HORIZON = {"15m": 800, "1h": 200, "4h": 60}
_BAR_SECONDS = {"15m": 900, "1h": 3_600, "4h": 14_400}
_START = "2018-01-01"
_FEE = 0.0005
_SLIPPAGE = 0.0002
_CONTROL_RATIO = 5
_SEED = 20261102

__all__ = [
    "Plan",
    "bar_seconds",
    "controls",
    "cost_in_r",
    "evaluate",
    "horizon_bars",
    "main",
    "round_trip_cost",
    "simulate_gross",
    "simulate_plan",
]


@dataclass(frozen=True, slots=True)
class Plan:
    """统一屏障。"""

    stop_atr: float = 1.0
    target_atr: float = 2.0
    interval: str = "1h"

    @property
    def horizon(self) -> int:
        return _HORIZON[self.interval]


@dataclass(frozen=True, slots=True)
class Result:
    """一个 setup × 周期的超额 R。"""

    interval: str
    setup: str
    n: int
    n_control: int
    mean: float
    control: float
    excess: float
    excess_se: float
    excess_low: float
    excess_high: float
    z: float
    block_low: float
    block_high: float


@dataclass(frozen=True, slots=True)
class Frame:
    """一个品种 × 周期的数组。"""

    times: NDArray[np.int64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    atr: NDArray[np.float64]


def horizon_bars(interval: str) -> int:
    """该周期的时间屏障根数。"""
    return _HORIZON[interval]


def bar_seconds(interval: str) -> int:
    """该周期每根 K 线的秒数。"""
    return _BAR_SECONDS[interval]


def round_trip_cost(price: float) -> float:
    """每单位名义的往返成本（双边手续费 + 双边滑点）。"""
    return price * (2.0 * _FEE + 2.0 * _SLIPPAGE)


def cost_in_r(frame: Frame, entry_index: int, plan: Plan) -> float:
    """把往返成本折成 R；风险单位是 ``stop_atr × ATR``。"""
    risk = plan.stop_atr * float(frame.atr[entry_index])
    if not (np.isfinite(risk) and risk > 0.0):
        raise ValueError(f"无效风险单位：stop_atr={plan.stop_atr}")
    return round_trip_cost(float(frame.close[entry_index])) / risk


def simulate_gross(
    frame: Frame,
    entry_index: int,
    direction: int,
    plan: Plan,
) -> float | None:
    """按统一屏障模拟一笔，返回毛 R（不扣费滑）。"""
    n = len(frame.close)
    a = float(frame.atr[entry_index])
    if not (0 <= entry_index < n - 1) or not (np.isfinite(a) and a > 0):
        return None
    entry = float(frame.close[entry_index])
    risk = plan.stop_atr * a
    stop = entry - direction * risk
    target = entry + direction * plan.target_atr * a
    end = min(n - 1, entry_index + plan.horizon)
    high = frame.high
    low = frame.low
    seg_high = high[entry_index + 1 : end + 1]
    seg_low = low[entry_index + 1 : end + 1]
    if seg_high.size == 0:
        return None
    hit_sl = seg_high >= stop if direction < 0 else seg_low <= stop
    hit_tp = seg_low <= target if direction < 0 else seg_high >= target
    sl_at = int(np.argmax(hit_sl)) if bool(hit_sl.any()) else None
    tp_at = int(np.argmax(hit_tp)) if bool(hit_tp.any()) else None
    if sl_at is not None and (tp_at is None or sl_at <= tp_at):
        return -1.0
    if tp_at is not None:
        return plan.target_atr / plan.stop_atr
    return direction * (float(frame.close[end]) - entry) / risk


def simulate_plan(
    frame: Frame,
    entry_index: int,
    direction: int,
    plan: Plan,
) -> float | None:
    """按统一屏障模拟一笔，返回净 R（含费滑）。

    止损恒为 -1R，止盈为 ``target_atr / stop_atr`` R；风险单位是
    ``stop_atr × ATR``，所以放大止损不会改变单笔风险的 R 计价。
    """
    gross = simulate_gross(frame, entry_index, direction, plan)
    if gross is None:
        return None
    return gross - cost_in_r(frame, entry_index, plan)


def _load(symbol: str, interval: str) -> Frame | None:
    path = spot_path(symbol, interval)
    if not path.exists():
        return None
    frame = pd.read_parquet(path).reset_index(drop=True)
    start = int(pd.Timestamp(_START, tz="UTC").timestamp())
    frame = frame[frame["time"] >= start].reset_index(drop=True)
    if len(frame) < 500:
        return None
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    return Frame(
        times=frame["time"].to_numpy(dtype=np.int64),
        high=high,
        low=low,
        close=close,
        atr=atr_series(high, low, close, period=8),
    )


def _setups(interval: str) -> dict[SetupId, list[tuple[str, int, int, int]]]:
    """返回 setup → [(symbol, entry_index, direction, entry_time)]。"""
    out: dict[SetupId, list[tuple[str, int, int, int]]] = {
        setup: [] for setup in (SetupId.TREND_PULLBACK, SetupId.RANGE_REVERSAL, SetupId.RANGE_BREAKOUT)
    }
    for symbol in _SYMBOLS:
        frame = _load(symbol, interval)
        if frame is None:
            continue
        path = spot_path(symbol, interval)
        raw = pd.read_parquet(path).reset_index(drop=True)
        zig = zigzag_indicator(raw)
        df = zig.df
        ema = ema_series(frame.close, period=200)
        for pivot in zig.pivots:
            c = pivot.confirm_index
            if c is None or c >= len(frame.close) - 1:
                continue
            for trigger in detect_setups(df, zig.pivots, frame.atr, ema, as_of_index=c):
                out[trigger.setup_id].append((symbol, c, trigger.direction, int(frame.times[c])))
    return out


def controls(
    frame: Frame,
    entries: list[tuple[str, int, int, int]],
    plan: Plan,
    *,
    ratio: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """同方向、同期、同屏障的随机入场。"""
    if not entries:
        return np.asarray([], dtype=np.float64)
    # 对照窗口向两侧各放宽 2000 根，保证只出现一次触发时也有同期样本
    lo = max(220, min(index for _, index, _, _ in entries) - 2000)
    hi = min(
        len(frame.close) - plan.horizon - 2,
        max(index for _, index, _, _ in entries) + 2000,
    )
    if hi <= lo:
        return np.asarray([], dtype=np.float64)
    values: list[float] = []
    directions = [d for _, _, d, _ in entries]
    for index in rng.integers(lo, hi, size=len(entries) * ratio):
        direction = directions[int(rng.integers(0, len(directions)))]
        value = simulate_plan(frame, int(index), direction, plan)
        if value is not None:
            values.append(value)
    return np.asarray(values, dtype=np.float64)


def _stats(values: np.ndarray) -> tuple[float, float, int]:
    mean = float(values.mean())
    se = float(values.std(ddof=1) / math.sqrt(values.size)) if values.size > 1 else 0.0
    return mean, se, int(values.size)


def evaluate(interval: str) -> list[Result]:
    """一个周期的全部 setup 行。"""
    plan = Plan(interval=interval)
    flows = _setups(interval)
    frames = {symbol: _load(symbol, interval) for symbol in _SYMBOLS}
    rows: list[Result] = []
    for setup, entries in flows.items():
        actual: list[float] = []
        stamped: list[tuple[int, float]] = []
        for symbol, index, direction, time in entries:
            frame = frames.get(symbol)
            if frame is None:
                continue
            value = simulate_plan(frame, index, direction, plan)
            if value is None:
                continue
            actual.append(value)
            stamped.append((time, value))
        if not actual:
            continue
        rng = np.random.default_rng(_SEED + zlib.crc32(setup.value.encode()) % 1000)
        control_parts: list[np.ndarray] = []
        for symbol in _SYMBOLS:
            frame = frames.get(symbol)
            if frame is None:
                continue
            subset = [e for e in entries if e[0] == symbol]
            control_parts.append(controls(frame, subset, plan, ratio=_CONTROL_RATIO, rng=rng))
        parts = [part for part in control_parts if part.size]
        control = (
            np.concatenate(parts) if parts else np.asarray([], dtype=np.float64)
        )
        actual_arr = np.asarray(actual, dtype=np.float64)
        mean_a, se_a, n_a = _stats(actual_arr)
        mean_c, se_c, n_c = _stats(control)
        excess = mean_a - mean_c
        se_diff = math.sqrt(se_a**2 + se_c**2)
        low, high = block_bootstrap_ci(
            stamped,
            block_seconds=_HORIZON[interval] * _BAR_SECONDS[interval],
        )
        rows.append(
            Result(
                interval=interval,
                setup=setup.value,
                n=n_a,
                n_control=n_c,
                mean=mean_a,
                control=mean_c,
                excess=excess,
                excess_se=se_diff,
                excess_low=excess - 1.96 * se_diff,
                excess_high=excess + 1.96 * se_diff,
                z=excess / se_diff if se_diff > 0 else 0.0,
                block_low=low,
                block_high=high,
            )
        )
    return rows


def main() -> None:
    rows = evaluate("1h") + evaluate("4h")
    rows.sort(key=lambda row: row.excess, reverse=True)
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 超额 R：剥离「同方向随机入场」后的重排",
        "",
        "- 统一口径：1×ATR 止损、2×ATR 目标、1h 200 根 / 4h 60 根时间屏障",
        "- 对照：同品种、同周期、同方向、同期的随机入场，数量为实际的 5 倍",
        "- 超额 = 实际 − 对照；CI 为两样本独立近似的 95% 区间",
        "- 与台账的绝对值不同（出场规则不同），本表只用于横向比较",
        f"- 生成于 {datetime.now(UTC).isoformat()}",
        "",
        "| 周期 | setup | n | 实际 R | 对照 R | 超额 | 95% CI | z |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {row.interval} | {row.setup} | {row.n:,} | "
            f"{row.mean:+.3f} | {row.control:+.3f} | **{row.excess:+.3f}** | "
            f"[{row.excess_low:+.3f}, {row.excess_high:+.3f}] | {row.z:+.2f} |"
        )
    path = _OUTPUT_DIR / "EXCESS_R.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "rows": [
                    {
                        "interval": row.interval,
                        "setup": row.setup,
                        "n": row.n,
                        "n_control": row.n_control,
                        "mean": row.mean,
                        "control": row.control,
                        "excess": row.excess,
                        "excess_ci": [row.excess_low, row.excess_high],
                        "z": row.z,
                        "ci_block": [row.block_low, row.block_high],
                    }
                    for row in rows
                ]
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"written: {path}")
    for row in rows:
        print(
            f"{row.interval:>2} {row.setup:<18} n={row.n:<5} "
            f"实际{row.mean:+.3f} 对照{row.control:+.3f} 超额{row.excess:+.3f}"
        )


if __name__ == "__main__":
    main()
