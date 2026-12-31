"""突破前价格结构：盈利单与亏损单的结构差异（诊断，不写 evidence）。

要回答的问题：`is_breakout` 触发时，之前的**高低点分布**与**突破方式**，
能不能区分"会走远"的单子和"立刻被反手"的单子？

特征（全部只用 `<= entry_index` 的数据，无前视）
------------------------------------------------
- `breakout_margin_atr`：突破根收盘相对前 `lookback` 根极值的距离 / ATR，
  正值 = 收盘真的越过了区间边界，负值 = 在区间内部翻转（典型震荡反手）。
- `range_pos`：收盘在前 `lookback` 根区间中的位置（0=区间下沿，1=上沿）。
- `range_width_atr`：前 `lookback` 根区间宽度 / ATR。
- `dist_level_atr`：收盘到最后确认摆动点（多头看摆动高点、空头看摆动低点）的距离 / ATR。
- `structure_dir`：最后两个摆动高点与低点是否同向抬升（+1）/ 同步下移（-1）/ 交错（0）。
- `bars_since_extreme`：前 `lookback` 根极值出现在多少根之前（水平线新鲜度）。
- `touches`：前 `lookback` 根内触碰该极值（0.1 ATR 容差）的次数。
- `body_atr`：突破根实体 / ATR。
- `close_loc`：突破根收盘在自身高低点中的位置。
- `vol_ratio`：突破根成交量 / 前 `lookback` 根均量。
- `compression`：近 10 根区间宽度 / 近 40 根区间宽度（压缩后突破）。

用法
----
```bash
uv run python -m chart_pattern_recognition.evaluation.alpha_breakout_structure
```
只读 `.data/klines/spot/` 缓存，写 `.data/trade-review/ALPHA_BREAKOUT_STRUCTURE.md/.json`。
"""

from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..analysis.swings import Swing, detect_swings
from ..core.atr import atr_series
from ..core.zigzag import PivotKind
from ..research.stats import StatsConfig
from .alpha_breakout_5m import SYMBOLS, Trade, build_trades, load_5m

_START = "2024-11-01"
_HOLDOUT_START = "2025-11-01"
_CACHE_DIR = Path(".data/klines")
_OUTPUT_DIR = Path(".data/trade-review")
_STATS = StatsConfig(min_samples=30)
_TOUCH_TOLERANCE_ATR = 0.1

_NUMERIC_FEATURES = (
    "breakout_margin_atr",
    "range_pos",
    "range_width_atr",
    "dist_level_atr",
    "structure_dir",
    "bars_since_extreme",
    "touches",
    "body_atr",
    "close_loc",
    "vol_ratio",
    "compression",
)

_FEATURE_NAMES = (*_NUMERIC_FEATURES, "structure_dir")


@dataclass(frozen=True, slots=True)
class StructureSpec:
    """结构特征参数。"""

    lookback: int = 20
    atr_period: int = 8
    short_window: int = 10
    long_window: int = 40

    @property
    def min_index(self) -> int:
        return max(self.lookback, self.long_window) + self.atr_period + 2


DEFAULT_STRUCTURE_SPEC = StructureSpec()


@dataclass(frozen=True, slots=True)
class Features:
    """突破根之前（含当根）可观测的结构特征。"""

    breakout_margin_atr: float
    range_pos: float
    range_width_atr: float
    dist_level_atr: float
    structure_dir: float
    bars_since_extreme: float
    touches: float
    body_atr: float
    close_loc: float
    vol_ratio: float
    compression: float


@dataclass(frozen=True, slots=True)
class Sample:
    """一笔交易 + 入场时的结构特征。"""

    symbol: str
    entry_time: int
    direction: int
    bars: int
    gross: float
    net: float
    features: Features

    @property
    def is_win(self) -> bool:
        return self.net > 0.0

    def value(self, name: str) -> float:
        return float(getattr(self.features, name))


class SwingTimeline:
    """按 `confirm_index` 排序的摆动点时间线，回答"当时可见的最后两个摆动点"。"""

    def __init__(self, swings: Sequence[Swing]) -> None:
        ordered = sorted(swings, key=lambda swing: swing.confirm_index)
        self._confirm = np.array([s.confirm_index for s in ordered], dtype=np.int64)
        self._price = np.array([s.price for s in ordered], dtype=np.float64)
        self._index = np.array([s.index for s in ordered], dtype=np.int64)

    @classmethod
    def of(cls, swings: Sequence[Swing], kind: PivotKind) -> SwingTimeline:
        return cls([s for s in swings if s.kind is kind])

    def last(self, as_of: int) -> tuple[float, int] | None:
        position = bisect_right(self._confirm, as_of)
        if position == 0:
            return None
        return float(self._price[position - 1]), int(self._index[position - 1])

    def last_two(self, as_of: int) -> tuple[tuple[float, int] | None, tuple[float, int] | None]:
        position = bisect_right(self._confirm, as_of)
        latest = (float(self._price[position - 1]), int(self._index[position - 1])) if position else None
        earlier = (
            (float(self._price[position - 2]), int(self._index[position - 2]))
            if position >= 2
            else None
        )
        return latest, earlier


def extract_features(
    frame: pd.DataFrame,
    atr: NDArray[np.float64],
    index: int,
    direction: int,
    highs: SwingTimeline,
    lows: SwingTimeline,
    spec: StructureSpec = DEFAULT_STRUCTURE_SPEC,
) -> Features | None:
    """计算 `index` 这根突破根的结构特征；warmup 或数据不足时返回 None。"""
    if index < spec.min_index or index >= len(frame):
        return None
    atr_now = float(atr[index])
    if not np.isfinite(atr_now) or atr_now <= 0.0:
        return None

    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    open_ = frame["open"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)

    look = spec.lookback
    prior_high = float(high[index - look : index].max())
    prior_low = float(low[index - look : index].min())
    window_high = max(prior_high, float(high[index]))
    window_low = min(prior_low, float(low[index]))
    width = window_high - window_low

    extreme = prior_high if direction > 0 else prior_low
    margin = (close[index] - extreme) / atr_now if direction > 0 else (extreme - close[index]) / atr_now
    range_pos = (close[index] - window_low) / width if width > 0 else 0.5

    last_high, prev_high = highs.last_two(index)
    last_low, prev_low = lows.last_two(index)
    structure_dir = 0.0
    if last_high and prev_high and last_low and prev_low:
        high_up = last_high[0] > prev_high[0]
        low_up = last_low[0] > prev_low[0]
        if high_up and low_up:
            structure_dir = 1.0
        elif not high_up and not low_up:
            structure_dir = -1.0

    level = highs.last(index) if direction > 0 else lows.last(index)
    dist_level = (
        (level[0] - close[index]) / atr_now * direction if level is not None else float("nan")
    )

    prior = slice(index - look, index)
    if direction > 0:
        extreme_offset = int(np.argmax(high[prior]))
        touches = float(np.count_nonzero(high[prior] >= prior_high - _TOUCH_TOLERANCE_ATR * atr_now))
    else:
        extreme_offset = int(np.argmin(low[prior]))
        touches = float(np.count_nonzero(low[prior] <= prior_low + _TOUCH_TOLERANCE_ATR * atr_now))
    bars_since_extreme = float(look - extreme_offset)

    bar_range = float(high[index] - low[index])
    body = abs(float(close[index] - open_[index])) / atr_now
    close_loc = (float(close[index] - low[index]) / bar_range) if bar_range > 0 else 0.5
    mean_volume = float(volume[prior].mean())
    vol_ratio = float(volume[index] / mean_volume) if mean_volume > 0 else float("nan")

    short_width = float(
        high[index - spec.short_window : index + 1].max()
        - low[index - spec.short_window : index + 1].min()
    )
    long_high = float(high[index - spec.long_window : index].max())
    long_low = float(low[index - spec.long_window : index].min())
    long_width = max(long_high, float(high[index])) - min(long_low, float(low[index]))
    compression = short_width / long_width if long_width > 0 else float("nan")

    return Features(
        breakout_margin_atr=margin,
        range_pos=range_pos,
        range_width_atr=width / atr_now,
        dist_level_atr=dist_level,
        structure_dir=structure_dir,
        bars_since_extreme=bars_since_extreme,
        touches=touches,
        body_atr=body,
        close_loc=close_loc,
        vol_ratio=vol_ratio,
        compression=compression,
    )


def build_samples(
    symbol: str,
    frame: pd.DataFrame,
    trades: Sequence[Trade],
    spec: StructureSpec = DEFAULT_STRUCTURE_SPEC,
) -> list[Sample]:
    """给每笔交易附上入场时刻的结构特征。"""
    atr = atr_series(
        frame["high"].to_numpy(dtype=np.float64),
        frame["low"].to_numpy(dtype=np.float64),
        frame["close"].to_numpy(dtype=np.float64),
        period=spec.atr_period,
    )
    swings = detect_swings(frame, atr)
    highs = SwingTimeline.of(swings, PivotKind.HIGH)
    lows = SwingTimeline.of(swings, PivotKind.LOW)
    samples: list[Sample] = []
    for trade in trades:
        features = extract_features(
            frame, atr, trade.entry_index, trade.direction, highs, lows, spec
        )
        if features is None:
            continue
        samples.append(
            Sample(
                symbol=symbol,
                entry_time=trade.entry_time,
                direction=trade.direction,
                bars=trade.bars,
                gross=trade.gross,
                net=trade.net,
                features=features,
            )
        )
    return samples


@dataclass(frozen=True, slots=True)
class Bin:
    """一个特征分箱的统计。"""

    label: str
    trades: int
    win_rate: float
    gross: float
    net: float
    duration: float


def _bin(label: str, samples: Sequence[Sample]) -> Bin:
    n = len(samples)
    if n == 0:
        return Bin(label=label, trades=0, win_rate=0.0, gross=0.0, net=0.0, duration=0.0)
    gross = np.array([s.gross for s in samples], dtype=np.float64)
    net = np.array([s.net for s in samples], dtype=np.float64)
    return Bin(
        label=label,
        trades=n,
        win_rate=float((net > 0.0).mean()),
        gross=float(gross.mean()),
        net=float(net.mean()),
        duration=float(np.mean([s.bars for s in samples])),
    )


def quintile_bins(samples: Sequence[Sample], name: str) -> list[Bin]:
    """按特征五分位分箱；NaN 归入单独一档。"""
    values = np.array([s.value(name) for s in samples], dtype=np.float64)
    finite = np.isfinite(values)
    bins: list[Bin] = []
    if finite.any():
        edges = np.quantile(values[finite], [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
        edges = np.unique(edges)
        for position in range(len(edges) - 1):
            low, high = float(edges[position]), float(edges[position + 1])
            selected = [
                s
                for s, v in zip(samples, values, strict=True)
                if np.isfinite(v) and low <= v <= high
            ]
            bins.append(_bin(f"[{low:.4g}, {high:.4g}]", selected))
    missing = [s for s, v in zip(samples, values, strict=True) if not np.isfinite(v)]
    if missing:
        bins.append(_bin("缺失", missing))
    return bins


def structure_bins(samples: Sequence[Sample]) -> list[Bin]:
    """按摆动结构方向分桶：+1 高低点同步抬升 / -1 同步下移 / 0 交错。"""
    labels = {1.0: "HH+HL", -1.0: "LH+LL", 0.0: "交错"}
    return [
        _bin(label, [s for s in samples if s.value("structure_dir") == value])
        for value, label in labels.items()
    ]


def median_table(samples: Sequence[Sample], name: str) -> tuple[float, float, float, float]:
    """返回 (盈利单中位数, 亏损单中位数, 盈利单 IQR 宽度, 亏损单 IQR 宽度)。"""
    winners = np.array([s.value(name) for s in samples if s.is_win], dtype=np.float64)
    losers = np.array([s.value(name) for s in samples if not s.is_win], dtype=np.float64)
    winners = winners[np.isfinite(winners)]
    losers = losers[np.isfinite(losers)]
    if winners.size == 0 or losers.size == 0:
        nan = float("nan")
        return (nan, nan, nan, nan)

    def iqr(values: NDArray[np.float64]) -> float:
        return float(np.quantile(values, 0.75) - np.quantile(values, 0.25))

    return (
        float(np.median(winners)),
        float(np.median(losers)),
        iqr(winners),
        iqr(losers),
    )


def _pct(value: float) -> str:
    return f"{value * 100:+.3f}%"


def _markdown(
    samples: Sequence[Sample],
    *,
    span: tuple[datetime, datetime],
    holdout: str,
) -> str:
    winners = [s for s in samples if s.is_win]
    lines = [
        "# 突破前价格结构：盈利单 vs 亏损单",
        "",
        f"- 区间：{span[0].date()} → {span[1].date()}",
        f"- 样本：{len(samples)} 笔（盈利 {len(winners)}，亏损 {len(samples) - len(winners)}）",
        f"- holdout 切分点：{holdout}",
        "",
        "## 盈利单与亏损单的结构中位数",
        "",
        "| 特征 | 盈利中位 | 亏损中位 | 盈利 IQR | 亏损 IQR |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name in _FEATURE_NAMES:
        w_med, l_med, w_iqr, l_iqr = median_table(samples, name)
        lines.append(f"| {name} | {w_med:.4g} | {l_med:.4g} | {w_iqr:.4g} | {l_iqr:.4g} |")

    lines += ["", "## 结构方向", "", "| 分桶 | 笔数 | 胜率 | 均值(净) | 平均持仓 |", "| --- | --- | --- | --- | --- |"]
    for item in structure_bins(samples):
        lines.append(
            f"| {item.label} | {item.trades} | {item.win_rate:.1%} | {_pct(item.net)} | {item.duration:.0f} 根 |"
        )

    for name in _NUMERIC_FEATURES:
        lines += [
            "",
            f"## {name} 五分位",
            "",
            "| 分箱 | 笔数 | 胜率 | 均值(毛) | 均值(净) | 平均持仓 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for item in quintile_bins(samples, name):
            lines.append(
                f"| {item.label} | {item.trades} | {item.win_rate:.1%} | "
                f"{_pct(item.gross)} | {_pct(item.net)} | {item.duration:.0f} 根 |"
            )
    lines.append("")
    return "\n".join(lines)


def _payload(
    samples: Sequence[Sample],
    *,
    span: tuple[datetime, datetime],
    holdout: str,
    split: dict[str, list[Bin]],
) -> dict[str, object]:
    return {
        "start": span[0].isoformat(),
        "end": span[1].isoformat(),
        "holdout_start": holdout,
        "samples": len(samples),
        "winners": sum(1 for s in samples if s.is_win),
        "medians": {
            name: dict(zip(("winner", "loser", "winner_iqr", "loser_iqr"), median_table(samples, name), strict=True))
            for name in _FEATURE_NAMES
        },
        "structure": [asdict(item) for item in structure_bins(samples)],
        "quintiles": {
            name: [asdict(item) for item in quintile_bins(samples, name)]
            for name in _NUMERIC_FEATURES
        },
        "train_holdout": {name: [asdict(item) for item in bins] for name, bins in split.items()},
    }


def _print_bins(title: str, bins: Sequence[Bin]) -> None:
    print(f"\n{title}")
    print(f"{'分箱':<22}{'笔数':>7}{'胜率':>8}{'毛均值':>10}{'净均值':>10}{'持仓':>7}")
    for item in bins:
        print(
            f"{item.label:<22}{item.trades:>7}{item.win_rate:>7.1%}"
            f"{_pct(item.gross):>10}{_pct(item.net):>10}{item.duration:>6.0f}"
        )


def _best_quintile_holdout(
    samples: Sequence[Sample], name: str, split_time: datetime
) -> tuple[Bin, Bin] | None:
    """训练段最好的分箱，在 holdout 段的表现（按同样分位边界重算）。"""
    train = [s for s in samples if datetime.fromtimestamp(s.entry_time, tz=UTC) < split_time]
    test = [s for s in samples if datetime.fromtimestamp(s.entry_time, tz=UTC) >= split_time]
    if len(train) < _STATS.min_samples or len(test) < _STATS.min_samples:
        return None
    train_bins = quintile_bins(train, name)
    if not train_bins:
        return None
    best = max(train_bins, key=lambda item: item.net)
    values = [s.value(name) for s in train if np.isfinite(s.value(name))]
    if not values:
        return None
    quantiles = np.quantile(np.array(values, dtype=np.float64), [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    position = train_bins.index(best)
    if position >= len(quantiles) - 1:
        return None
    low, high = float(quantiles[position]), float(quantiles[position + 1])
    subset = [
        s
        for s in test
        if np.isfinite(s.value(name)) and low <= s.value(name) <= high
    ]
    return best, _bin(best.label, subset)


def main(
    symbols: Sequence[str] = SYMBOLS,
    *,
    start: str = _START,
    end: datetime | None = None,
    cache_dir: Path = _CACHE_DIR,
) -> None:
    end_at = end or datetime.now(tz=UTC)
    span = (
        datetime.fromisoformat(start).replace(tzinfo=UTC),
        end_at,
    )
    split_time = datetime.fromisoformat(_HOLDOUT_START).replace(tzinfo=UTC)
    samples: list[Sample] = []
    for symbol in symbols:
        frame = load_5m(symbol, *span, cache_dir=cache_dir)
        trades = build_trades(symbol, frame)
        samples.extend(build_samples(symbol, frame, trades))
    print(f"样本 {len(samples)} 笔（盈利 {sum(1 for s in samples if s.is_win)}）")

    for name in _NUMERIC_FEATURES:
        _print_bins(f"{name} 五分位", quintile_bins(samples, name))
    _print_bins("结构方向", structure_bins(samples))
    print("\n盈利单 vs 亏损单中位数")
    for name in _FEATURE_NAMES:
        w_med, l_med, _, _ = median_table(samples, name)
        print(f"  {name:<22} 盈利 {w_med:>9.4g}   亏损 {l_med:>9.4g}")

    print("\n训练段最优分箱 → holdout 表现")
    split: dict[str, list[Bin]] = {}
    for name in _NUMERIC_FEATURES:
        outcome = _best_quintile_holdout(samples, name, split_time)
        if outcome is None:
            continue
        best, held = outcome
        split[name] = [best, held]
        print(
            f"  {name:<22} 训练 {_pct(best.net)} (n={best.trades}) → "
            f"holdout {_pct(held.net)} (n={held.trades})"
        )

    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = _payload(samples, span=span, holdout=_HOLDOUT_START, split=split)
    (path := _OUTPUT_DIR / "ALPHA_BREAKOUT_STRUCTURE.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    path.with_suffix(".md").write_text(
        _markdown(samples, span=span, holdout=_HOLDOUT_START), encoding="utf-8"
    )
    print(f"written: {path}")


if __name__ == "__main__":
    main()
