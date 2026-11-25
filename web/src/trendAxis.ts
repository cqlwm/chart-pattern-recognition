/**
 * 趋势 K 线的序数轴：短横轴只认时间，而趋势 K 线要求等宽。
 *
 * 做法：把段序号映射成固定步长的合成时间戳，所有 K 线等间距；
 * 刻度与十字光标标签再反查段序号，绝不让合成日期泄漏到界面。
 * 真实时间只来自 `TrendBar.start_time / end_time`，在读数里展示。
 */

import type { Time, UTCTimestamp } from "lightweight-charts";

/** 合成时间原点：2000-01-01 00:00 UTC，仅用于占位，不参与任何展示。 */
export const TREND_SYNTHETIC_EPOCH = 946_684_800;
/** 每个段序号固定占一天，保证等宽；与真实 K 线周期无关。 */
export const TREND_SYNTHETIC_STEP = 86_400;

export function toSyntheticTime(index: number): UTCTimestamp {
  return (TREND_SYNTHETIC_EPOCH + index * TREND_SYNTHETIC_STEP) as UTCTimestamp;
}

/** 合成时间 → 段序号；非数值、越界或未对齐时返回 null。 */
export function fromSyntheticTime(time: Time | number): number | null {
  if (typeof time !== "number") {
    return null;
  }
  const delta = time - TREND_SYNTHETIC_EPOCH;
  if (delta < 0 || delta % TREND_SYNTHETIC_STEP !== 0) {
    return null;
  }
  return delta / TREND_SYNTHETIC_STEP;
}

/** 时间轴刻度：只显示段序号。 */
export function formatTrendTick(time: Time): string {
  const index = fromSyntheticTime(time);
  return index === null ? "" : `#${index}`;
}

/** 十字光标时间标签：明确提示这是段序号，不是日期。 */
export function formatTrendTimeLabel(time: Time): string {
  const index = fromSyntheticTime(time);
  return index === null ? "" : `段 #${index}`;
}
