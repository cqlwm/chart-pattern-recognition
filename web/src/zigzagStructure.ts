/** 将选区内的确认 zigzag 折点整理为可复制的线段表。 */

import type { RangeSelection } from "./rangeSelection";
import { formatPrice } from "./priceFormat";
import { formatRangeTime } from "./timeframes";
import type { Pivot, PivotLabel } from "./types";

export interface ZigzagSegment {
  startTime: number;
  startPrice: number;
  startLabel: PivotLabel;
  endTime: number;
  endPrice: number;
  endLabel: PivotLabel;
  high: number;
  low: number;
}

export function buildZigzagSegments(
  pivots: readonly Pivot[],
  selection: RangeSelection,
): ZigzagSegment[] {
  const confirmed = pivots.filter((pivot) => pivot.confirmed);
  const segments: ZigzagSegment[] = [];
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
    segments.push({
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
  return segments;
}

export function formatZigzagStructure(
  symbol: string,
  interval: string,
  selection: RangeSelection,
  pivots: readonly Pivot[],
  priceDigits: number,
): string {
  const segments = buildZigzagSegments(pivots, selection);
  if (segments.length === 0) {
    return "";
  }
  const lines = [
    `${symbol} ${interval}`,
    `选区: ${formatRangeTime(selection.startTime)} → ${formatRangeTime(selection.coverEndTime)}`,
    `价格: ${formatPrice(selection.lowPrice, priceDigits)} → ${formatPrice(selection.highPrice, priceDigits)}`,
    `段数: ${segments.length}`,
    "说明: 与选区时间相交的已确认线段（含跨界）；标签按 ATR(8) 与前一个同类确认折点计算。",
    "",
    "开始时间\t开始价格\t开始标签\t结束时间\t结束价格\t结束标签\t段高\t段低",
    ...segments.map(
      (segment) =>
        `${formatRangeTime(segment.startTime)}\t` +
        `${formatPrice(segment.startPrice, priceDigits)}\t` +
        `${segment.startLabel}\t` +
        `${formatRangeTime(segment.endTime)}\t` +
        `${formatPrice(segment.endPrice, priceDigits)}\t` +
        `${segment.endLabel}\t` +
        `${formatPrice(segment.high, priceDigits)}\t` +
        `${formatPrice(segment.low, priceDigits)}`,
    ),
  ];
  return lines.join("\n");
}
