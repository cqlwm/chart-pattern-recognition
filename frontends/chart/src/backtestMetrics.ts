/** 回测概览与「所有指标」的纯展示模型：只做格式化与派生行，不碰 DOM。 */

import { percent, signedPercent } from "./numberFormat.ts";
import type {
  BacktestPeriodGranularity,
  BacktestResponse,
  BenchmarkPeriod,
  PeriodStats,
} from "./types.ts";

export type Tone = "positive" | "negative" | null;

export interface MetricRow {
  label: string;
  value: string;
  hint: string;
  tone: Tone;
}

export type BarFill = "gross" | "cost" | "positive" | "negative";

export interface BarSpec {
  label: string;
  hint: string;
  value: number;
  display: string;
  fill: BarFill;
  tone: Tone;
  total?: boolean;
}

export const PERIOD_GRANULARITIES: readonly BacktestPeriodGranularity[] = [
  "daily",
  "weekly",
  "quarterly",
  "yearly",
];

const GRANULARITY_LABELS: Record<BacktestPeriodGranularity, string> = {
  daily: "每日",
  weekly: "每周",
  quarterly: "季度",
  yearly: "年度",
};

const usdFormatter = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function granularityLabel(granularity: BacktestPeriodGranularity): string {
  return GRANULARITY_LABELS[granularity];
}

export function formatUsd(value: number): string {
  const sign = value < 0 ? "-" : "";
  return `${sign}${usdFormatter.format(Math.abs(value))} U`;
}

export function signedUsd(value: number): string {
  if (value > 0) {
    return `+${usdFormatter.format(value)} U`;
  }
  if (value < 0) {
    return `-${usdFormatter.format(Math.abs(value))} U`;
  }
  return `${usdFormatter.format(0)} U`;
}

export function formatRatio(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null) {
    return "—";
  }
  const magnitude = Math.abs(seconds);
  if (magnitude >= 86_400) {
    return `${(seconds / 86_400).toFixed(1)} 天`;
  }
  if (magnitude >= 3_600) {
    return `${(seconds / 3_600).toFixed(1)} 小时`;
  }
  if (magnitude >= 60) {
    return `${(seconds / 60).toFixed(1)} 分钟`;
  }
  return `${seconds.toFixed(0)} 秒`;
}

export function formatUtcDateTime(seconds: number): string {
  const date = new Date(seconds * 1000);
  const pad = (part: number): string => String(part).padStart(2, "0");
  return `${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
}

export function toneOf(value: number): Tone {
  if (value > 0) {
    return "positive";
  }
  if (value < 0) {
    return "negative";
  }
  return null;
}

/** 摘要卡：已实现 / 浮动 / 含浮动总损益三卡拆分（账户 U），研究统计保持已实现口径。 */
export function buildSummaryCards(run: BacktestResponse): MetricRow[] {
  const metrics = run.metrics;
  const account = run.analytics.account;
  const breakdown = run.pnl_breakdown;
  const initial = account.initial_capital;
  const share = (value: number): string =>
    initial > 0 ? signedPercent(value / initial) : "—";
  return [
    {
      label: "已实现损益",
      value: signedUsd(breakdown.realized_pnl),
      hint: `${breakdown.realized_count} 笔已平仓 · ${share(breakdown.realized_pnl)}`,
      tone: toneOf(breakdown.realized_pnl),
    },
    {
      label: "浮动损益",
      value: signedUsd(breakdown.unrealized_pnl),
      hint: `${breakdown.open_count} 笔未平仓 · ${share(breakdown.unrealized_pnl)}`,
      tone: toneOf(breakdown.unrealized_pnl),
    },
    {
      label: "总损益（含浮动）",
      value: signedUsd(breakdown.total_pnl),
      hint: `${share(breakdown.total_pnl)} · 已实现 + 浮动`,
      tone: toneOf(breakdown.total_pnl),
    },
    {
      label: "最大回撤",
      value: signedPercent(metrics.max_drawdown),
      hint: `${signedUsd(account.max_drawdown)} · ${signedPercent(account.max_drawdown_pct)}`,
      tone: toneOf(metrics.max_drawdown),
    },
    {
      label: "盈利交易",
      value: `${(metrics.win_rate * 100).toFixed(1)}%`,
      hint: `${metrics.wins} 胜 / ${metrics.losses} 负 · ${metrics.n} 笔`,
      tone: null,
    },
    {
      label: "盈利因子",
      value:
        metrics.profit_factor === null ? "—" : metrics.profit_factor.toFixed(2),
      hint: metrics.gross_loss > 0 ? "盈利单净额 ÷ 亏损单净额" : "没有亏损交易",
      tone: null,
    },
  ];
}

function accountAmountHint(run: BacktestResponse, decimal: number): string {
  const account = run.analytics.account;
  if (account.sizing !== "fixed_notional") {
    return "";
  }
  return ` · ${signedUsd(account.order_notional * decimal)}`;
}

/** 明细：毛利润/毛亏损、盈利因子、手续费与滑点、单笔极值。 */
export function buildDetailRows(run: BacktestResponse): MetricRow[] {
  const metrics = run.metrics;
  const feeHint =
    metrics.n > 0 ? `往返 ${percent(metrics.fee_cost / metrics.n)}` : "—";
  const slippageHint =
    metrics.n > 0
      ? `往返 ${percent(metrics.slippage_cost / metrics.n)}`
      : "—";
  return [
    {
      label: "毛利润",
      value: signedPercent(metrics.gross_profit),
      hint: `平均每笔 ${signedPercent(metrics.avg_win)}${accountAmountHint(run, metrics.gross_profit)}`,
      tone: toneOf(metrics.gross_profit),
    },
    {
      label: "毛亏损",
      value: signedPercent(-metrics.gross_loss),
      hint: `平均每笔 ${signedPercent(-metrics.avg_loss)}${accountAmountHint(run, -metrics.gross_loss)}`,
      tone: toneOf(-metrics.gross_loss),
    },
    {
      label: "盈利因子",
      value:
        metrics.profit_factor === null ? "—" : metrics.profit_factor.toFixed(2),
      hint: metrics.gross_loss > 0 ? "盈利单净额 ÷ 亏损单净额" : "没有亏损交易",
      tone: null,
    },
    {
      label: "手续费成本",
      value: percent(metrics.fee_cost),
      hint: feeHint,
      tone: "negative",
    },
    {
      label: "滑点成本",
      value: percent(metrics.slippage_cost),
      hint: slippageHint,
      tone: "negative",
    },
    {
      label: "最大盈利",
      value: signedPercent(metrics.largest_win),
      hint: `单笔最大盈利${accountAmountHint(run, metrics.largest_win)}`,
      tone: "positive",
    },
    {
      label: "最大亏损",
      value: signedPercent(metrics.largest_loss),
      hint: `单笔最大亏损${accountAmountHint(run, metrics.largest_loss)}`,
      tone: "negative",
    },
  ];
}

/** 利润和亏损：两侧 / 多头 / 空头。 */
export function buildDirectionBars(run: BacktestResponse): BarSpec[] {
  const metrics = run.metrics;
  return [
    {
      label: "两侧",
      hint: `${metrics.n} 笔 · 胜率 ${(metrics.win_rate * 100).toFixed(1)}%`,
      value: metrics.total_net,
      display: signedPercent(metrics.total_net),
      fill: metrics.total_net >= 0 ? "positive" : "negative",
      tone: toneOf(metrics.total_net),
      total: true,
    },
    {
      label: "多头",
      hint: `${metrics.n_long} 笔 · 胜率 ${(metrics.win_rate_long * 100).toFixed(1)}%`,
      value: metrics.net_long,
      display: signedPercent(metrics.net_long),
      fill: metrics.net_long >= 0 ? "positive" : "negative",
      tone: toneOf(metrics.net_long),
    },
    {
      label: "空头",
      hint: `${metrics.n_short} 笔 · 胜率 ${(metrics.win_rate_short * 100).toFixed(1)}%`,
      value: metrics.net_short,
      display: signedPercent(metrics.net_short),
      fill: metrics.net_short >= 0 ? "positive" : "negative",
      tone: toneOf(metrics.net_short),
    },
  ];
}

/** 期刊：CAGR、总回报、夏普、Sortino。 */
export function buildPeriodicalRows(run: BacktestResponse): MetricRow[] {
  const periodical = run.analytics.periodical;
  return [
    {
      label: "年化收益率（CAGR）",
      value: periodical.cagr === null ? "—" : signedPercent(periodical.cagr),
      hint: "按 365 天年化",
      tone: periodical.cagr === null ? null : toneOf(periodical.cagr),
    },
    {
      label: "总回报",
      value: signedPercent(periodical.total_return),
      hint: "账户口径",
      tone: toneOf(periodical.total_return),
    },
    {
      label: "夏普比率",
      value: formatRatio(periodical.sharpe),
      hint: "日收益 × √365",
      tone: periodical.sharpe === null ? null : toneOf(periodical.sharpe),
    },
    {
      label: "Sortino 比率",
      value: formatRatio(periodical.sortino),
      hint: "下行偏差 × √365",
      tone: periodical.sortino === null ? null : toneOf(periodical.sortino),
    },
  ];
}

/** 基准：策略回报、买入持有回报、超额与所选粒度的相关性。 */
export function buildBenchmarkRows(
  run: BacktestResponse,
  granularity: BacktestPeriodGranularity,
): MetricRow[] {
  const benchmark = run.analytics.benchmark;
  const correlation = benchmark.correlation[granularity];
  return [
    {
      label: "策略回报",
      value: signedPercent(benchmark.strategy_return),
      hint: "账户口径",
      tone: toneOf(benchmark.strategy_return),
    },
    {
      label: "买入和持有回报",
      value: signedPercent(benchmark.buy_hold_return),
      hint: "同窗口首末收盘",
      tone: toneOf(benchmark.buy_hold_return),
    },
    {
      label: "策略表现优异",
      value: signedPercent(benchmark.excess_return),
      hint: "策略回报 − 买入持有",
      tone: toneOf(benchmark.excess_return),
    },
    {
      label: "相关性",
      value: formatRatio(correlation),
      hint: `${granularityLabel(granularity)}收益相关系数`,
      tone: null,
    },
  ];
}

/** 保证金使用：效率、平均占用、追加保证金与杠杆。 */
export function buildMarginRows(run: BacktestResponse): MetricRow[] {
  const account = run.analytics.account;
  return [
    {
      label: "保证金效率",
      value: formatRatio(account.margin_efficiency),
      hint: "净盈亏 ÷ 平均已用保证金",
      tone:
        account.margin_efficiency === null
          ? null
          : toneOf(account.margin_efficiency),
    },
    {
      label: "已用平均保证金",
      value: formatUsd(account.avg_margin_used),
      hint: "全部 K 线均值（空仓为 0）",
      tone: null,
    },
    {
      label: "追加保证金",
      value: `${account.margin_calls} 次`,
      hint: `${account.margin_call_bars} 根 K 线`,
      tone: account.margin_calls > 0 ? "negative" : null,
    },
    {
      label: "总清算量",
      value: String(account.total_liquidations),
      hint: "不模拟强制平仓",
      tone: null,
    },
    {
      label: "初始资金",
      value: formatUsd(account.initial_capital),
      hint: account.sizing === "fixed_notional" ? "固定名义" : "按成交名义",
      tone: null,
    },
    {
      label: "每笔名义",
      value: formatUsd(account.order_notional),
      hint: "固定名义下生效",
      tone: null,
    },
    {
      label: "多空杠杆",
      value: `${account.leverage_long}x / ${account.leverage_short}x`,
      hint: "多头 / 空头",
      tone: null,
    },
  ];
}

/** 增长与衰退：持续时间、最大回撤与增长期/衰退期比较。 */
export function buildGrowthRows(run: BacktestResponse): MetricRow[] {
  const growth = run.analytics.growth_decline;
  const current =
    growth.current_kind === null
      ? "—"
      : growth.current_kind === "growth"
        ? "上涨"
        : "回撤";
  const currentHint =
    growth.current_amplitude_pct === null
      ? ""
      : signedPercent(growth.current_amplitude_pct);
  const growthCompare = [
    `最大 ${growth.growth_max_pct === null ? "—" : signedPercent(growth.growth_max_pct)}`,
    `平均 ${growth.growth_avg_pct === null ? "—" : signedPercent(growth.growth_avg_pct)}`,
    `当前 ${growth.growth_current_pct === null ? "—" : signedPercent(growth.growth_current_pct)}`,
  ].join(" · ");
  const declineCompare = [
    `最大 ${growth.decline_max_pct === null ? "—" : signedPercent(-growth.decline_max_pct)}`,
    `平均 ${growth.decline_avg_pct === null ? "—" : signedPercent(-growth.decline_avg_pct)}`,
  ].join(" · ");
  return [
    {
      label: "平均涨势时间",
      value: formatDuration(growth.avg_growth_duration_seconds),
      hint: "涨势段平均持续",
      tone: null,
    },
    {
      label: "平均回撤持续时间",
      value: formatDuration(growth.avg_decline_duration_seconds),
      hint: "回撤段平均持续",
      tone: null,
    },
    {
      label: "最大回撤",
      value: signedUsd(growth.max_drawdown),
      hint: signedPercent(growth.max_drawdown_pct),
      tone: toneOf(growth.max_drawdown),
    },
    {
      label: "最大回撤占初始资本",
      value: signedPercent(growth.max_drawdown_pct),
      hint: "相对初始资金",
      tone: toneOf(growth.max_drawdown_pct),
    },
    {
      label: "当前状态",
      value: current,
      hint: currentHint,
      tone:
        growth.current_kind === "growth"
          ? "positive"
          : growth.current_kind === "decline"
            ? "negative"
            : null,
    },
    {
      label: "增长期和衰退期的比较",
      value: `上涨 ${growthCompare}`,
      hint: `回撤 ${declineCompare}`,
      tone: null,
    },
  ];
}

const WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

export function formatHour(hour: number): string {
  return `${String(hour).padStart(2, "0")}:00 UTC`;
}

export function weekdayLabel(day: number): string {
  return WEEKDAY_LABELS[day] ?? "—";
}

export function monthLabel(month: number): string {
  return `${month}月`;
}

export function formatExcursion(
  value: number | null,
  unit: "r" | "pct",
): string {
  if (value === null) {
    return "—";
  }
  return unit === "r" ? `${value.toFixed(2)}R` : percent(value);
}

/** 交易分析 — 分布。 */
export function buildDistributionRows(run: BacktestResponse): MetricRow[] {
  const metrics = run.metrics;
  const distribution = run.analytics.trade_analysis.distribution;
  return [
    {
      label: "预期",
      value: signedPercent(distribution.expectancy_pct),
      hint: `平均每笔 ${signedUsd(distribution.expectancy_u)}`,
      tone: toneOf(distribution.expectancy_pct),
    },
    {
      label: "异常值损益",
      value: signedPercent(distribution.outlier_pnl_pct),
      hint: signedUsd(distribution.outlier_pnl_u),
      tone: toneOf(distribution.outlier_pnl_pct),
    },
    {
      label: "胜率",
      value: `${(metrics.win_rate * 100).toFixed(1)}%`,
      hint: `盈利 ${metrics.wins} 笔 · 亏损 ${metrics.losses} 笔`,
      tone: null,
    },
    {
      label: "盈亏平衡点",
      value: `${distribution.break_even} 笔`,
      hint: `占比 ${percent(distribution.break_even_share)}`,
      tone: null,
    },
    {
      label: "平均盈利",
      value: signedPercent(metrics.avg_win),
      hint: "盈利单均值",
      tone: toneOf(metrics.avg_win),
    },
    {
      label: "平均亏损",
      value: signedPercent(-metrics.avg_loss),
      hint: "亏损单均值",
      tone: toneOf(-metrics.avg_loss),
    },
    {
      label: "最大盈利",
      value: signedPercent(metrics.largest_win),
      hint: "单笔最大盈利",
      tone: "positive",
    },
    {
      label: "最大亏损",
      value: signedPercent(metrics.largest_loss),
      hint: "单笔最大亏损",
      tone: "negative",
    },
  ];
}

/** 交易分析 — 连续。 */
export function buildStreakRows(run: BacktestResponse): MetricRow[] {
  const streaks = run.analytics.trade_analysis.streaks;
  return [
    {
      label: "最长连胜",
      value: `${streaks.longest_win} 笔`,
      hint: "连续盈利",
      tone: null,
    },
    {
      label: "最长连败",
      value: `${streaks.longest_loss} 笔`,
      hint: "连续亏损",
      tone: null,
    },
    {
      label: "平均连胜",
      value: streaks.avg_win === null ? "—" : `${streaks.avg_win.toFixed(1)} 笔`,
      hint: "盈利连续段均值",
      tone: null,
    },
    {
      label: "平均连败",
      value: streaks.avg_loss === null ? "—" : `${streaks.avg_loss.toFixed(1)} 笔`,
      hint: "亏损连续段均值",
      tone: null,
    },
  ];
}

/** 交易分析 — 时间形态。 */
export function buildTimePatternRows(run: BacktestResponse): MetricRow[] {
  const patterns = run.analytics.trade_analysis.time_patterns;
  return [
    {
      label: "最佳入场时间",
      value:
        patterns.best_entry_hour === null
          ? "—"
          : formatHour(patterns.best_entry_hour),
      hint: "UTC 小时 · 净损益最大",
      tone: null,
    },
    {
      label: "最佳入场日期",
      value:
        patterns.best_entry_weekday === null
          ? "—"
          : weekdayLabel(patterns.best_entry_weekday),
      hint: "UTC 星期 · 净损益最大",
      tone: null,
    },
    {
      label: "最佳入场月份",
      value:
        patterns.best_entry_month === null
          ? "—"
          : monthLabel(patterns.best_entry_month),
      hint: "UTC 月份 · 净损益最大",
      tone: null,
    },
    {
      label: "平均交易持续时间",
      value: formatDuration(patterns.avg_duration_seconds),
      hint: "按入场到出场时间",
      tone: null,
    },
  ];
}

/** 交易分析 — 波动幅度。 */
export function buildExcursionRows(run: BacktestResponse): MetricRow[] {
  const excursions = run.analytics.trade_analysis.excursions;
  return [
    {
      label: "最大有利偏差",
      value: formatExcursion(excursions.max_mfe, excursions.unit),
      hint: "最大 MFE",
      tone: "positive",
    },
    {
      label: "最大不利偏差",
      value: formatExcursion(excursions.max_mae, excursions.unit),
      hint: "最大 MAE",
      tone: "negative",
    },
    {
      label: "平均有利偏差",
      value: formatExcursion(excursions.mean_mfe, excursions.unit),
      hint: "平均 MFE",
      tone: null,
    },
    {
      label: "平均不利偏差",
      value: formatExcursion(excursions.mean_mae, excursions.unit),
      hint: "平均 MAE",
      tone: null,
    },
    {
      label: "平均有利/平均不利",
      value: formatRatio(excursions.ratio),
      hint: "MFE 均值 ÷ MAE 均值",
      tone: null,
    },
    {
      label: "口径",
      value: excursions.unit === "r" ? "R 倍数" : "入场价百分比",
      hint: "全部有止损用 R，否则百分比",
      tone: null,
    },
  ];
}

export function periodStats(
  run: BacktestResponse,
  granularity: BacktestPeriodGranularity,
): PeriodStats[] {
  return run.analytics.periodical.periods[granularity];
}

export function benchmarkPeriods(
  run: BacktestResponse,
  granularity: BacktestPeriodGranularity,
): BenchmarkPeriod[] {
  return run.analytics.benchmark.periods[granularity];
}
