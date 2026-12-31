/** 将选区内的确认 zigzag 折点整理为可复制的折线段表。 */

import type { RangeSelection } from "./rangeSelection.ts";
import { formatPrice } from "./priceFormat.ts";
import { formatRangeTime } from "./timeframes.ts";
import type { Pivot, PivotLabel } from "./types.ts";

export interface ZigzagLeg {
  startTime: number;
  startPrice: number;
  startLabel: PivotLabel;
  endTime: number;
  endPrice: number;
  endLabel: PivotLabel;
  high: number;
  low: number;
}

export function buildZigzagLegs(
  pivots: readonly Pivot[],
  selection: RangeSelection,
): ZigzagLeg[] {
  const confirmed = pivots.filter((pivot) => pivot.confirmed);
  const legs: ZigzagLeg[] = [];
  for (let index = 1; index < confirmed.length; index += 1) {
    const start = confirmed[index - 1];
    const end = confirmed[index];
    if (start === undefined || end === undefined) {
      continue;
    }
    if (
      start.time >= selection.coverEndTime ||
      end.time <= selection.startTime
    ) {
      continue;
    }
    legs.push({
      startTime: start.time,
      startPrice: start.value,
      startLabel: start.label,
      endTime: end.time,
      endPrice: end.value,
      endLabel: end.label,
      high: Math.max(start.value, end.value),
      low: Math.min(start.value, end.value),
    });
  }
  return legs;
}

export function formatZigzagStructure(
  symbol: string,
  interval: string,
  selection: RangeSelection,
  pivots: readonly Pivot[],
  priceDigits: number,
): string {
  const legs = buildZigzagLegs(pivots, selection);
  if (legs.length === 0) {
    return "";
  }
  const lines = [
    `${symbol} ${interval}`,
    `选区: ${formatRangeTime(selection.startTime)} → ${formatRangeTime(selection.coverEndTime)}`,
    `价格: ${formatPrice(selection.lowPrice, priceDigits)} → ${formatPrice(selection.highPrice, priceDigits)}`,
    `折线段数: ${legs.length}`,
    "说明: 与选区时间相交的已确认 Zigzag 折线段（含跨界）；标签按 ATR(8) 与前一个同类确认折点计算。",
    "",
    "开始时间\t开始价格\t开始标签\t结束时间\t结束价格\t结束标签\t段高\t段低",
    ...legs.map(
      (leg) =>
        `${formatRangeTime(leg.startTime)}\t` +
        `${formatPrice(leg.startPrice, priceDigits)}\t` +
        `${leg.startLabel}\t` +
        `${formatRangeTime(leg.endTime)}\t` +
        `${formatPrice(leg.endPrice, priceDigits)}\t` +
        `${leg.endLabel}\t` +
        `${formatPrice(leg.high, priceDigits)}\t` +
        `${formatPrice(leg.low, priceDigits)}`,
    ),
  ];
  return lines.join("\n");
}
