/** 单笔回测交易的可复制文本：自带运行上下文，便于粘贴给外部复查。 */

import { displayAlias, marketLabel } from "./instrument.ts";
import { signedPercent } from "./numberFormat.ts";
import type { BacktestResponse, BacktestTrade } from "./types";

/**
 * 单笔交易的完整文本。
 *
 * 价格与参数保留原始精度，时间统一为 UTC ISO；编号按回测返回的交易顺序
 * （时间正序）与界面倒序展示无关。
 */
export function formatTradeReport(
  run: BacktestResponse,
  trade: BacktestTrade,
  number: number,
): string {
  const notes: string[] = [];
  if (run.trades_truncated) {
    notes.push("交易清单只显示最近 2000 笔，编号基于清单");
  }
  notes.push(...run.warnings);

  const isOpen = trade.exit_kind === "open";
  const exitLine = isOpen
    ? `- 状态: 帧末未平仓（按最后收盘 ${formatUtcIso(trade.exit_time)} @ ${formatExactNumber(trade.exit)} 估值）`
    : `- 出场: ${formatUtcIso(trade.exit_time)} @ ${formatExactNumber(trade.exit)}`;
  const netLine = isOpen
    ? `- 浮动净回报: ${signedPercent(trade.net)}`
    : `- 净回报: ${signedPercent(trade.net)}`;

  const lines = [
    `### 策略回测交易 #${number}`,
    "",
    `- 策略: ${run.strategy_name} (${run.strategy_id})`,
    `- 标的: ${displayAlias(run)} · ${marketLabel(run.market)} (${run.market}) · ${run.interval}`,
    `- 统计段: ${segmentLabel(run.segment)} (${run.segment}) · ${run.window.stats_start} → ${run.window.stats_end} · ${run.window.bars} 根 · 本次共 ${run.metrics.n} 笔`,
    `- 参数: ${formatExactParams(run.params)}`,
    `- 规格: ${run.ledger.spec_hash}`,
    `- 交易: #${number}（清单按时间正序编号，界面倒序展示）`,
    `- 方向: ${trade.direction > 0 ? "做多" : "做空"}`,
    `- 入场: ${formatUtcIso(trade.entry_time)} @ ${formatExactNumber(trade.entry)}`,
    exitLine,
    `- 持仓: ${trade.bars} 根`,
    netLine,
    `- MFE: ${signedPercent(trade.mfe)}`,
    `- MAE: ${signedPercent(trade.mae)}`,
  ];
  if (notes.length > 0) {
    lines.push(`- 备注: ${notes.join("；")}`);
  }
  return lines.join("\n");
}

export function segmentLabel(segment: BacktestResponse["segment"]): string {
  if (segment === "train") {
    return "训练段 70%";
  }
  if (segment === "holdout") {
    return "Holdout 30%";
  }
  return "整段（含 Holdout）";
}

function formatExactParams(params: Record<string, number>): string {
  const entries = Object.entries(params).sort(([left], [right]) =>
    left.localeCompare(right),
  );
  if (entries.length === 0) {
    return "默认参数";
  }
  return entries
    .map(([name, value]) => `${name}=${formatExactNumber(value)}`)
    .join(" · ");
}

/** 去掉浮点噪声，同时避免展示层的四舍五入丢参数精度。 */
function formatExactNumber(value: number): string {
  if (!Number.isFinite(value)) {
    return String(value);
  }
  if (Number.isInteger(value)) {
    return String(value);
  }
  return String(Number(value.toPrecision(12)));
}

function formatUtcIso(seconds: number): string {
  return `${new Date(seconds * 1000).toISOString().slice(0, 19)}Z`;
}
