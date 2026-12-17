/** 回测结果导出：交易清单 CSV 与策略报告 JSON 的纯文本生成（不碰 DOM）。 */

import { buildTradeRows } from "./tradeRows.ts";
import type { BacktestResponse } from "./types.ts";

const CSV_HEADER = [
  "编号",
  "方向",
  "入场时间",
  "入场价",
  "出场时间",
  "出场价",
  "持仓K线",
  "净收益",
  "U盈亏",
  "累计净收益",
  "MFE",
  "MAE",
  "出场原因",
] as const;

function csvCell(value: string): string {
  if (/[",\n]/.test(value)) {
    return `"${value.replaceAll('"', '""')}"`;
  }
  return value;
}

function isoTime(seconds: number): string {
  return new Date(seconds * 1000).toISOString();
}

function fixed(value: number, digits = 6): string {
  return Number.isFinite(value) ? value.toFixed(digits) : "";
}

export function buildTradesCsv(run: BacktestResponse): string {
  const lines: string[] = [CSV_HEADER.map(csvCell).join(",")];
  for (const { trade, number } of buildTradeRows(run)) {
    const open = trade.exit_kind === "open";
    const cells = [
      String(number),
      trade.direction > 0 ? "long" : "short",
      isoTime(trade.entry_time),
      fixed(trade.entry, 8),
      open ? "" : isoTime(trade.exit_time),
      open ? "" : fixed(trade.exit, 8),
      String(trade.bars),
      fixed(trade.net),
      open ? "" : fixed(trade.pnl_u, 2),
      open ? "" : fixed(trade.cumulative_net),
      fixed(trade.mfe),
      fixed(trade.mae),
      trade.exit_kind,
    ];
    lines.push(cells.map(csvCell).join(","));
  }
  return lines.join("\n");
}

export function buildReportJson(run: BacktestResponse): string {
  return JSON.stringify(
    {
      strategy_id: run.strategy_id,
      strategy_name: run.strategy_name,
      market: run.market,
      symbol: run.symbol,
      interval: run.interval,
      segment: run.segment,
      params: run.params,
      window: run.window,
      metrics: run.metrics,
      analytics: run.analytics,
      trades: run.trades,
      open_positions: run.open_positions,
      trades_truncated: run.trades_truncated,
      ledger: run.ledger,
      tier: run.tier,
      tier_reason: run.tier_reason,
      warnings: run.warnings,
    },
    null,
    2,
  );
}

export function exportFileName(
  run: BacktestResponse,
  kind: "trades" | "report",
): string {
  const safe = (text: string): string => text.replace(/[^A-Za-z0-9_.-]+/g, "-");
  const suffix = kind === "trades" ? "trades.csv" : "report.json";
  return [
    safe(run.strategy_id),
    safe(run.symbol),
    safe(run.interval),
    safe(run.window.stats_start),
    safe(run.window.stats_end),
    suffix,
  ].join("_");
}
