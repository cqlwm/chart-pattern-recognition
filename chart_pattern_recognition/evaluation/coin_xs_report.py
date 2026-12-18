"""COIN 24h 排序横截面：探索性、组合级、按时间块 bootstrap。

这不是策略回测，也不进台账。它只回答：

> 在每个 24h 调仓点，按过去 24h 收益分成十分位，做多输家、做空赢家，
> 下一段 24h 的多空收益是多少？扣掉双边成本后还剩多少？

口径写在 `.memory/43-universe-census.md` 第八节与报告头部；参数在 `XsSpec`
里冻结。结论只能写成“探索性线索”，不得写成候选或 edge。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..research.stats import block_bootstrap_ci
from .coin_panel_report import Panel, eligibility

__all__ = [
    "PeriodResult",
    "XsReport",
    "XsSpec",
    "YearResult",
    "cross_section",
    "load_panel",
    "main",
    "rebalance_indices",
    "render_markdown",
    "write_report",
]

SCHEMA = "coin-xs-v1"
PANEL_DIR = Path(".data/panels")
OUTPUT_DIR = Path(".data/trade-review")


@dataclass(frozen=True, slots=True)
class XsSpec:
    """冻结的排序规则；改动任一参数即新版本。"""

    every_bars: int = 6
    lookback: int = 6
    hold: int = 6
    min_per_side: int = 5
    quantile: float = 0.1
    cost_per_leg: float = 0.0014
    block_days: int = 30

    def __post_init__(self) -> None:
        for name in ("every_bars", "lookback", "hold", "min_per_side"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} 必须 >= 1")
        if not 0.0 < self.quantile < 0.5:
            raise ValueError(f"quantile 必须在 (0,0.5)，实际 {self.quantile}")
        if self.cost_per_leg < 0.0:
            raise ValueError("cost_per_leg 不能为负")
        if self.block_days < 1:
            raise ValueError("block_days 必须 >= 1")


@dataclass(frozen=True, slots=True)
class PeriodResult:
    """一个调仓点的多空结果。"""

    time: int
    n_eligible: int
    long_n: int
    short_n: int
    long_return: float
    short_return: float
    gross: float
    net: float


@dataclass(frozen=True, slots=True)
class YearResult:
    """一年的多空结果；用于判断符号是否跨 regime 稳定。"""

    year: int
    periods: int
    mean_gross: float
    mean_net: float
    mean_long: float
    mean_short: float


@dataclass(frozen=True, slots=True)
class XsReport:
    """横截面描述检验的完整产物。"""

    n_periods: int
    mean_gross: float
    mean_net: float
    ci_low: float
    ci_high: float
    t_stat: float
    win_rate: float
    mean_long: float
    mean_short: float
    avg_eligible: float
    periods: tuple[PeriodResult, ...]
    yearly: tuple[YearResult, ...]
    generated_at: str


def rebalance_indices(
    times: Sequence[int] | NDArray[np.int64],
    *,
    every_bars: int,
    lookback: int,
    hold: int,
) -> list[int]:
    """按绝对下标锚定 24h 调仓点；跳过回看/持有不足的两端。"""
    if every_bars < 1 or lookback < 1 or hold < 1:
        raise ValueError("every_bars / lookback / hold 必须 >= 1")
    return [
        index
        for index in range(lookback, len(times) - hold)
        if index % every_bars == 0
    ]


def cross_section(
    panel: Panel,
    mask: NDArray[np.bool_],
    *,
    spec: XsSpec | None = None,
) -> XsReport:
    """做多过去 24h 输家、做空赢家；逐调仓点独立，不重叠持有。"""
    rule = spec or XsSpec()
    if mask.shape != panel.close.shape:
        raise ValueError(
            f"mask 形状 {mask.shape} 与 close {panel.close.shape} 不一致"
        )
    periods: list[PeriodResult] = []
    for index in rebalance_indices(
        panel.times,
        every_bars=rule.every_bars,
        lookback=rule.lookback,
        hold=rule.hold,
    ):
        past = panel.close[index - rule.lookback]
        now = panel.close[index]
        future = panel.close[index + rule.hold]
        valid = (
            mask[index]
            & np.isfinite(past)
            & np.isfinite(now)
            & np.isfinite(future)
            & (past > 0.0)
            & (now > 0.0)
        )
        picked = np.flatnonzero(valid)
        if picked.size < 2 * rule.min_per_side:
            continue
        side = max(
            rule.min_per_side,
            int(np.floor(picked.size * rule.quantile)),
        )
        if 2 * side > picked.size:
            continue
        trailing = now[picked] / past[picked] - 1.0
        forward = future[picked] / now[picked] - 1.0
        order = np.argsort(trailing, kind="stable")
        long_side = order[:side]
        short_side = order[-side:]
        long_return = float(forward[long_side].mean())
        short_return = float(forward[short_side].mean())
        gross = long_return - short_return
        periods.append(
            PeriodResult(
                time=int(panel.times[index]),
                n_eligible=int(picked.size),
                long_n=int(side),
                short_n=int(side),
                long_return=long_return,
                short_return=short_return,
                gross=gross,
                net=gross - 2.0 * rule.cost_per_leg,
            )
        )
    return _report(tuple(periods), rule)


def render_markdown(report: XsReport) -> str:
    """渲染探索性报告；先写定位与偏差，再给数字。"""
    rule = XsSpec()
    lines = [
        "# COIN 24h 排序横截面（探索性）",
        "",
        f"- 口径：`.memory/43-universe-census.md` 第八节（`{SCHEMA}`）",
        f"- 生成于 {report.generated_at}",
        "- **探索性，不是证据。** 不进台账、不写成候选、不接 paper/live。",
        "- **survivor-conditional**：面板来自当前 exchangeInfo；退市品种不在样本里。",
        "- **无资金费**：结果未扣永续资金费；空头/多头腿的真实成本取决于资金费率。",
        "- **无点差**：成本按每腿 14bp 往返估计，未按品种区分流动性。",
        "",
        "## 规则（冻结）",
        "",
        f"- 调仓：每 {rule.every_bars} 根 4h（24h），回看 {rule.lookback} 根；",
        f"- 排序：过去 24h 收益，取上下各 {rule.quantile:.0%}（至少 {rule.min_per_side} 个）；",
        "- 组合：做多输家、做空赢家，等权、美元中性；",
        f"- 持有：{rule.hold} 根 4h；成本：每腿 {rule.cost_per_leg:.2%} 往返；",
        f"- CI：时间块 bootstrap，块长 {rule.block_days} 天。",
        "",
        "## 结果",
        "",
        "| 项 | 数值 |",
        "| --- | ---: |",
        f"| 调仓期数 | {report.n_periods} |",
        f"| 平均可用品种 | {report.avg_eligible:.1f} |",
        f"| 毛均值 | {report.mean_gross:+.3%} |",
        f"| 净均值 | **{report.mean_net:+.3%}** |",
        f"| 净 95% CI | [{report.ci_low:+.3%}, {report.ci_high:+.3%}] |",
        f"| t 值 | {report.t_stat:+.2f} |",
        f"| 净胜率 | {report.win_rate:.1%} |",
        f"| 多头腿均值 | {report.mean_long:+.3%} |",
        f"| 空头腿均值 | {report.mean_short:+.3%} |",
        f"| 每腿毛均值 | {report.mean_gross / 2.0:+.3%} |",
        "",
        "## 分年",
        "",
        "| 年份 | 调仓期数 | 毛均值 | 净均值 | 多头腿 | 空头腿 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in report.yearly:
        lines.append(
            f"| {row.year} | {row.periods} | {row.mean_gross:+.3%} | "
            f"{row.mean_net:+.3%} | {row.mean_long:+.3%} | "
            f"{row.mean_short:+.3%} |"
        )
    lines += [
        "",
        "## 判读",
        "",
        "- 这是单因子、单参数的组合级描述，不是策略回测；没有资金费、没有冲击模型。",
        "- 面板只含“今天成交额 top 100”的 COIN，存在选择偏差与存活偏差；",
        "  不能把正号读成“全市场可交易”。",
        "- 4h 调仓 + 24h 持有，期数有限；CI 只按时间块校正，不校正品种间相关。",
        (
            f"- 每腿毛均值只有 {abs(report.mean_gross) / 2.0:.2%}，"
            "与每腿 14bp 往返成本同量级；成本先于统计显著性决定这类信号能否交易。"
        ),
        "- 分年表是稳定性检查：若毛均值的符号在年份间翻转，就不存在可交易的横截面溢价。",
        "- 若净均值为正，下一步只能是：补资金费/点差、换独立窗口或前向 paper；",
        "  不得直接写策略。",
    ]
    return "\n".join(lines) + "\n"


def write_report(
    report: XsReport, directory: Path = OUTPUT_DIR
) -> Path:
    """写 Markdown 与 JSON，返回 Markdown 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "COIN_XS_24H.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "generated_at": report.generated_at,
                "n_periods": report.n_periods,
                "mean_gross": report.mean_gross,
                "mean_net": report.mean_net,
                "ci_net": [report.ci_low, report.ci_high],
                "t_stat": report.t_stat,
                "win_rate": report.win_rate,
                "mean_long": report.mean_long,
                "mean_short": report.mean_short,
                "avg_eligible": report.avg_eligible,
                "yearly": [
                    {
                        "year": row.year,
                        "periods": row.periods,
                        "mean_gross": row.mean_gross,
                        "mean_net": row.mean_net,
                        "mean_long": row.mean_long,
                        "mean_short": row.mean_short,
                    }
                    for row in report.yearly
                ],
                "periods": [
                    {
                        "time": item.time,
                        "n_eligible": item.n_eligible,
                        "long_n": item.long_n,
                        "short_n": item.short_n,
                        "long_return": item.long_return,
                        "short_return": item.short_return,
                        "gross": item.gross,
                        "net": item.net,
                    }
                    for item in report.periods
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def load_panel(directory: Path = PANEL_DIR) -> Panel:
    """读回 `write_panel` 的宽表与 manifest。"""
    close = _read_frame(directory / "coin_4h_close.parquet")
    volume = _read_frame(directory / "coin_4h_quote_volume.parquet")
    manifest_obj: object = json.loads(
        (directory / "coin_4h_manifest.json").read_text(encoding="utf-8")
    )
    if not isinstance(manifest_obj, dict):
        raise TypeError("panel manifest 不是对象")
    manifest = {
        str(key): value
        for key, value in cast(dict[object, object], manifest_obj).items()
    }
    symbols_raw = manifest.get("symbols")
    onboard_raw = manifest.get("onboard_s")
    if not isinstance(symbols_raw, list) or not isinstance(onboard_raw, list):
        raise TypeError("panel manifest 缺少 symbols / onboard_s")
    symbols = tuple(str(item) for item in cast(list[object], symbols_raw))
    onboard = np.asarray(cast(list[object], onboard_raw), dtype=np.int64)
    if onboard.size != len(symbols):
        raise ValueError("panel manifest 的 onboard_s 长度不匹配")
    times = close["time"].to_numpy(dtype=np.int64)
    return Panel(
        times=times,
        symbols=symbols,
        close=close[list(symbols)].to_numpy(dtype=np.float64),
        quote_volume=volume[list(symbols)].to_numpy(dtype=np.float64),
        onboard_s=onboard,
    )


def main() -> None:
    panel = load_panel()
    mask = eligibility(panel)
    report = cross_section(panel, mask)
    path = write_report(report)
    print(f"written: {path}")
    print(
        f"periods {report.n_periods} eligible {report.avg_eligible:.1f} "
        f"gross {report.mean_gross:+.3%} net {report.mean_net:+.3%} "
        f"CI [{report.ci_low:+.3%},{report.ci_high:+.3%}] "
        f"t {report.t_stat:+.2f}"
    )


def _report(
    periods: tuple[PeriodResult, ...], rule: XsSpec
) -> XsReport:
    if not periods:
        return XsReport(
            n_periods=0,
            mean_gross=0.0,
            mean_net=0.0,
            ci_low=0.0,
            ci_high=0.0,
            t_stat=0.0,
            win_rate=0.0,
            mean_long=0.0,
            mean_short=0.0,
            avg_eligible=0.0,
            periods=(),
            yearly=(),
            generated_at=datetime.now(UTC).isoformat(),
        )
    gross = np.asarray([item.gross for item in periods], dtype=np.float64)
    net = np.asarray([item.net for item in periods], dtype=np.float64)
    mean_net = float(net.mean())
    if net.size > 1:
        se = float(net.std(ddof=1) / math.sqrt(net.size))
        t_stat = mean_net / se if se > 0.0 else 0.0
    else:
        t_stat = 0.0
    low, high = block_bootstrap_ci(
        [(item.time, item.net) for item in periods],
        block_seconds=rule.block_days * 86_400,
        seed=7,
    )
    return XsReport(
        n_periods=len(periods),
        mean_gross=float(gross.mean()),
        mean_net=mean_net,
        ci_low=low,
        ci_high=high,
        t_stat=t_stat,
        win_rate=float((net > 0.0).mean()),
        mean_long=float(
            np.mean([item.long_return for item in periods])
        ),
        mean_short=float(
            np.mean([item.short_return for item in periods])
        ),
        avg_eligible=float(
            np.mean([item.n_eligible for item in periods])
        ),
        periods=periods,
        yearly=_yearly(periods),
        generated_at=datetime.now(UTC).isoformat(),
    )


def _yearly(periods: Sequence[PeriodResult]) -> tuple[YearResult, ...]:
    grouped: dict[int, list[PeriodResult]] = {}
    for item in periods:
        year = datetime.fromtimestamp(item.time, UTC).year
        grouped.setdefault(year, []).append(item)
    return tuple(
        YearResult(
            year=year,
            periods=len(rows),
            mean_gross=float(np.mean([row.gross for row in rows])),
            mean_net=float(np.mean([row.net for row in rows])),
            mean_long=float(np.mean([row.long_return for row in rows])),
            mean_short=float(np.mean([row.short_return for row in rows])),
        )
        for year, rows in sorted(grouped.items())
    )


def _read_frame(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"面板文件不存在：{path}")
    return pd.read_parquet(path)


if __name__ == "__main__":
    main()
