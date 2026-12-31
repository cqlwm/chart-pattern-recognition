/** 测量工具的统计与标签格式化：只做纯计算，排版交给 drawingLayer。 */

import type { DrawingPoint } from "./drawings.ts";
import { formatPrice } from "./priceFormat.ts";

export interface MeasureStats {
  /** 两个锚点相隔的 K 线根数：按周期步长四舍五入。 */
  bars: number;
  /** 两个锚点的时间差（秒，非负）。 */
  seconds: number;
  /** 终点价格减起点价格。 */
  priceDelta: number;
  /** 相对起点价格的百分比；起点价格为 0 时为 null。 */
  percent: number | null;
}

export function measureStats(
  from: DrawingPoint,
  to: DrawingPoint,
  stepSeconds: number,
): MeasureStats {
  const seconds = Math.abs(to.time - from.time);
  const bars = stepSeconds > 0 ? Math.round(seconds / stepSeconds) : 0;
  const priceDelta = to.price - from.price;
  const percent = from.price !== 0 ? (priceDelta / from.price) * 100 : null;
  return { bars, seconds, priceDelta, percent };
}

/** 时长用「天 / 小时 / 分 / 秒」的中文两级精度，例如 `2 天 3 小时`、`45 分`。 */
export function formatMeasureDuration(seconds: number): string {
  const total = Math.max(0, Math.round(Math.abs(seconds)));
  if (total < 60) {
    return `${total} 秒`;
  }
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) {
    return hours > 0 ? `${days} 天 ${hours} 小时` : `${days} 天`;
  }
  if (hours > 0) {
    return minutes > 0 ? `${hours} 小时 ${minutes} 分` : `${hours} 小时`;
  }
  return `${minutes} 分`;
}

/** 带符号的价格差；按精度舍入到 0 时省略正负号。 */
export function formatSignedPrice(delta: number, precision: number): string {
  if (Math.abs(delta) < 10 ** -precision / 2) {
    return formatPrice(0, precision);
  }
  const text = formatPrice(Math.abs(delta), precision);
  return delta > 0 ? `+${text}` : `-${text}`;
}

/** 带符号的百分比；舍入到 0.00% 时不显示正负号。 */
export function formatSignedPercent(percent: number): string {
  const rounded = Math.abs(percent) < 0.005 ? 0 : percent;
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(2)}%`;
}

/** 标签两行：`根数 · 时长` 与 `价差 (±百分比)`。 */
export function measureLabelLines(
  stats: MeasureStats,
  precision: number,
): [string, string] {
  const price = formatSignedPrice(stats.priceDelta, precision);
  const change =
    stats.percent === null
      ? price
      : `${price} (${formatSignedPercent(stats.percent)})`;
  return [`${stats.bars} 根 · ${formatMeasureDuration(stats.seconds)}`, change];
}
