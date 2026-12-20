/**
 * backtestExport 的零依赖断言脚本：交易清单 CSV 与策略报告 JSON 的列、
 * 序号、空值处理与文件名。
 */

import {
  buildReportJson,
  buildTradesCsv,
  exportFileName,
} from "./backtestExport.ts";
import type {
  BacktestAnalytics,
  BacktestMetrics,
  BacktestResponse,
  BacktestTrade,
} from "./types.ts";

const metrics = {
  n: 2,
  wins: 1,
  losses: 1,
  win_rate: 0.5,
  total_net: 0.03,
  mean_net: 0.015,
  median_net: 0.015,
  ci_low: -0.1,
  ci_high: 0.1,
  profit_factor: 2,
  max_drawdown: -0.01,
  avg_bars: 2,
  n_long: 2,
  n_short: 0,
  gross_profit: 0.05,
  gross_loss: 0.02,
  avg_win: 0.05,
  avg_loss: 0.02,
  largest_win: 0.05,
  largest_loss: -0.02,
  fee_cost: 0.0014,
  slippage_cost: 0.0006,
  net_long: 0.03,
  net_short: 0,
  win_rate_long: 0.5,
  win_rate_short: 0,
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
  n_path: 2,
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
} satisfies BacktestMetrics;

function trade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
  return {
    number: 1,
    entry_time: 1_767_225_600,
    exit_time: 1_767_229_200,
    direction: 1,
    entry: 100,
    exit: 105,
    bars: 1,
    net: 0.05,
    pnl_u: 5_000,
    cumulative_net: 0.05,
    duration_seconds: 3_600,
    mfe: 0.06,
    mae: -0.01,
    mfe_pct: 0.06,
    mae_pct: -0.01,
    mfe_r: null,
    mae_r: null,
    r_net: null,
    capture: null,
    giveback_r: null,
    bars_to_mfe: 1,
    bars_to_mae: 0,
    path_shape: "favorable_first",
    exit_kind: "target",
    ...overrides,
  };
}

function makeRun(): BacktestResponse {
  return {
    strategy_id: "alpha_breakout_flip",
    strategy_name: "AlphaTrend 突破翻转",
    market: "usdm",
    symbol: "ETHUSDT",
    interval: "5m",
    segment: "full",
    params: { atr_period: 8 },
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
    trades: [
      trade(),
      trade({
        number: 2,
        exit_time: 1_767_232_800,
        direction: -1,
        net: -0.02,
        pnl_u: -2_000,
        cumulative_net: 0.03,
        exit_kind: "stop",
      }),
    ],
    open_positions: [
      {
        entry_time: 1_767_236_400,
        last_time: 1_767_240_000,
        direction: 1,
        entry: 110,
        last: 112,
        bars: 1,
        mfe: 0.02,
        mae: -0.005,
        net: 0.015,
        pnl_u: 1_500,
      },
    ],
    pnl_breakdown: {
      realized_pnl: 3_000,
      unrealized_pnl: 1_500,
      total_pnl: 4_500,
      realized_count: 2,
      open_count: 1,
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
    analytics: {} as unknown as BacktestAnalytics,
  };
}

function assertEqual(actual: string, expected: string, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${actual}`);
  }
}

function assert(condition: boolean, label: string): void {
  if (!condition) {
    throw new Error(label);
  }
}

// 1. 交易清单 CSV：表头、行数（含未平仓行）、序号沿用后端 number
{
  const csv = buildTradesCsv(makeRun());
  const lines = csv.split("\n");
  assertEqual(
    lines[0] ?? "",
    "编号,方向,入场时间,入场价,出场时间,出场价,持仓K线,净收益,U盈亏,累计净收益,MFE,MAE,出场原因",
    "CSV 表头",
  );
  assert(lines.length === 4, `CSV 应有表头 + 3 行，实际 ${lines.length}`);
  const first = (lines[1] ?? "").split(",");
  assertEqual(first[0] ?? "", "1", "首行编号");
  assertEqual(first[1] ?? "", "long", "首行方向");
  assertEqual(first[8] ?? "", "5000.00", "首行 U 盈亏");
  const open = (lines[3] ?? "").split(",");
  assertEqual(open[0] ?? "", "3", "未平仓行编号接续");
  assertEqual(open[4] ?? "", "", "未平仓行出场时间留空");
  assertEqual(open[8] ?? "", "", "未平仓行 U 盈亏留空");
  assertEqual(open[12] ?? "", "open", "未平仓行出场原因");
}

// 2. 报告 JSON：可解析且保留核心字段
{
  const report = JSON.parse(buildReportJson(makeRun())) as Record<
    string,
    unknown
  >;
  assertEqual(String(report["strategy_id"]), "alpha_breakout_flip", "报告策略 id");
  assertEqual(String(report["symbol"]), "ETHUSDT", "报告标的");
  assert(report["metrics"] !== undefined, "报告包含 metrics");
  assert(report["analytics"] !== undefined, "报告包含 analytics");
  assert(
    Array.isArray(report["trades"]) && report["trades"].length === 2,
    "报告包含 2 笔成交",
  );
}

// 3. 文件名
{
  assertEqual(
    exportFileName(makeRun(), "trades"),
    "alpha_breakout_flip_ETHUSDT_5m_2026-11-23_2026-12-17_trades.csv",
    "交易清单文件名",
  );
  assertEqual(
    exportFileName(makeRun(), "report"),
    "alpha_breakout_flip_ETHUSDT_5m_2026-11-23_2026-12-17_report.json",
    "报告文件名",
  );
}

console.log("backtestExport: 3 checks passed");
