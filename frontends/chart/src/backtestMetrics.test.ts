/**
 * backtestMetrics 的零依赖断言脚本：摘要卡、明细、方向盈亏、期刊、基准、
 * 保证金与增长衰退的展示行必须口径一致、空值安全。
 */

import {
  buildBenchmarkRows,
  buildDetailRows,
  buildDirectionBars,
  buildDistributionRows,
  buildExcursionRows,
  buildGrowthRows,
  buildMarginRows,
  buildPeriodicalRows,
  buildStreakRows,
  buildSummaryCards,
  buildTimePatternRows,
  formatDuration,
  formatRatio,
  formatUsd,
  granularityLabel,
  signedUsd,
} from "./backtestMetrics.ts";
import type { MetricRow } from "./backtestMetrics.ts";
import type {
  BacktestAnalytics,
  BacktestMetrics,
  BacktestResponse,
} from "./types.ts";

const metrics: BacktestMetrics = {
  n: 160,
  wins: 62,
  losses: 98,
  win_rate: 0.3875,
  total_net: 0.002,
  mean_net: 0.0000125,
  median_net: 0,
  ci_low: -0.01,
  ci_high: 0.01,
  profit_factor: 1.267,
  max_drawdown: -0.00138,
  avg_bars: 10,
  n_long: 80,
  n_short: 80,
  gross_profit: 0.33,
  gross_loss: 0.104,
  avg_win: 0.33 / 62,
  avg_loss: 0.104 / 98,
  largest_win: 0.03,
  largest_loss: -0.02,
  fee_cost: 0.16,
  slippage_cost: 0.064,
  net_long: 0.000438,
  net_short: 0.001562,
  win_rate_long: 0.4,
  win_rate_short: 0.375,
  mean_r: null,
  median_r: null,
  ci_r_low: null,
  ci_r_high: null,
  total_r: null,
  n_stop: 0,
  n_target: 0,
  n_timeout: 0,
  n_open: 0,
  path_unit: "pct",
  n_path: 160,
  mean_mae: null,
  median_mae: null,
  p90_mae: null,
  mean_mfe: null,
  median_mfe: null,
  p90_mfe: null,
  mean_capture: null,
  median_capture: null,
  mean_giveback: null,
  median_giveback: null,
  winner_mean_mae: null,
  winner_p90_mae: null,
  loser_mean_mae: null,
  loser_p90_mae: null,
  mean_bars_to_mfe: null,
  mean_bars_to_mae: null,
  n_favorable_first: 0,
  n_adverse_first: 0,
  n_same_bar: 0,
  n_favorable_only: 0,
  n_adverse_only: 0,
  n_flat_path: 0,
};

function makeAnalytics(
  overrides: Partial<BacktestAnalytics> = {},
): BacktestAnalytics {
  return {
    account: {
      initial_capital: 100_000,
      sizing: "fixed_notional",
      order_notional: 100_000,
      leverage_long: 1,
      leverage_short: 1,
      final_equity: 100_200,
      total_pnl: 200,
      total_return: 0.002,
      max_drawdown: -138,
      max_drawdown_pct: -0.00138,
      avg_margin_used: 1545.36,
      margin_efficiency: 0.129,
      margin_calls: 0,
      margin_call_bars: 0,
      total_liquidations: 0,
      equity_curve: [],
      drawdown_curve: [],
      margin_curve: [],
      margin_utilization_curve: [],
    },
    benchmark: {
      strategy_return: 0.002,
      buy_hold_return: -0.1818,
      excess_return: 0.1838,
      correlation: { daily: 0.42, weekly: null, quarterly: null, yearly: null },
      curves: [],
      periods: { daily: [], weekly: [], quarterly: [], yearly: [] },
    },
    periodical: {
      cagr: 0.031,
      total_return: 0.002,
      sharpe: 1.25,
      sortino: 1.8,
      periods: { daily: [], weekly: [], quarterly: [], yearly: [] },
    },
    growth_decline: {
      avg_growth_duration_seconds: 172_800,
      avg_decline_duration_seconds: 86_400,
      max_drawdown: -138,
      max_drawdown_pct: -0.00138,
      current_kind: "growth",
      current_amplitude_pct: 0.0007,
      growth_max_pct: 0.0021,
      growth_avg_pct: 0.0009,
      growth_current_pct: 0.0007,
      decline_max_pct: 0.0013,
      decline_avg_pct: 0.0005,
      segments: [],
    },
    trade_analysis: {
      distribution: {
        bin_width: 0.01,
        bins: [],
        expectancy_pct: 0.0012,
        expectancy_u: 120,
        outlier_pnl_pct: 0.01,
        outlier_pnl_u: 1_000,
        break_even: 1,
        break_even_share: 0.0062,
      },
      streaks: {
        longest_win: 4,
        longest_loss: 9,
        avg_win: 2.5,
        avg_loss: 3,
        runs: [],
        best_trades: [],
        worst_trades: [],
      },
      time_patterns: {
        best_entry_hour: 9,
        best_entry_weekday: 0,
        best_entry_month: 1,
        avg_duration_seconds: 3_600,
        by_hour: [],
        by_weekday: [],
        by_month: [],
      },
      excursions: {
        unit: "pct",
        max_mfe: 0.15,
        max_mae: 0.07,
        mean_mfe: 0.05,
        mean_mae: 0.03,
        ratio: 1.67,
        points: [],
      },
    },
    ...overrides,
  };
}

function makeRun(overrides: Partial<BacktestResponse> = {}): BacktestResponse {
  return {
    strategy_id: "alpha_breakout_flip",
    strategy_name: "AlphaTrend 突破翻转",
    market: "usdm",
    symbol: "ETHUSDT",
    interval: "5m",
    segment: "full",
    params: {},
    window: {
      stats_start: "2026-11-23",
      stats_end: "2026-12-17",
      bars: 5000,
      split: "full",
      split_time: "2026-12-17T00:00:00+00:00",
      chart_start: null,
      chart_end: null,
    },
    metrics,
    equity: [],
    trades: [],
    open_positions: [],
    pnl_breakdown: {
      realized_pnl: 200,
      unrealized_pnl: 0,
      total_pnl: 200,
      realized_count: 160,
      open_count: 0,
    },
    trades_truncated: false,
    ledger: {
      spec_hash: "abc123",
      family: "strategy-alpha_breakout_flip",
      attempts: 0,
      budget: 50,
      holdout_consumed: false,
      recorded: false,
      trial_id: null,
    },
    tier: "C",
    tier_reason: "",
    warnings: [],
    analytics: makeAnalytics(),
    ...overrides,
  };
}

function assertEqual(actual: string, expected: string, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${actual}`);
  }
}

function assertTone(
  actual: MetricRow["tone"],
  expected: MetricRow["tone"],
  label: string,
): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertIncludes(actual: string, needle: string, label: string): void {
  if (!actual.includes(needle)) {
    throw new Error(`${label}: 期望包含 ${needle}，实际 ${actual}`);
  }
}

function rowByLabel<T extends { label: string }>(
  rows: readonly T[],
  label: string,
): T {
  const row = rows.find((item) => item.label === label);
  if (row === undefined) {
    throw new Error(`缺少展示行：${label}`);
  }
  return row;
}

// 1. 格式化工具
assertEqual(formatUsd(1234.5), "1,234.50 U", "formatUsd 千分位与两位小数");
assertEqual(signedUsd(200), "+200.00 U", "signedUsd 正号");
assertEqual(signedUsd(-138), "-138.00 U", "signedUsd 负号");
assertEqual(formatRatio(1.267), "1.27", "formatRatio 两位小数");
assertEqual(formatRatio(null), "—", "formatRatio 空值");
assertEqual(formatDuration(null), "—", "formatDuration 空值");
assertEqual(formatDuration(30), "30 秒", "formatDuration 秒");
assertEqual(formatDuration(120), "2.0 分钟", "formatDuration 分钟");
assertEqual(formatDuration(7200), "2.0 小时", "formatDuration 小时");
assertEqual(formatDuration(172_800), "2.0 天", "formatDuration 天");
assertEqual(granularityLabel("daily"), "每日", "granularityLabel daily");
assertEqual(granularityLabel("yearly"), "年度", "granularityLabel yearly");

// 2. 摘要卡：已实现 / 浮动 / 含浮动总损益三卡拆分，账户 U 口径
{
  const cards = buildSummaryCards(makeRun());
  if (cards.length !== 6) {
    throw new Error(`摘要卡应为 6 张，实际 ${cards.length}`);
  }
  const realized = rowByLabel(cards, "已实现损益");
  assertEqual(realized.value, "+200.00 U", "已实现损益主值 U");
  assertIncludes(realized.hint, "160 笔已平仓", "已实现笔数");
  assertIncludes(realized.hint, "+0.20%", "已实现收益率");
  assertTone(realized.tone, "positive", "已实现正收益 tone");
  const floating = rowByLabel(cards, "浮动损益");
  assertEqual(floating.value, "0.00 U", "无未平仓时浮动为 0");
  assertIncludes(floating.hint, "0 笔未平仓", "未平仓笔数");
  assertIncludes(floating.hint, "0.00%", "浮动收益率");
  const total = rowByLabel(cards, "总损益（含浮动）");
  assertEqual(total.value, "+200.00 U", "含浮动总损益主值 U");
  assertIncludes(total.hint, "+0.20%", "含浮动总损益收益率");
  assertIncludes(total.hint, "已实现 + 浮动", "含浮动总损益口径");
  assertTone(total.tone, "positive", "含浮动总损益 tone");
  const drawdown = rowByLabel(cards, "最大回撤");
  assertEqual(drawdown.value, "-0.14%", "最大回撤主值");
  assertIncludes(drawdown.hint, "-138.00 U", "最大回撤副值 U");
  const win = rowByLabel(cards, "盈利交易");
  assertEqual(win.value, "38.8%", "盈利交易胜率");
  assertEqual(win.hint, "62 胜 / 98 负 · 160 笔", "盈利交易笔数");
  assertEqual(rowByLabel(cards, "盈利因子").value, "1.27", "盈利因子");
}

// 2b. 摘要卡：浮动亏损 + 总损益拆分
{
  const cards = buildSummaryCards(
    makeRun({
      pnl_breakdown: {
        realized_pnl: 150,
        unrealized_pnl: -50,
        total_pnl: 100,
        realized_count: 10,
        open_count: 2,
      },
    }),
  );
  const realized = rowByLabel(cards, "已实现损益");
  assertEqual(realized.value, "+150.00 U", "已实现损益 U");
  assertIncludes(realized.hint, "10 笔已平仓", "已实现笔数");
  assertIncludes(realized.hint, "+0.15%", "已实现收益率");
  const floating = rowByLabel(cards, "浮动损益");
  assertEqual(floating.value, "-50.00 U", "浮动亏损 U");
  assertIncludes(floating.hint, "2 笔未平仓", "未平仓笔数");
  assertIncludes(floating.hint, "-0.05%", "浮动收益率");
  assertTone(floating.tone, "negative", "浮动亏损 tone");
  const total = rowByLabel(cards, "总损益（含浮动）");
  assertEqual(total.value, "+100.00 U", "含浮动总损益 U");
  assertIncludes(total.hint, "+0.10%", "含浮动总损益收益率");
  assertTone(total.tone, "positive", "含浮动总损益 tone");
}

// 3. 明细行
{
  const rows = buildDetailRows(makeRun());
  const grossProfit = rowByLabel(rows, "毛利润");
  assertEqual(grossProfit.value, "+33.00%", "毛利润研究口径");
  assertIncludes(grossProfit.hint, "+33,000.00 U", "毛利润账户口径");
  assertIncludes(grossProfit.hint, "+0.53%", "毛利润平均每笔");
  const grossLoss = rowByLabel(rows, "毛亏损");
  assertEqual(grossLoss.value, "-10.40%", "毛亏损研究口径");
  assertIncludes(grossLoss.hint, "-10,400.00 U", "毛亏损账户口径");
  assertIncludes(grossLoss.hint, "-0.11%", "毛亏损平均每笔");
  const fee = rowByLabel(rows, "手续费成本");
  assertEqual(fee.value, "16.00%", "手续费成本");
  assertEqual(fee.hint, "往返 0.10%", "手续费往返");
  const slippage = rowByLabel(rows, "滑点成本");
  assertEqual(slippage.value, "6.40%", "滑点成本");
  assertEqual(slippage.hint, "往返 0.04%", "滑点往返");
  const largestWin = rowByLabel(rows, "最大盈利");
  assertEqual(largestWin.value, "+3.00%", "最大盈利");
  assertIncludes(largestWin.hint, "+3,000.00 U", "最大盈利 U");
  assertEqual(rowByLabel(rows, "最大亏损").value, "-2.00%", "最大亏损");
}

// 4. 方向盈亏：两侧 / 多头 / 空头
{
  const bars = buildDirectionBars(makeRun());
  if (bars.length !== 3) {
    throw new Error(`方向盈亏应为 3 行，实际 ${bars.length}`);
  }
  const both = rowByLabel(bars, "两侧");
  assertEqual(both.display, "+0.20%", "两侧净损益");
  assertIncludes(both.hint, "160 笔", "两侧笔数");
  const long = rowByLabel(bars, "多头");
  assertEqual(long.display, "+0.04%", "多头净损益");
  assertIncludes(long.hint, "80 笔", "多头笔数");
  assertIncludes(long.hint, "40.0%", "多头胜率");
  const short = rowByLabel(bars, "空头");
  assertEqual(short.display, "+0.16%", "空头净损益");
}

// 5. 期刊行
{
  const rows = buildPeriodicalRows(makeRun());
  assertEqual(rowByLabel(rows, "年化收益率（CAGR）").value, "+3.10%", "CAGR");
  assertEqual(rowByLabel(rows, "总回报").value, "+0.20%", "总回报");
  assertEqual(rowByLabel(rows, "夏普比率").value, "1.25", "夏普");
  assertEqual(rowByLabel(rows, "Sortino 比率").value, "1.80", "Sortino");

  const nulled = makeRun({
    analytics: makeAnalytics({
      periodical: {
        cagr: null,
        total_return: 0,
        sharpe: null,
        sortino: null,
        periods: { daily: [], weekly: [], quarterly: [], yearly: [] },
      },
    }),
  });
  const nullRows = buildPeriodicalRows(nulled);
  assertEqual(rowByLabel(nullRows, "年化收益率（CAGR）").value, "—", "CAGR 空值");
  assertEqual(rowByLabel(nullRows, "夏普比率").value, "—", "夏普空值");
}

// 6. 基准行与粒度相关性
{
  const daily = buildBenchmarkRows(makeRun(), "daily");
  assertEqual(rowByLabel(daily, "策略回报").value, "+0.20%", "策略回报");
  assertEqual(rowByLabel(daily, "买入和持有回报").value, "-18.18%", "买入持有");
  assertEqual(rowByLabel(daily, "策略表现优异").value, "+18.38%", "超额");
  assertEqual(rowByLabel(daily, "相关性").value, "0.42", "每日相关性");
  assertIncludes(rowByLabel(daily, "相关性").hint, "每日", "相关性粒度");

  const weekly = buildBenchmarkRows(makeRun(), "weekly");
  assertEqual(rowByLabel(weekly, "相关性").value, "—", "周相关性空值");
}

// 7. 保证金使用行
{
  const rows = buildMarginRows(makeRun());
  assertEqual(rowByLabel(rows, "保证金效率").value, "0.13", "保证金效率");
  assertEqual(
    rowByLabel(rows, "已用平均保证金").value,
    "1,545.36 U",
    "已用平均保证金",
  );
  assertEqual(rowByLabel(rows, "追加保证金").value, "0 次", "追加保证金");
  assertIncludes(rowByLabel(rows, "追加保证金").hint, "0 根", "追加保证金根数");
  assertEqual(rowByLabel(rows, "总清算量").value, "0", "总清算量");
  assertEqual(rowByLabel(rows, "初始资金").value, "100,000.00 U", "初始资金");
  assertEqual(rowByLabel(rows, "每笔名义").value, "100,000.00 U", "每笔名义");
  assertEqual(rowByLabel(rows, "多空杠杆").value, "1x / 1x", "多空杠杆");
}

// 8. 增长与衰退行
{
  const rows = buildGrowthRows(makeRun());
  assertEqual(rowByLabel(rows, "平均涨势时间").value, "2.0 天", "平均涨势");
  assertEqual(rowByLabel(rows, "平均回撤持续时间").value, "1.0 天", "平均回撤");
  assertEqual(rowByLabel(rows, "最大回撤").value, "-138.00 U", "最大回撤 U");
  assertEqual(
    rowByLabel(rows, "最大回撤占初始资本").value,
    "-0.14%",
    "最大回撤占初始资本",
  );
  const current = rowByLabel(rows, "当前状态");
  assertEqual(current.value, "上涨", "当前状态");
  assertIncludes(current.hint, "+0.07%", "当前幅度");
  const compare = rowByLabel(rows, "增长期和衰退期的比较");
  assertIncludes(compare.value, "最大 +0.21%", "上涨最大");
  assertIncludes(compare.value, "平均 +0.09%", "上涨平均");
  assertIncludes(compare.value, "当前 +0.07%", "上涨当前");
  assertIncludes(compare.hint, "最大 -0.13%", "回撤最大");
  assertIncludes(compare.hint, "平均 -0.05%", "回撤平均");
}

// 9. 交易分析行：分布 / 连续 / 时间形态 / 波动幅度
{
  const distribution = buildDistributionRows(makeRun());
  const expectancy = rowByLabel(distribution, "预期");
  assertEqual(expectancy.value, "+0.12%", "预期百分比");
  assertIncludes(expectancy.hint, "+120.00 U", "预期 U");
  const outlier = rowByLabel(distribution, "异常值损益");
  assertEqual(outlier.value, "+1.00%", "异常值损益百分比");
  assertIncludes(outlier.hint, "+1,000.00 U", "异常值损益 U");
  assertEqual(rowByLabel(distribution, "胜率").value, "38.8%", "胜率");
  assertIncludes(rowByLabel(distribution, "胜率").hint, "62 笔", "盈利笔数");
  assertEqual(rowByLabel(distribution, "盈亏平衡点").value, "1 笔", "盈亏平衡点");
  assertEqual(rowByLabel(distribution, "平均盈利").value, "+0.53%", "平均盈利");
  assertEqual(rowByLabel(distribution, "平均亏损").value, "-0.11%", "平均亏损");

  const streaks = buildStreakRows(makeRun());
  assertEqual(rowByLabel(streaks, "最长连胜").value, "4 笔", "最长连胜");
  assertEqual(rowByLabel(streaks, "最长连败").value, "9 笔", "最长连败");
  assertEqual(rowByLabel(streaks, "平均连胜").value, "2.5 笔", "平均连胜");
  assertEqual(rowByLabel(streaks, "平均连败").value, "3.0 笔", "平均连败");

  const patterns = buildTimePatternRows(makeRun());
  assertEqual(rowByLabel(patterns, "最佳入场时间").value, "09:00 UTC", "最佳入场时间");
  assertEqual(rowByLabel(patterns, "最佳入场日期").value, "周一", "最佳入场日期");
  assertEqual(rowByLabel(patterns, "最佳入场月份").value, "1月", "最佳入场月份");
  assertEqual(
    rowByLabel(patterns, "平均交易持续时间").value,
    "1.0 小时",
    "平均交易持续时间",
  );

  const excursions = buildExcursionRows(makeRun());
  assertEqual(rowByLabel(excursions, "最大有利偏差").value, "15.00%", "最大有利偏差");
  assertEqual(rowByLabel(excursions, "最大不利偏差").value, "7.00%", "最大不利偏差");
  assertEqual(rowByLabel(excursions, "平均有利偏差").value, "5.00%", "平均有利偏差");
  assertEqual(rowByLabel(excursions, "平均不利偏差").value, "3.00%", "平均不利偏差");
  assertEqual(
    rowByLabel(excursions, "平均有利/平均不利").value,
    "1.67",
    "有利/不利比",
  );

  const rUnit = makeRun({
    analytics: makeAnalytics({
      trade_analysis: {
        ...makeAnalytics().trade_analysis,
        excursions: {
          unit: "r",
          max_mfe: 3,
          max_mae: 1.5,
          mean_mfe: 2,
          mean_mae: 1,
          ratio: 2,
          points: [],
        },
      },
    }),
  });
  const rRows = buildExcursionRows(rUnit);
  assertEqual(rowByLabel(rRows, "最大有利偏差").value, "3.00R", "R 口径有利偏差");
  assertIncludes(rowByLabel(rRows, "口径").value, "R", "R 口径标注");
}

console.log("backtestMetrics: 9 checks passed");
