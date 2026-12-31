/** 趋势 K 线读数：时间范围、段长、OHLCV、涨跌幅与完成状态。 */

import type { TrendBar } from "./types";
import { formatPrice } from "./priceFormat.ts";

/** 秒 → 天/小时/分，保留两级精度，避免出现 37.0h 这类难读数字。 */
export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) {
    return `${total}s`;
  }
  const minutes = Math.floor(total / 60);
  if (minutes < 60) {
    return `${minutes}m`;
  }
  const hours = Math.floor(minutes / 60);
  const restMinutes = minutes % 60;
  if (hours < 24) {
    return restMinutes === 0 ? `${hours}h` : `${hours}h ${restMinutes}m`;
  }
  const days = Math.floor(hours / 24);
  const restHours = hours % 24;
  return restHours === 0 ? `${days}d` : `${days}d ${restHours}h`;
}

/** 成交量缩写；只用于读数，不参与计算。 */
export function formatVolume(value: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const abs = Math.abs(value);
  if (abs >= 1_000_000_000) {
    return `${(value / 1_000_000_000).toFixed(2)}B`;
  }
  if (abs >= 1_000_000) {
    return `${(value / 1_000_000).toFixed(2)}M`;
  }
  if (abs >= 1_000) {
    return `${(value / 1_000).toFixed(2)}K`;
  }
  return value.toFixed(0);
}

/** UTC 秒 → `YYYY-MM-DD HH:MM UTC`；项目统一按 UTC 展示。 */
export function formatTimestamp(seconds: number): string {
  if (!Number.isFinite(seconds)) {
    return "—";
  }
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}

function signedPercent(value: number): string {
  const rounded = Math.abs(value) < 0.005 ? 0 : value;
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(2)}%`;
}

/** 一行段信息 + 一行 OHLCV；读数的第一行给时间，第二行给价格与状态。 */
export function formatTrendReadout(bar: TrendBar, precision: number): string {
  const head = [
    `#${bar.index}`,
    `${formatTimestamp(bar.start_time)} → ${formatTimestamp(bar.end_time)}`,
    `${bar.bar_count}根 / ${formatDuration(bar.duration_sec)}`,
  ].join(" · ");

  const parts = [
    `O ${formatPrice(bar.open, precision)}`,
    `H ${formatPrice(bar.high, precision)}`,
    `L ${formatPrice(bar.low, precision)}`,
    `C ${formatPrice(bar.close, precision)}`,
  ];
  if (bar.open > 0) {
    parts.push(
      `涨跌幅 ${signedPercent(((bar.close - bar.open) / bar.open) * 100)}`,
      `振幅 ${(((bar.high - bar.low) / bar.open) * 100).toFixed(2)}%`,
    );
  }
  parts.push(`V ${formatVolume(bar.volume)}`);

  const state = bar.is_complete ? "完成" : "未完成";
  parts.push(bar.has_gap ? `${state} · 缺口` : state);

  return `${head}\n${parts.join("   ")}`;
}
