/**
 * formatTradeReport 的零依赖断言脚本：Node 24 原生擦除 TypeScript 类型后直接运行。
 *
 * 前端没有测试框架，这个脚本用最小成本锁住复制文本的字段、精度与 UTC 口径。
 */

import { formatTradeReport } from "./tradeReport.ts";
import type {
  BacktestAnalytics,
  BacktestMetrics,
  BacktestResponse,
  BacktestTrade,
} from "./types.ts";

const ENTRY_TIME = Date.UTC(2026, 2, 2, 4, 0, 0) / 1000;
const EXIT_TIME = Date.UTC(2026, 2, 2, 18, 0, 0) / 1000;

const metrics: BacktestMetrics = {
  n: 168,
  wins: 60,
  losses: 108,
  win_rate: 0.357,
  total_net: 1.04,
  mean_net: 0.0062,
  median_net: -0.004,
  ci_low: -0.01,
  ci_high: 0.02,
  profit_factor: 1.12,
  max_drawdown: -0.18,
  avg_bars: 21,
  n_long: 90,
  n_short: 78,
  gross_profit: 4.2,
  gross_loss: 3.16,
  avg_win: 0.07,
  avg_loss: -0.029,
  largest_win: 0.12,
  largest_loss: -0.06,
  fee_cost: 0.08,
  slippage_cost: 0.03,
  net_long: 0.62,
  net_short: 0.42,
  win_rate_long: 0.366,
  win_rate_short: 0.346,
  mean_r: null,
  median_r: null,
  ci_r_low: null,
  ci_r_high: null,
  total_r: null,
  n_stop: 0,
  n_target: 0,
  n_timeout: 0,
  n_open: 0,
  n_path: 168,
  path_unit: "r",
  mean_mae: 0.8,
  median_mae: 0.7,
  p90_mae: 1.5,
  mean_mfe: 1.6,
  median_mfe: 1.4,
  p90_mfe: 2.8,
  mean_capture: 0.55,
  median_capture: 0.52,
  mean_giveback: 0.7,
  median_giveback: 0.6,
  winner_mean_mae: 0.6,
  winner_p90_mae: 1.1,
  loser_mean_mae: 0.9,
  loser_p90_mae: 1.6,
  mean_bars_to_mfe: 4.2,
  mean_bars_to_mae: 2.1,
  n_favorable_first: 20,
  n_adverse_first: 100,
  n_same_bar: 18,
  n_favorable_only: 10,
  n_adverse_only: 15,
  n_flat_path: 5,
};

const trade: BacktestTrade = {
  number: 1,
  entry_time: ENTRY_TIME,
  exit_time: EXIT_TIME,
  direction: 1,
  entry: 68432.1,
  exit: 69110.5,
  bars: 14,
  net: 0.0062,
  pnl_u: 620,
  cumulative_net: 1.04,
  duration_seconds: EXIT_TIME - ENTRY_TIME,
  mfe: 0.0135,
  mae: -0.0028,
  mfe_pct: 0.012,
  mae_pct: -0.002,
  mfe_r: 2.0,
  mae_r: -0.4,
  r_net: 1.5,
  capture: 0.75,
  giveback_r: 0.5,
  bars_to_mfe: 6,
  bars_to_mae: 2,
  path_shape: "adverse_first",
  exit_kind: "target",
};

function makeRun(overrides: Partial<BacktestResponse> = {}): BacktestResponse {
  return {
    strategy_id: "s1_trend_pullback",
    strategy_name: "S1 趋势回调",
    market: "usdm",
    symbol: "BTCUSDT",
    interval: "1h",
    segment: "holdout",
    params: { swing_len: 10, ema_len: 200, atr_len: 14 },
    window: {
      stats_start: "2024-01-01",
      stats_end: "2026-10-01",
      bars: 24000,
      split: "70/30",
      split_time: "2025-06-01T00:00:00Z",
      chart_start: null,
      chart_end: null,
    },
    metrics,
    equity: [],
    trades: [trade],
    open_positions: [],
    pnl_breakdown: {
      realized_pnl: 1_000,
      unrealized_pnl: 0,
      total_pnl: 1_000,
      realized_count: 1,
      open_count: 0,
    },
    trades_truncated: false,
    ledger: {
      spec_hash: "3f8a1c92d4e5f60718293a4b5c6d7e8f",
      family: "trend_pullback",
      attempts: 1,
      budget: 8,
      holdout_consumed: true,
      recorded: true,
      trial_id: "trial-001",
    },
    tier: "T2",
    tier_reason: "holdout",
    warnings: [],
    analytics: {} as unknown as BacktestAnalytics,
    ...overrides,
  };
}

function assertEqual(actual: string, expected: string, label: string): void {
  if (actual !== expected) {
    throw new Error(
      `${label}\n--- expected ---\n${expected}\n--- actual ---\n${actual}`,
    );
  }
}

function assertIncludes(actual: string, needle: string, label: string): void {
  if (!actual.includes(needle)) {
    throw new Error(`${label}: 期望包含 ${needle}\n--- actual ---\n${actual}`);
  }
}

const fullReport = formatTradeReport(makeRun(), trade, 142);
assertEqual(
  fullReport,
  [
    "### 策略回测交易 #142",
    "",
    "- 策略: S1 趋势回调 (s1_trend_pullback)",
    "- 标的: BTCUSDT.P · U 本位永续 (usdm) · 1h",
    "- 统计段: Holdout 30% (holdout) · 2024-01-01 → 2026-10-01 · 24000 根 · 本次共 168 笔",
    "- 参数: atr_len=14 · ema_len=200 · swing_len=10",
    "- 规格: 3f8a1c92d4e5f60718293a4b5c6d7e8f",
    "- 交易: #142（清单按时间正序编号，界面倒序展示）",
    "- 方向: 做多",
    "- 入场: 2026-03-02T04:00:00Z @ 68432.1",
    "- 出场: 2026-03-02T18:00:00Z @ 69110.5",
    "- 持仓: 14 根",
    "- 净回报: +0.62%",
    "- MFE: +1.35%",
    "- MAE: -0.28%",
  ].join("\n"),
  "完整交易报告",
);

const shortTrade: BacktestTrade = {
  ...trade,
  direction: -1,
  net: -0.0123,
  mfe: 0.002,
  mae: -0.021,
};
const truncatedReport = formatTradeReport(
  makeRun({
    segment: "full",
    params: { risk: 0.005, lookback: 20 },
    trades_truncated: true,
    warnings: ["数据缺口 3 根"],
  }),
  shortTrade,
  7,
);
assertIncludes(truncatedReport, "- 方向: 做空", "空单方向");
assertIncludes(truncatedReport, "- 参数: lookback=20 · risk=0.005", "参数保留原始精度");
assertIncludes(
  truncatedReport,
  "- 备注: 交易清单只显示最近 2000 笔，编号基于清单；数据缺口 3 根",
  "截断与警告备注",
);
assertIncludes(
  truncatedReport,
  "- 统计段: 整段（含 Holdout） (full)",
  "full 统计段标签",
);

const defaultParamsReport = formatTradeReport(makeRun({ params: {} }), trade, 1);
assertIncludes(defaultParamsReport, "- 参数: 默认参数", "默认参数");

const openTrade: BacktestTrade = {
  ...trade,
  exit_kind: "open",
};
const openReport = formatTradeReport(makeRun(), openTrade, 9);
assertIncludes(openReport, "- 状态: 帧末未平仓", "未平仓状态");
assertIncludes(openReport, "- 浮动净回报: +0.62%", "未平仓浮动回报");
if (openReport.includes("- 出场:")) {
  throw new Error("未平仓交易不得输出「出场」行");
}

console.log("tradeReport: 7 checks passed");
