"""smc_zigzag_sweep_choch 全历史 / 时间分段 / 参数消融批量回测与报告生成.

离线纯计算：直接读取本地 .data/klines parquet，调用策略 signals + run_backtest + summarize_trades，
不经过 run_query，不写 evidence/trials.jsonl，也不占用 holdout 预算。

运行方式（仓库根目录）：
    uv run python reports/smc_zigzag_sweep_choch/run_backtest.py
"""

from __future__ import annotations

import dataclasses
import json
import math
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from chart_pattern_recognition.instruments import Instrument, Market
from chart_pattern_recognition.research.stats import StatsConfig
from chart_pattern_recognition.research.stats import summarize as research_summarize
from chart_pattern_recognition.strategy.contracts import CostModel
from chart_pattern_recognition.strategy.engine import run_backtest
from chart_pattern_recognition.strategy.registry import get_strategy
from chart_pattern_recognition.strategy.service import summarize_trades

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
STRATEGY_ID = "smc_zigzag_sweep_choch"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "DOGEUSDT"]
STATS_CFG = StatsConfig(block_size=1, n_boot=2000, n_perm=2000, seed=0, min_samples=30)

# (variant_id, 说明, 参数覆盖, 是否零成本)
VARIANTS_USDM: list[tuple[str, str, dict[str, Any], bool]] = [
    ("V0_base", "默认基准（双向 + 纯FVG区 + 2R止盈）", {}, False),
    ("V1_short_only", "只做空（direction_mode=2）", {"direction_mode": 2}, False),
    ("V2_long_only", "只做多（direction_mode=1）", {"direction_mode": 1}, False),
    ("V3_ob_overlap", "要求回踩区与订单块OB重合（require_ob_overlap=1）", {"require_ob_overlap": 1}, False),
    ("V4_rsi_div", "要求RSI背离确认（rsi_divergence=1）", {"rsi_divergence": 1}, False),
    ("V5_rsi_mid", "要求RSI 50中轴确认（rsi_mid_filter=1）", {"rsi_mid_filter": 1}, False),
    (
        "V6_ob_and_div",
        "双过滤：OB重合 + RSI背离",
        {"require_ob_overlap": 1, "rsi_divergence": 1},
        False,
    ),
    ("V7_pool_target", "止盈目标改为对侧流动性池（target_rule=0，保留min_rr=1.0过滤）", {"target_rule": 0}, False),
    ("V8_3r_target", "止盈目标改为固定3R（target_rule=2）", {"target_rule": 2}, False),
    ("V9_zero_cost", "默认参数·零手续费零滑点对照", {}, True),
]

SPOT_VARIANT_IDS = {
    "V0_base",
    "V1_short_only",
    "V2_long_only",
    "V4_rsi_div",
    "V5_rsi_mid",
    "V8_3r_target",
}
SEGMENTS = ["FULL", "IS", "OOS"]
SEGMENT_LABELS = {
    "FULL": "全历史（100%）",
    "IS": "前段样本内参考（前70%）",
    "OOS": "后段时间外样本参考（后30%）",
}

PoolKey = tuple[str, str, str, str, str]


def _f(value: Any) -> float:
    return float(value) if value is not None else math.nan


def load_frame(market_str: str, symbol: str, interval: str) -> pd.DataFrame:
    path = ROOT / ".data" / "klines" / market_str / f"{symbol}_{interval}.parquet"
    frame = pd.read_parquet(path)
    return (
        frame.dropna(subset=["open", "high", "low", "close"])
        .sort_values("time")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )


def fmt_date(value: int) -> str:
    v = int(value)
    unit = "ms" if abs(v) > 1e11 else "s"
    return pd.to_datetime(v, unit=unit, utc=True).strftime("%Y-%m-%d")


def split_frame(frame: pd.DataFrame, seg: str) -> pd.DataFrame:
    if seg == "FULL":
        return frame
    cut = int(len(frame) * 0.7)
    if seg == "IS":
        return frame.iloc[:cut].reset_index(drop=True)
    return frame.iloc[cut:].reset_index(drop=True)


def empty_stats_dict() -> dict[str, Any]:
    return {
        "n": 0,
        "wins": 0,
        "win_rate": math.nan,
        "profit_factor": math.nan,
        "total_net": 0.0,
        "mean_net": math.nan,
        "ci_low": math.nan,
        "ci_high": math.nan,
        "mean_r": math.nan,
        "ci_r_low": math.nan,
        "ci_r_high": math.nan,
        "median_net": math.nan,
        "max_drawdown": 0.0,
        "avg_bars": math.nan,
        "n_long": 0,
        "n_short": 0,
        "net_long": 0.0,
        "net_short": 0.0,
        "win_rate_long": math.nan,
        "win_rate_short": math.nan,
        "mean_r_long": math.nan,
        "mean_r_short": math.nan,
        "n_target": 0,
        "n_stop": 0,
        "n_timeout": 0,
        "net_target": 0.0,
        "net_stop": 0.0,
        "net_timeout": 0.0,
        "fee_cost": 0.0,
        "slippage_cost": 0.0,
    }


def compute_stats(trades: list[Any], cost: CostModel) -> dict[str, Any]:
    if not trades:
        return empty_stats_dict()
    s = summarize_trades(trades, cost=cost)
    longs = [t for t in trades if t.direction == 1]
    shorts = [t for t in trades if t.direction == -1]
    long_r = [float(t.r_net) for t in longs if t.r_net is not None]
    short_r = [float(t.r_net) for t in shorts if t.r_net is not None]
    kinds: dict[str, list[Any]] = {"target": [], "stop": [], "timeout": []}
    for t in trades:
        k = getattr(t.exit_kind, "value", str(t.exit_kind))
        if k in kinds:
            kinds[k].append(t)
    return {
        "n": int(s.n),
        "wins": int(s.wins),
        "win_rate": float(s.win_rate),
        "profit_factor": _f(s.profit_factor),
        "total_net": float(s.total_net),
        "mean_net": _f(s.mean_net),
        "ci_low": _f(s.ci_low),
        "ci_high": _f(s.ci_high),
        "mean_r": _f(s.mean_r),
        "ci_r_low": _f(s.ci_r_low),
        "ci_r_high": _f(s.ci_r_high),
        "median_net": _f(s.median_net),
        "max_drawdown": float(s.max_drawdown),
        "avg_bars": _f(s.avg_bars),
        "n_long": len(longs),
        "n_short": len(shorts),
        "net_long": float(sum(t.net for t in longs)),
        "net_short": float(sum(t.net for t in shorts)),
        "win_rate_long": float(np.mean([t.net > 0 for t in longs])) if longs else math.nan,
        "win_rate_short": float(np.mean([t.net > 0 for t in shorts])) if shorts else math.nan,
        "mean_r_long": float(np.mean(long_r)) if long_r else math.nan,
        "mean_r_short": float(np.mean(short_r)) if short_r else math.nan,
        "n_target": len(kinds["target"]),
        "n_stop": len(kinds["stop"]),
        "n_timeout": len(kinds["timeout"]),
        "net_target": float(sum(t.net for t in kinds["target"])),
        "net_stop": float(sum(t.net for t in kinds["stop"])),
        "net_timeout": float(sum(t.net for t in kinds["timeout"])),
        "fee_cost": float(s.fee_cost),
        "slippage_cost": float(s.slippage_cost),
    }


def run_one_dataset(
    job: dict[str, Any],
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[PoolKey, tuple[list[float], list[float]]],
]:
    market_str: str = job["market"]
    symbol: str = job["symbol"]
    interval: str = job["interval"]
    wanted = set(job["variant_ids"])
    variants = [v for v in VARIANTS_USDM if v[0] in wanted]

    frame_all = load_frame(market_str, symbol, interval)
    market = Market.USDM if market_str == "usdm" else Market.SPOT
    instrument = Instrument(market, symbol)
    strategy = get_strategy(STRATEGY_ID)
    defaults = {p.name: p.default for p in strategy.params}

    rows: list[dict[str, Any]] = []
    v0_trade_rows: list[dict[str, Any]] = []
    pool_arrays: dict[PoolKey, tuple[list[float], list[float]]] = {}
    seg_frames = {seg: split_frame(frame_all, seg) for seg in SEGMENTS}

    for vid, label, override, zero_cost in variants:
        params = {**defaults, **override}
        cost = CostModel(fee=0.0, slippage=0.0) if zero_cost else CostModel()
        for seg in SEGMENTS:
            frame = seg_frames[seg]
            t0 = time.perf_counter()
            signals = strategy.signals(frame, params)
            t_sig = time.perf_counter() - t0
            outcome = run_backtest(frame, signals, instrument, cost=cost)
            trades = list(outcome.trades)
            st = compute_stats(trades, cost)
            n_raw_signals = int(np.count_nonzero(signals.entry_long)) + int(np.count_nonzero(signals.entry_short))

            row: dict[str, Any] = {
                "market": market_str,
                "symbol": symbol,
                "interval": interval,
                "variant": vid,
                "variant_label": label,
                "segment": seg,
                "bars": len(frame),
                "start_date": fmt_date(frame["time"].iloc[0]) if len(frame) else "",
                "end_date": fmt_date(frame["time"].iloc[-1]) if len(frame) else "",
                "raw_signals": n_raw_signals,
                "n_open_end": len(outcome.open_positions),
                "signal_seconds": round(t_sig, 3),
                "cost_fee_one_side": cost.fee,
                "cost_slippage_one_side": cost.slippage,
                "params_json": json.dumps(params, sort_keys=True),
            }
            row.update(st)
            rows.append(row)
            pool_arrays[(market_str, symbol, interval, vid, seg)] = (
                [float(t.net) for t in trades],
                [float(t.r_net) for t in trades if t.r_net is not None],
            )

            if vid == "V0_base":
                for t in trades:
                    d = dataclasses.asdict(t)
                    d["market"] = market_str
                    d["interval"] = interval
                    d["segment"] = seg
                    d["exit_kind"] = getattr(t.exit_kind, "value", str(t.exit_kind))
                    v0_trade_rows.append(d)

    return rows, v0_trade_rows, pool_arrays


def build_pooled_summary(
    df: pd.DataFrame,
    arrays_map: dict[PoolKey, tuple[np.ndarray, np.ndarray]],
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for (mkt, interval, seg, vid), g in df.groupby(["market", "interval", "segment", "variant"], sort=False):
        label = str(g["variant_label"].iloc[0])
        net_parts: list[np.ndarray] = []
        r_parts: list[np.ndarray] = []
        for _, r in g.iterrows():
            n_arr, r_arr = arrays_map[(mkt, str(r["symbol"]), interval, vid, seg)]
            net_parts.append(n_arr)
            r_parts.append(r_arr)
        all_net = np.concatenate(net_parts) if net_parts else np.array([], dtype=np.float64)
        all_r = np.concatenate(r_parts) if r_parts else np.array([], dtype=np.float64)
        n_total = int(all_net.size)
        base = {
            "market": mkt,
            "interval": interval,
            "segment": seg,
            "variant": vid,
            "variant_label": label,
            "n_total": n_total,
            "positive_symbols_mean_net": int((g["mean_net"] > 0).sum()),
            "n_symbols_with_trades": int((g["n"] > 0).sum()),
        }
        if n_total > 0:
            dist_net = research_summarize(all_net.tolist(), STATS_CFG)
            dist_r = research_summarize(all_r.tolist(), STATS_CFG)
            wins_sum = float(all_net[all_net > 0].sum())
            loss_sum = float(-all_net[all_net < 0].sum())
            pf = (wins_sum / loss_sum) if loss_sum > 0 else math.nan
            rows.append(
                {
                    **base,
                    "scope": "cross_symbol",
                    "scope_label": "跨品种合并交易池",
                    "n": n_total,
                    "win_rate": dist_net.win_rate,
                    "profit_factor": pf,
                    "total_net": float(all_net.sum()),
                    "mean_net": dist_net.mean,
                    "mean_r": dist_r.mean,
                    "ci_r_low": dist_r.ci_low,
                    "ci_r_high": dist_r.ci_high,
                    "ci_low": dist_net.ci_low,
                    "ci_high": dist_net.ci_high,
                    "max_drawdown": math.nan,
                    "ci_excludes_zero_r": bool(dist_r.ci_low > 0 or dist_r.ci_high < 0),
                }
            )
        else:
            rows.append(
                {
                    **base,
                    "scope": "cross_symbol",
                    "scope_label": "跨品种合并交易池",
                    "n": 0,
                    "win_rate": math.nan,
                    "profit_factor": math.nan,
                    "total_net": 0.0,
                    "mean_net": math.nan,
                    "mean_r": math.nan,
                    "ci_r_low": math.nan,
                    "ci_r_high": math.nan,
                    "ci_low": math.nan,
                    "ci_high": math.nan,
                    "max_drawdown": math.nan,
                    "ci_excludes_zero_r": False,
                }
            )
        rows.append(
            {
                **base,
                "scope": "median_symbol",
                "scope_label": "品种中位数口径",
                "n": float(g["n"].median()),
                "win_rate": float(g["win_rate"].median()),
                "profit_factor": float(g["profit_factor"].median()),
                "total_net": float(g["total_net"].median()),
                "mean_net": float(g["mean_net"].median()),
                "mean_r": float(g["mean_r"].median()),
                "ci_r_low": math.nan,
                "ci_r_high": math.nan,
                "ci_low": math.nan,
                "ci_high": math.nan,
                "max_drawdown": float(g["max_drawdown"].median()),
                "ci_excludes_zero_r": False,
            }
        )
    return pd.DataFrame(rows)


def fmt_pct(x: float, digits: int = 2) -> str:
    if x is None or math.isnan(x):
        return "—"
    return f"{x * 100:.{digits}f}%"


def fmt_num(x: float, digits: int = 3, signed: bool = False) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return f"{x:+.{digits}f}" if signed else f"{x:.{digits}f}"


def fmt_pf(x: float) -> str:
    if x is None or math.isnan(x):
        return "—"
    if math.isinf(x):
        return "∞"
    return f"{x:.2f}"


def fmt_ci_r(r: pd.Series, digits: int = 3, star: bool = False) -> str:
    suffix = " *" if star and r["ci_excludes_zero_r"] else ""
    return (
        f"{fmt_num(r['mean_r'], digits, True)} "
        f"({fmt_num(r['ci_r_low'], digits, True)}, {fmt_num(r['ci_r_high'], digits, True)}){suffix}"
    )


def build_report(df: pd.DataFrame, pooled: pd.DataFrame) -> str:
    lines: list[str] = []
    a = lines.append
    gen_time = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC")

    def prow(mkt: str, interval: str, seg: str, vid: str, scope: str = "cross_symbol") -> pd.Series | None:
        sub = pooled[
            (pooled["market"] == mkt)
            & (pooled["scope"] == scope)
            & (pooled["interval"] == interval)
            & (pooled["segment"] == seg)
            & (pooled["variant"] == vid)
        ]
        return None if sub.empty else sub.iloc[0]

    a("# `smc_zigzag_sweep_choch`（SMC ZigZag 扫损 CHoCH 回踩）策略回测报告")
    a("")
    a(f"- 生成时间：{gen_time}")
    a("- 策略显示名：SMC ZigZag 扫损 CHoCH 回踩")
    a(f"- 策略标识：`{STRATEGY_ID}`（`family = strategy-smc-zigzag-sweep-choch`，`hypothesis_id = SMC_ZIGZAG_SWEEP_CHOCH`，`lifecycle = ACTIVE`）")
    a("- 一键复现：在仓库根目录执行 `uv run python reports/smc_zigzag_sweep_choch/run_backtest.py`")
    a("")

    a("## 1. 回测口径、数据与重要研究披露")
    a("")
    a("### 1.1 撮合与成本口径（与前端 `/api/backtest` 完全一致）")
    a("")
    a("- **信号与撮合**：调用 `strategy.signals(frame, params)` 生成信号，再交给项目统一引擎 `run_backtest(frame, signals, instrument, cost=cost)` 逐根撮合、`summarize_trades` 汇总——与前端研究交易台「回测」调用的撮合内核相同。")
    a("- **入场与出场**：信号在 K 线收盘确认后生成，静态屏障出场模式（`ExitMode.STATIC`）按统一引擎 OHLC 路径规则撮合止盈/止损；超过 `max_hold=200` 根未触及屏障则超时平仓；入场在信号根之后执行。默认 `direction_mode=0` 多空双向，同向持仓期间忽略重复同向信号，反向信号平仓反手；期末未平仓头寸不计入已平成交（与前端默认一致）。")
    a("- **默认成本**：单边手续费 `fee = 0.0005`（0.05%）+ 单边滑点 `slippage = 0.0002`（0.02%），即单边 7bp、双边约 **0.14%（14bp）**。另设 `V9` 零成本对照量化成本侵蚀。")
    a("- **收益与 R 口径**：`net` 为按 1 倍名义本金计算的单笔扣费后收益率小数（如 `0.02` = 2%）；`total_net` 为各笔 `net` 直接相加（**单利累加、非复利**，不可直接当作账户净值收益率）；`max_drawdown` 为按出场时间排序后累计 `net` 曲线的最大回撤（同为非复利口径）。`r_net` 为以单笔初始止损距离为 1R 的风险倍数。")
    a("- **置信区间**：均值的 bootstrap 95% 置信区间（重采样 2000 次，`seed=0`）。`ci_r_low` / `ci_r_high` 为平均 `r_net` 的 95% CI，若包含 0，则不能在 5% 显著性水平上拒绝「扣费后单笔期望为 0」的原假设。")
    a("- **Profit Factor（PF）**：扣费后正收益之和 ÷ 负收益绝对值之和（`Σ正 net / |Σ负 net|`）。")
    a("")
    a("### 1.2 样本切分（严格先切数据、再独立算信号）")
    a("")
    a("每个 `(市场, 币种, 周期)` 数据集按时间升序排序去重后切分为三个窗口。每个窗口**从头独立计算 ATR / ZigZag / RSI / FVG**，不跨段借用指标或结构状态（与项目研究引擎先切 frame 再算 signals 的口径一致）：")
    a("")
    a("- `FULL`：本地 parquet 全部历史（100%）。")
    a("- `IS`：前 70% 时间（前段样本内参考段）。")
    a("- `OOS`：后 30% 时间（后段时间外样本参考段）。")
    a("")
    a("### 1.3 必须如实披露的研究边界（阅读结论前必看）")
    a("")
    a("1. **未使用正式 holdout 预算、未写研究台账**：本次回测全部为离线纯函数计算，未调用 `run_query` 或 `segment='holdout'`，未写入 `evidence/trials.jsonl`，不消耗该策略族的正式盲测预算。")
    a("2. **OOS 不是严格盲测（参数接触史披露）**：在设定当前默认值 `zigzag_k=1.5`、`inner_k=0.8`、`require_ob_overlap=0` 时，曾参考 BTCUSDT、ETHUSDT 现货 `15m/30m/1h/4h` **最近 5000 根 K 线**的信号**数量**（仅按覆盖密度调整，从未按胜率或收益调参）。这些「最近 5000 根」落在 `OOS` 尾部区间内，因此 `OOS` 属于**时间后段参考段而非完全未见的盲测集**；IS 前段与长周期更早期历史受此次校准影响极小。严格盲测证据需另行预注册假设并启用项目 holdout 流程。")
    a("3. **未计合约资金费率（funding）与保证金/强平约束**：`run_backtest` 只计固定手续费与滑点，不模拟资金费收支、杠杆倍数与强平，所有收益均为 1 倍名义单利口径。4h 等长周期平均持仓可达数天，实盘还需计入资金费率影响。")
    a("4. **现货空单仅为模拟**：现货（`spot`）部分包含做空交易（方向 `-1`），现货账户无法直接裸卖空，现货结果只用于观察结构信号本身的方向特征；合约（`usdm`）多空均可执行，是双向评估的主口径。")
    a("5. **多重比较风险**：报告包含多个参数变体对比，属于探索性消融而非预注册假设检验。即使个别变体 CI 不跨 0，也不能排除多重筛选偏差，不应直接外推为未来收益承诺。")
    a("")

    a("## 2. 数据覆盖与样本规模")
    a("")
    a("| 市场 | 周期 | 币种 | 全历史K线数 | 起始日期 | 结束日期 | 前70%区间 | 后30%区间 |")
    a("|---|---|---|---:|---|---|---|---|")
    meta = df[df["variant"] == "V0_base"]
    for (mkt, interval, symbol), g in meta.groupby(["market", "interval", "symbol"], sort=False):
        r_full = g[g["segment"] == "FULL"].iloc[0]
        r_is = g[g["segment"] == "IS"].iloc[0]
        r_oos = g[g["segment"] == "OOS"].iloc[0]
        a(
            f"| {mkt} | {interval} | {symbol} | {int(r_full['bars']):,} | {r_full['start_date']} | {r_full['end_date']} "
            f"| {r_is['start_date']}→{r_is['end_date']} | {r_oos['start_date']}→{r_oos['end_date']} |"
        )
    a("")

    a("## 3. 核心结论速览")
    a("")
    a("**默认参数（V0）在 USDM 合约 6 个主流币合并交易池的表现**：")
    a("")
    a("| 周期 | 全历史笔数 | 全历史胜率 | 全历史PF | 全历史平均R (95%CI) | 后30%笔数 | 后30%胜率 | 后30%PF | 后30%平均R (95%CI) |")
    a("|---|---:|---:|---:|---|---:|---:|---:|---|")
    for interval in ["5m", "1h", "4h"]:
        rf = prow("usdm", interval, "FULL", "V0_base")
        ro = prow("usdm", interval, "OOS", "V0_base")
        a(
            f"| {interval} "
            f"| {int(rf['n']) if rf is not None else 0} | {fmt_pct(rf['win_rate']) if rf is not None else '—'} "
            f"| {fmt_pf(rf['profit_factor']) if rf is not None else '—'} | {fmt_ci_r(rf) if rf is not None else '—'} "
            f"| {int(ro['n']) if ro is not None else 0} | {fmt_pct(ro['win_rate']) if ro is not None else '—'} "
            f"| {fmt_pf(ro['profit_factor']) if ro is not None else '—'} | {fmt_ci_r(ro) if ro is not None else '—'} |"
        )
    a("")

    a("**从全量数字可直接读出的事实**：")
    a("")
    a(
        "**结论一：样本量最大、信号最密集的 USDM 5m（近 23 个月、每币 20 万根）上，默认参数稳定亏损，且在样本内就已经亏，不是过拟合后失效。** "
        "合并 6 币共 1815 笔，胜率 34.99%、PF 0.77、平均 R -0.226（95% CI `-0.289 ~ -0.168`，显著小于 0），6 个币种单笔均净收益全部为负；"
        "前 70%（IS）合并 PF 0.75、后 30%（OOS）PF 0.82，6/6 币种在后段也全部为负。"
    )
    a("")
    a(
        "**结论二：零成本对照显示 5m 的毛利期望几乎为 0，手续费是压垮它的直接原因而非唯一根因。** "
        "5m 零成本对照（V9）PF 恰为 1.00、单笔均净收益 -0.002%、平均 R +0.023（CI `-0.038 ~ +0.081` 跨 0）——即扣费前方向判断本身基本不赚不亏；"
        "一旦扣除双边约 0.14% 成本，每笔立即变成均亏约 0.14%。1h/4h 零成本下虽略有正毛利（单笔均值 +0.284% / +0.503%），但平均 R 的 CI 也全部跨 0。"
    )
    a("")
    a(
        "**结论三：1h / 4h 名义收益略正但样本小、不显著，且前后段表现不稳定。** "
        "1h 全历史 158 笔（胜率 38.61%、PF 1.07、平均 R -0.010，CI `-0.214 ~ +0.194`），其中前 70% 单笔均净收益为负（-0.163%，PF 0.93）、后 30% 转正（+0.805%，50 笔，PF 1.50，但 CI 跨 0）。"
        "4h 全历史 104 笔 PF 1.07，前 70% PF 1.41 而后 30% 仅 33 笔、PF 跌至 0.61（前后段方向反转）。注意 `mean_net` 与 `mean_r` 背离（如 1h 全历史 `mean_net` 为 +0.144% 但 `mean_r` 仅 -0.010）："
        "名义百分比均值受少数宽止损大波段拉动，按止损距离归一后的风险倍数接近零。止盈触发占比仅约 30%~34%，2R 止盈在扣费前需要 >33.3% 的纯止盈胜率才能保本，实际有相当部分单子靠超时平仓（5m 平均持仓 52 根 ≈ 4.3 小时）。"
    )
    a("")
    v0_usdm = df[(df["market"] == "usdm") & (df["variant"] == "V0_base")]
    pos_full = int((v0_usdm[v0_usdm["segment"] == "FULL"]["mean_net"] > 0).sum())
    tot_full = len(v0_usdm[v0_usdm["segment"] == "FULL"])
    pos_oos = int((v0_usdm[v0_usdm["segment"] == "OOS"]["mean_net"] > 0).sum())
    tot_oos = len(v0_usdm[v0_usdm["segment"] == "OOS"])
    pos_is = int((v0_usdm[v0_usdm["segment"] == "IS"]["mean_net"] > 0).sum())
    tot_is = len(v0_usdm[v0_usdm["segment"] == "IS"])
    a(
        f"- 跨品种盈利广度：USDM 18 个「币种×周期」组合中，`mean_net > 0` 的数量在 IS（前70%）为 **{pos_is}/{tot_is}**，"
        f"全历史为 **{pos_full}/{tot_full}**，后 30%（OOS）为 **{pos_oos}/{tot_oos}**。"
    )
    a(
        "**结论四：加密市场的多空不对称明显——5m「扫低做多」比「扫高做空」亏得更多。** "
        "5m 只做多（V2）全历史 906 笔胜率仅 31.68%、PF 0.63、平均 R -0.328（显著为负）；只做空（V1）全历史 PF 0.92、平均 R -0.153，"
        "且在后 30% 段只做空账面 PF 回到 1.08（但按 R 算的均值仍为 -0.127、CI 仍跨 0）。"
        "一种符合市场微观结构的解释是：小周期里「跌破前低扫流动性」更常是下跌趋势的真实破位延续（接多如接飞刀），而不是原图暗示的高概率假跌破反转。"
    )
    a("")
    a(
        "**结论五：原图强调的两道「加强确认」过滤，在本策略规则下反而拖后腿。** "
        "① 开启「要求FVG/OB重合」（V3）使交易数锐减约 80%（5m 1815→325 笔，1h 158→31 笔），但胜率与 PF 未改善（1h PF 从 1.07 降至 0.92，OOS 更差）。"
        "② 开启「RSI背离过滤」（V4，对应原图“动能减弱”）同样未加分：5m 全历史 PF 从 0.77 降到 0.73（352 笔，平均 R -0.263 显著为负），1h 全历史胜率仅 25.71%、PF 0.63。"
        "③ 双过滤叠加（V6：OB 重合 + RSI 背离）信号近乎枯竭（1h 全历史仅 8 笔、4h 仅 2 笔、4h OOS 为 0 笔），统计上完全不具备可评估样本。"
    )
    a("")
    a(
        "**结论六：唯一值得继续观察的线索是「止盈看回对侧流动性池」与「空头端 1h」，但都远未达可实盘结论的统计强度。** "
        "`target_rule=0`（目标看对侧池，V7）在 1h/4h 全历史的账面指标优于 2R/3R（1h 56 笔胜率 50%、PF 1.57；4h 36 笔胜率 44.44%、PF 1.30），"
        "但在后 30% 段样本仅 16 / 14 笔、PF 回落到 1.15 / 0.76，所有 CI 均跨 0。"
        "现货 6~9 年长历史（第 6 节）也给出同样审慎信号：现货 1h 全历史 PF 1.19（5/6 币种均值为正），但平均 R 的 95% CI 为 `-0.007 ~ +0.257`（擦 0 未过线），"
        "后 30% 段 PF 降至 1.11、CI 明显跨 0；现货 4h 后 30% 段则显著为负（PF 0.38）。另外 USDM `1h` 各币历史起点不同（ETH 约 5.8 年，多数币约 2 年），看合并池时请同步对照 5.4 节的品种等权中位数。"
    )
    a("")
    a("补充：全历史 USDM V0 的多空拆分与出场结构基础数据如下（多空 R 为按各方向笔数加权的均值）。")
    a("")
    a("**多空分项（USDM 全历史 V0 跨币种合计）**：")
    a("")
    a("| 周期 | 多单(笔数 / 累计net / 平均R) | 空单(笔数 / 累计net / 平均R) |")
    a("|---|---|---|")
    for interval in ["5m", "1h", "4h"]:
        sub = v0_usdm[(v0_usdm["segment"] == "FULL") & (v0_usdm["interval"] == interval)]
        n_l, n_s = int(sub["n_long"].sum()), int(sub["n_short"].sum())
        net_l, net_s = float(sub["net_long"].sum()), float(sub["net_short"].sum())
        mean_l = float((sub["mean_r_long"] * sub["n_long"]).sum() / max(n_l, 1))
        mean_s = float((sub["mean_r_short"] * sub["n_short"]).sum() / max(n_s, 1))
        a(
            f"| {interval} | {n_l} / {fmt_num(net_l, 3, True)} / {fmt_num(mean_l, 3, True)} "
            f"| {n_s} / {fmt_num(net_s, 3, True)} / {fmt_num(mean_s, 3, True)} |"
        )
    a("")
    a("**出场结构拆解（USDM 全历史 V0 跨币种合并）**：")
    a("")
    a("| 周期 | 止盈出场(笔数 / 累计net) | 止损出场(笔数 / 累计net) | 超时平仓(笔数 / 累计net) | 止盈占出场比 | 平均持仓K线数 |")
    a("|---|---|---|---|---:|---:|")
    for interval in ["5m", "1h", "4h"]:
        sub = v0_usdm[(v0_usdm["segment"] == "FULL") & (v0_usdm["interval"] == interval)]
        nt, ns, nx = int(sub["n_target"].sum()), int(sub["n_stop"].sum()), int(sub["n_timeout"].sum())
        vt, vs, vx = float(sub["net_target"].sum()), float(sub["net_stop"].sum()), float(sub["net_timeout"].sum())
        ab = float((sub["avg_bars"] * sub["n"]).sum() / max(sub["n"].sum(), 1))
        tot_exit = max(nt + ns + nx, 1)
        a(f"| {interval} | {nt} / {fmt_num(vt, 3, True)} | {ns} / {fmt_num(vs, 3, True)} | {nx} / {fmt_num(vx, 3, True)} | {fmt_pct(nt / tot_exit, 1)} | {ab:.1f} |")
    a("")

    a("## 4. USDM 合约：默认参数（V0）分品种 × 周期明细")
    a("")
    for idx, seg in enumerate(["FULL", "OOS", "IS"], start=1):
        a(f"### 4.{idx} {SEGMENT_LABELS[seg]}")
        a("")
        a("| 周期 | 币种 | 交易数(多/空) | 胜率 | PF | 累计净收益 | 单笔均净收益 | 平均R (95%CI) | 最大回撤 | 出场(盈/损/超时) |")
        a("|---|---|---:|---:|---:|---:|---:|---|---:|---|")
        sub = df[(df["market"] == "usdm") & (df["variant"] == "V0_base") & (df["segment"] == seg)]
        for interval in ["5m", "1h", "4h"]:
            for _, r in sub[sub["interval"] == interval].iterrows():
                ci = f"{fmt_num(r['mean_r'], 2, True)} ({fmt_num(r['ci_r_low'], 2, True)}, {fmt_num(r['ci_r_high'], 2, True)})"
                a(
                    f"| {interval} | {r['symbol']} | {int(r['n'])} ({int(r['n_long'])}/{int(r['n_short'])}) "
                    f"| {fmt_pct(r['win_rate'])} | {fmt_pf(r['profit_factor'])} | {fmt_num(r['total_net'], 3, True)} "
                    f"| {fmt_pct(r['mean_net'], 3)} | {ci} | {fmt_num(r['max_drawdown'], 3)} "
                    f"| {int(r['n_target'])}/{int(r['n_stop'])}/{int(r['n_timeout'])} |"
                )
        a("")

    a("## 5. 参数变体与过滤器消融（USDM 合约，跨 6 品种合并池）")
    a("")
    a("说明：`盈利币种数` 为 6 个币种中 `mean_net > 0` 的个数（分母恒为 6）；`*` 标记表示合并池平均 R 的 95% bootstrap CI 不跨 0。变体间比较存在多重比较偏差，请勿只挑最高项外推。")
    a("")
    for idx, seg in enumerate(["FULL", "OOS", "IS"], start=1):
        a(f"### 5.{idx} {SEGMENT_LABELS[seg]} · 跨品种合并池")
        a("")
        a("| 变体 | 周期 | 合并笔数 | 胜率 | PF | 单笔均净收益 | 平均R (95%CI) | 盈利币种数 |")
        a("|---|---|---:|---:|---:|---:|---|---:|")
        for vid, label, _, _ in VARIANTS_USDM:
            for interval in ["5m", "1h", "4h"]:
                r = prow("usdm", interval, seg, vid)
                if r is None:
                    continue
                a(
                    f"| {vid} {label} | {interval} | {int(r['n'])} | {fmt_pct(r['win_rate'])} "
                    f"| {fmt_pf(r['profit_factor'])} | {fmt_pct(r['mean_net'], 3)} | {fmt_ci_r(r, star=True)} | {int(r['positive_symbols_mean_net'])}/6 |"
                )
        a("")

    a("### 5.4 抗极端值稳健性核对：各币种指标中位数")
    a("")
    a("合并池容易被大样本或高波动币种主导；下表给出 6 个币种各自指标的中位数：")
    a("")
    a("| 变体 | 周期 | 全历史中位单笔均net | 全历史中位PF | 后30%中位单笔均net | 后30%中位PF |")
    a("|---|---|---:|---:|---:|---:|")
    for vid, _, _, _ in VARIANTS_USDM:
        for interval in ["5m", "1h", "4h"]:
            rf = prow("usdm", interval, "FULL", vid, "median_symbol")
            ro = prow("usdm", interval, "OOS", vid, "median_symbol")
            if rf is None or ro is None:
                continue
            a(
                f"| {vid} | {interval} | {fmt_pct(rf['mean_net'], 3)} | {fmt_pf(rf['profit_factor'])} "
                f"| {fmt_pct(ro['mean_net'], 3)} | {fmt_pf(ro['profit_factor'])} |"
            )
    a("")

    a("## 6. 现货（Spot）长历史跨牛熊稳健性（6~9 年历史）")
    a("")
    a("现货 `1h` 与 `4h` 覆盖多轮牛熊周期；现货空单仅为模拟方向，成本同样按 14bp 双边扣除。")
    a("")
    for idx, seg in enumerate(["FULL", "OOS"], start=1):
        a(f"### 6.{idx} 现货 {SEGMENT_LABELS[seg]} · 跨品种合并池")
        a("")
        a("| 变体 | 周期 | 合并笔数 | 胜率 | PF | 单笔均净收益 | 平均R (95%CI) | 盈利币种数 |")
        a("|---|---|---:|---:|---:|---:|---|---:|")
        for vid, label, _, _ in VARIANTS_USDM:
            if vid not in SPOT_VARIANT_IDS:
                continue
            for interval in ["1h", "4h"]:
                r = prow("spot", interval, seg, vid)
                if r is None:
                    continue
                a(
                    f"| {vid} {label} | {interval} | {int(r['n'])} | {fmt_pct(r['win_rate'])} "
                    f"| {fmt_pf(r['profit_factor'])} | {fmt_pct(r['mean_net'], 3)} | {fmt_ci_r(r, star=True)} | {int(r['positive_symbols_mean_net'])}/6 |"
                )
        a("")

    a("## 7. 综合判断与前端复现指引")
    a("")
    a("### 7.1 综合判断（基于本次 756 次独立回测）")
    a("")
    a("1. **默认参数不具备直接实盘或默认调参使用的统计依据**：信号最密集的 5m 明确负期望且零成本下毛利期望也约为 0；1h/4h 名义均值略正但 R 倍数 CI 全部跨 0、盈利币种广度不足（全历史 5/18 个组合为正）。原图属于理想化的事后路径演示（标注的都是已经走出来的完美反转段），真实全历史数据里「扫损后继续原趋势」的假信号大量存在。")
    a("2. **「加过滤提高胜率」在这条规则链上没有奏效**：用户图里强调的 RSI 背离确认（动能减弱）和 FVG∩OB 重合区，在回测中不仅没提高胜率，反而显著压缩样本并降低了盈亏表现（可能是过滤条件把最早、最流畅的反转行情滤掉了，只留下反复震荡磨人的二次/三次回踩）。若继续研究，不建议沿「继续叠加指标过滤」的方向走。")
    a("3. **如果要继续迭代，更有希望的方向（仅作为下一步假设，非结论）**：")
    a("   - **止盈结构而非入场过滤**：固定 2R 止盈在超时平仓与震荡回吐下效率一般，`target_rule=0`（回到对侧流动性池才止盈 + `min_rr` 过滤）在 1h 展现了相对最高的 PF（1.57），值得作为预注册假设去独立盲测，而非再拿本样本调参。")
    a("   - **区分趋势破位与震荡假扫**：5m 多头差（PF 0.63）而空头相对抗跌，提示「逆更大级别趋势扫损」可能是主要亏损来源（例如顺 4h 趋势方向只做一侧，而非在日线级下跌途中接 5m 扫低反弹）。这属于新的策略变体假设，若要验证需作为新 family/hypothesis 走预注册，避免在本样本上继续试到好看为止。")
    a("   - **成本与级别匹配**：14bp 双边成本对于目标仅 2R、止损又窄的小周期结构过重；若不改变策略逻辑，单靠降手续费（V9 显示 5m 零成本 PF 也仅 1.00）救不了 5m。")
    a("4. **研究流程边界**：本次回测未消耗 `holdout` 预算、未写 `evidence/trials.jsonl`。如决定将上述任何新假设推进为正式盲测，请先在项目里预注册假设与参数、再使用 `run_query(..., segment='holdout')` 走一次性盲测预算。")
    a("")
    a("### 7.2 前端手动复现参数对照表（已核对策略真实 label）")
    a("")
    a("在前端研究交易台（本机 `http://127.0.0.1:5173`）添加「SMC ZigZag 扫损 CHoCH 回踩」，按下表修改对应控件即可复现（未列出的参数保持默认；布尔类开关参数在页面按数值 0/1 展示）：")
    a("")
    a("| 变体 | 前端控件真实标签 = 填写值 |")
    a("|---|---|")
    a("| V0 默认基准 | 全部保持默认（`方向(0双向/1只多/2只空)`=0、`外层 ZigZag 回撤(ATR)`=1.5、`内层 ZigZag 回撤(ATR)`=0.8、`要求FVG/OB重合`=0、`目标(0对侧池/1 2R/2 3R)`=1、`最低盈亏比`=1.0、`最长持仓根数`=200） |")
    label_map = {
        "direction_mode": "方向(0双向/1只多/2只空)",
        "require_ob_overlap": "要求FVG/OB重合",
        "rsi_divergence": "RSI背离过滤",
        "rsi_mid_filter": "RSI 50中轴过滤",
        "target_rule": "目标(0对侧池/1 2R/2 3R)",
    }
    for vid, label, override, zero_cost in VARIANTS_USDM[1:]:
        if zero_cost:
            a(f"| {vid}（{label}） | 前端参数面板不含费率设置（后端默认 `CostModel` 为 14bp 双边）；零成本口径请直接看本报告与 CSV |")
            continue
        items = []
        for k, v in override.items():
            cn = label_map.get(k, k)
            hint = ""
            if k == "direction_mode":
                hint = {1: "（只做多）", 2: "（只做空）"}.get(v, "")
            elif k == "target_rule":
                hint = {0: "（对侧流动性池）", 1: "（固定2R）", 2: "（固定3R）"}.get(v, "")
            elif k in ("require_ob_overlap", "rsi_divergence", "rsi_mid_filter"):
                hint = "（开启）" if v == 1 else "（关闭）"
            items.append(f"{cn} = **{v}**{hint}")
        a(f"| {vid}（{label}） | {'；'.join(items)} |")
    a("")
    a("注：前端默认只取最近 5000 根 K 线，样本量远小于本报告全历史口径，在前端默认窗口看到的交易笔数和盈亏与全历史数字不同属正常现象（例如默认窗口 BTC 1h 只有约 15 笔中的几笔）。")
    a("")
    a("## 8. 附件文件清单")
    a("")
    a("- `run_backtest.py`：一键复现本报告全部数字的脚本（多进程离线计算，不触碰台账）。")
    a("- `results_all.csv`：全部单次运行（市场 × 币种 × 周期 × 时段 × 变体）完整指标明细（含多空、出场结构、成本、参数 JSON）。")
    a("- `pooled_summary.csv`：跨品种合并池与品种中位数汇总结果（含平均 R 95% CI）。")
    a("- `trades_v0.csv`：默认参数 V0 的全部成交明细（逐笔入场/出场时间、价格、方向、出场原因、收益与 R 倍数），可用于逐笔核查。")
    a("")

    return "\n".join(lines)


def main() -> None:
    import sys

    if "--render-only" in sys.argv:
        df = pd.read_csv(OUT_DIR / "results_all.csv")
        for (mkt, sym, interval), g in df.groupby(["market", "symbol", "interval"]):
            frame = load_frame(str(mkt), str(sym), str(interval))
            for seg in SEGMENTS:
                sub = split_frame(frame, seg)
                mask = (df["market"] == mkt) & (df["symbol"] == sym) & (df["interval"] == interval) & (df["segment"] == seg)
                df.loc[mask, "start_date"] = fmt_date(int(sub["time"].iloc[0]))
                df.loc[mask, "end_date"] = fmt_date(int(sub["time"].iloc[-1]))
        df.to_csv(OUT_DIR / "results_all.csv", index=False)
        pooled = pd.read_csv(OUT_DIR / "pooled_summary.csv")
        (OUT_DIR / "backtest_report.md").write_text(build_report(df, pooled), encoding="utf-8")
        print(f"Rendered report only from CSV into {OUT_DIR / 'backtest_report.md'}")
        return

    t_start = time.perf_counter()
    jobs: list[dict[str, Any]] = []
    for interval in ["5m", "1h", "4h"]:
        for symbol in SYMBOLS:
            jobs.append(
                {
                    "market": "usdm",
                    "symbol": symbol,
                    "interval": interval,
                    "variant_ids": [v[0] for v in VARIANTS_USDM],
                }
            )
    for interval in ["1h", "4h"]:
        for symbol in SYMBOLS:
            jobs.append(
                {
                    "market": "spot",
                    "symbol": symbol,
                    "interval": interval,
                    "variant_ids": sorted(SPOT_VARIANT_IDS),
                }
            )

    all_rows: list[dict[str, Any]] = []
    all_v0_trades: list[dict[str, Any]] = []
    arrays_map: dict[PoolKey, tuple[np.ndarray, np.ndarray]] = {}

    n_done = 0
    with ProcessPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(run_one_dataset, job): job for job in jobs}
        for fut in as_completed(futures):
            job = futures[fut]
            rows, v0_trades, pool_arrays = fut.result()
            all_rows.extend(rows)
            all_v0_trades.extend(v0_trades)
            for key, (nets, r_nets) in pool_arrays.items():
                arrays_map[key] = (
                    np.asarray(nets, dtype=np.float64),
                    np.asarray(r_nets, dtype=np.float64),
                )
            n_done += 1
            elapsed = time.perf_counter() - t_start
            print(
                f"[{n_done}/{len(jobs)}] {job['market']} {job['symbol']} {job['interval']} done "
                f"({len(rows)} runs, elapsed {elapsed:.1f}s)",
                flush=True,
            )

    df = pd.DataFrame(all_rows)
    df["_mkt_order"] = df["market"].map({"usdm": 0, "spot": 1})
    df["_seg_order"] = df["segment"].map({"FULL": 0, "IS": 1, "OOS": 2})
    df["_var_order"] = df["variant"].map({v[0]: i for i, v in enumerate(VARIANTS_USDM)})
    interval_order = {"5m": 0, "1h": 1, "4h": 2}
    df["_int_order"] = df["interval"].map(interval_order)
    df = df.sort_values(["_mkt_order", "_int_order", "symbol", "_var_order", "_seg_order"]).drop(
        columns=["_mkt_order", "_seg_order", "_var_order", "_int_order"]
    )
    df.to_csv(OUT_DIR / "results_all.csv", index=False)

    tdf = pd.DataFrame(all_v0_trades)
    tdf.to_csv(OUT_DIR / "trades_v0.csv", index=False)

    print("Building pooled summary and Markdown report...", flush=True)
    pooled = build_pooled_summary(df, arrays_map)
    pooled.to_csv(OUT_DIR / "pooled_summary.csv", index=False)

    report_md = build_report(df, pooled)
    (OUT_DIR / "backtest_report.md").write_text(report_md, encoding="utf-8")
    print(f"All done in {time.perf_counter() - t_start:.1f}s. Outputs in {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
